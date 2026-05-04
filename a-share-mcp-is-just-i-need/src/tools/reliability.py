"""Reliability middleware for MCP data-plane calls."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Tuple

from src.data_source_interface import NoDataFoundError


@dataclass
class CircuitState:
    failures: int = 0
    opened_at: float = 0.0


_CACHE: Dict[str, Tuple[float, Any]] = {}
_CACHE_LOCK = threading.Lock()
_RATE_LIMIT: Dict[str, list[float]] = {}
_RATE_LOCK = threading.Lock()
_CIRCUIT: Dict[str, CircuitState] = {}
_CIRCUIT_LOCK = threading.Lock()


def _key(func_name: str, args: tuple, kwargs: dict) -> str:
    payload = {
        "func": func_name,
        "args": args,
        "kwargs": kwargs,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _rate_guard(name: str, max_calls: int, per_seconds: int):
    now = time.time()
    with _RATE_LOCK:
        bucket = _RATE_LIMIT.setdefault(name, [])
        bucket[:] = [t for t in bucket if now - t <= per_seconds]
        if len(bucket) >= max_calls:
            raise RuntimeError(f"Rate limit exceeded for {name}: {max_calls}/{per_seconds}s")
        bucket.append(now)


def _circuit_check(name: str, failure_threshold: int, recovery_seconds: int):
    now = time.time()
    with _CIRCUIT_LOCK:
        state = _CIRCUIT.setdefault(name, CircuitState())
        if state.failures >= failure_threshold and now - state.opened_at < recovery_seconds:
            raise RuntimeError(f"Circuit open for {name}, retry after {int(recovery_seconds - (now - state.opened_at))}s")


def _circuit_success(name: str):
    with _CIRCUIT_LOCK:
        _CIRCUIT[name] = CircuitState()


def _circuit_failure(name: str):
    now = time.time()
    with _CIRCUIT_LOCK:
        state = _CIRCUIT.setdefault(name, CircuitState())
        state.failures += 1
        state.opened_at = now


def execute_with_reliability(
    func_name: str,
    fn: Callable[..., Any],
    *args: Any,
    cache_ttl_seconds: int = 30,
    max_calls: int = 20,
    per_seconds: int = 10,
    retries: int = 2,
    retry_backoff: float = 0.5,
    failure_threshold: int = 3,
    recovery_seconds: int = 15,
    **kwargs: Any,
) -> Any:
    """Execute function with cache + rate-limit + retry + circuit-breaker."""
    _rate_guard(func_name, max_calls=max_calls, per_seconds=per_seconds)
    _circuit_check(func_name, failure_threshold=failure_threshold, recovery_seconds=recovery_seconds)

    cache_key = _key(func_name, args, kwargs)
    if cache_ttl_seconds > 0:
        with _CACHE_LOCK:
            cached = _CACHE.get(cache_key)
            if cached and time.time() - cached[0] <= cache_ttl_seconds:
                return cached[1]

    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            result = fn(*args, **kwargs)
            _circuit_success(func_name)
            if cache_ttl_seconds > 0:
                with _CACHE_LOCK:
                    _CACHE[cache_key] = (time.time(), result)
            return result
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            _circuit_failure(func_name)
            # No-data / invalid-input are deterministic failures; retrying just wastes time.
            if isinstance(exc, (NoDataFoundError, ValueError)):
                raise
            if attempt < retries:
                time.sleep(retry_backoff * (2**attempt))
                continue
            raise

    if last_error:
        raise last_error
    raise RuntimeError(f"Unknown reliability error in {func_name}")
