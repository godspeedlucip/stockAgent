from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime
from typing import Any

from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from src.tools.mcp_config import SERVER_CONFIGS
from src.utils.execution_logger import get_execution_logger
from src.utils.logging_config import ERROR_ICON, SUCCESS_ICON, WAIT_ICON, setup_logger

logger = setup_logger(__name__)

_mcp_client_instance = None
_mcp_tools = None
_mcp_init_lock = asyncio.Lock()

_tool_cache: dict[str, dict[str, Any]] = {}
_tool_cache_lock = asyncio.Lock()
_tool_inflight: dict[str, asyncio.Future] = {}
_tool_inflight_lock = asyncio.Lock()
_tool_call_semaphore: asyncio.Semaphore | None = None

_FINANCIAL_QUARTER_TOOLS = {
    "get_profit_data",
    "get_balance_data",
    "get_cash_flow_data",
    "get_dupont_data",
    "get_growth_data",
    "get_operation_data",
}


def _cache_ttl_seconds() -> int:
    return max(1, int(os.getenv("MCP_TOOL_CACHE_TTL_SECONDS", "600")))


def _max_tool_concurrency() -> int:
    return max(1, int(os.getenv("MCP_TOOL_MAX_CONCURRENCY", "6")))


def _enable_inflight_dedupe() -> bool:
    return os.getenv("MCP_ENABLE_INFLIGHT_DEDUPE", "true").strip().lower() in {"1", "true", "yes", "on"}


def _get_tool_call_semaphore() -> asyncio.Semaphore:
    global _tool_call_semaphore
    if _tool_call_semaphore is None:
        _tool_call_semaphore = asyncio.Semaphore(_max_tool_concurrency())
    return _tool_call_semaphore


def _cache_key(tool_name: str, kwargs: dict[str, Any]) -> str:
    payload = {"tool": tool_name, "kwargs": kwargs}
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)


def _derive_tool_status(result: Any) -> tuple[bool, str | None]:
    text = str(result or "").strip()
    if not text:
        return True, None

    lowered = text.lower()

    # no_data is a valid business state, not a technical failure
    if "status=no_data" in lowered or '"status": "no_data"' in lowered:
        return True, None

    error_patterns = [
        r"\berror[:：]",
        r"unexpected error",
        r"failed to",
        r"tool not found",
    ]
    for pattern in error_patterns:
        if re.search(pattern, lowered):
            first_line = text.splitlines()[0][:300]
            return False, first_line
    return True, None


def _latest_disclosed_financial_period(today: datetime) -> tuple[int, int]:
    y = today.year
    md = (today.month, today.day)
    if md <= (4, 30):
        return y - 1, 3
    if md <= (8, 31):
        return y, 1
    if md <= (10, 31):
        return y, 2
    return y, 3


def _is_future_financial_period(year: int, quarter: int, today: datetime) -> bool:
    latest_year, latest_q = _latest_disclosed_financial_period(today)
    return (year, quarter) > (latest_year, latest_q)


def _maybe_skip_unreleased_financial_period(tool_name: str, kwargs: dict[str, Any]) -> str | None:
    if tool_name not in _FINANCIAL_QUARTER_TOOLS:
        return None
    try:
        year = int(kwargs.get("year"))
        quarter = int(kwargs.get("quarter"))
    except Exception:
        return None
    if quarter not in (1, 2, 3, 4):
        return None

    today = datetime.now()
    if _is_future_financial_period(year, quarter, today):
        ly, lq = _latest_disclosed_financial_period(today)
        return (
            f"Skipped: financial period {year}Q{quarter} is likely not disclosed yet. "
            f"Latest expected disclosed period is {ly}Q{lq}."
        )
    return None


def _log_tool_event(tool_name: str, kwargs: dict[str, Any], output: Any, execution_time: float, success: bool, error: str | None = None):
    try:
        get_execution_logger().log_tool_usage(
            agent_name="mcp_client",
            tool_name=tool_name,
            tool_input=kwargs,
            tool_output=output,
            execution_time=execution_time,
            success=success,
            error=error,
        )
    except Exception:
        pass


def _wrap_tool_with_cache(tool):
    tool_name = getattr(tool, "name", "unknown_tool")
    args_schema = getattr(tool, "args_schema", None)
    description = getattr(tool, "description", "") or ""

    async def _cached_arun(**kwargs):
        start = time.time()

        skip_msg = _maybe_skip_unreleased_financial_period(tool_name, kwargs)
        if skip_msg is not None:
            _log_tool_event(tool_name, kwargs, skip_msg, time.time() - start, True, None)
            return skip_msg

        key = _cache_key(tool_name, kwargs)
        now = time.time()
        ttl = _cache_ttl_seconds()

        async with _tool_cache_lock:
            cached = _tool_cache.get(key)
            if cached and now - float(cached["ts"]) <= ttl:
                logger.info(f"{SUCCESS_ICON} Tool cache hit: {tool_name}")
                success, error = _derive_tool_status(cached["value"])
                _log_tool_event(tool_name, kwargs, cached["value"], time.time() - start, success, error)
                return cached["value"]

        if not _enable_inflight_dedupe():
            try:
                async with _get_tool_call_semaphore():
                    result = await tool.ainvoke(kwargs)
                async with _tool_cache_lock:
                    _tool_cache[key] = {"ts": time.time(), "value": result}
                success, error = _derive_tool_status(result)
                _log_tool_event(tool_name, kwargs, result, time.time() - start, success, error)
                return result
            except Exception as e:
                _log_tool_event(tool_name, kwargs, "", time.time() - start, False, str(e))
                raise

        owner = False
        wait_future: asyncio.Future
        async with _tool_inflight_lock:
            existing = _tool_inflight.get(key)
            if existing is not None:
                wait_future = existing
            else:
                wait_future = asyncio.get_running_loop().create_future()
                _tool_inflight[key] = wait_future
                owner = True

        if not owner:
            logger.info(f"{SUCCESS_ICON} Tool in-flight dedupe hit: {tool_name}")
            try:
                result = await wait_future
                success, error = _derive_tool_status(result)
                _log_tool_event(tool_name, kwargs, result, time.time() - start, success, error)
                return result
            except Exception as e:
                _log_tool_event(tool_name, kwargs, "", time.time() - start, False, str(e))
                raise

        try:
            async with _get_tool_call_semaphore():
                result = await tool.ainvoke(kwargs)
            async with _tool_cache_lock:
                _tool_cache[key] = {"ts": time.time(), "value": result}
            if not wait_future.done():
                wait_future.set_result(result)
            success, error = _derive_tool_status(result)
            _log_tool_event(tool_name, kwargs, result, time.time() - start, success, error)
            return result
        except Exception as e:
            if not wait_future.done():
                wait_future.set_exception(e)
            _log_tool_event(tool_name, kwargs, "", time.time() - start, False, str(e))
            raise
        finally:
            async with _tool_inflight_lock:
                if _tool_inflight.get(key) is wait_future:
                    _tool_inflight.pop(key, None)

    def _cached_run(**kwargs):
        # Fallback path; mainly used by sync callers.
        start = time.time()
        skip_msg = _maybe_skip_unreleased_financial_period(tool_name, kwargs)
        if skip_msg is not None:
            _log_tool_event(tool_name, kwargs, skip_msg, time.time() - start, True, None)
            return skip_msg

        key = _cache_key(tool_name, kwargs)
        now = time.time()
        ttl = _cache_ttl_seconds()
        cached = _tool_cache.get(key)
        if cached and now - float(cached["ts"]) <= ttl:
            logger.info(f"{SUCCESS_ICON} Tool cache hit: {tool_name}")
            success, error = _derive_tool_status(cached["value"])
            _log_tool_event(tool_name, kwargs, cached["value"], time.time() - start, success, error)
            return cached["value"]

        try:
            result = tool.invoke(kwargs)
            _tool_cache[key] = {"ts": time.time(), "value": result}
            success, error = _derive_tool_status(result)
            _log_tool_event(tool_name, kwargs, result, time.time() - start, success, error)
            return result
        except Exception as e:
            _log_tool_event(tool_name, kwargs, "", time.time() - start, False, str(e))
            raise

    return StructuredTool.from_function(
        func=_cached_run,
        coroutine=_cached_arun,
        name=tool_name,
        description=description,
        args_schema=args_schema,
    )


def _wrap_tools_with_cache(tools):
    wrapped = []
    for t in tools:
        try:
            wrapped.append(_wrap_tool_with_cache(t))
        except Exception:
            wrapped.append(t)
    return wrapped


def _filter_tools(tools, tool_names: list[str] | None):
    if not tool_names:
        return tools
    name_set = set(tool_names)
    filtered = [t for t in tools if getattr(t, "name", None) in name_set]
    logger.info(f"{SUCCESS_ICON} Filtered MCP tools: requested={len(tool_names)}, returned={len(filtered)}")
    return filtered


async def get_mcp_tools(tool_names: list[str] | None = None):
    global _mcp_client_instance, _mcp_tools

    if _mcp_tools is not None:
        logger.info(f"{SUCCESS_ICON} Returning cached MCP tools.")
        return _filter_tools(_mcp_tools, tool_names)

    async with _mcp_init_lock:
        if _mcp_tools is not None:
            logger.info(f"{SUCCESS_ICON} Returning cached MCP tools.")
            return _filter_tools(_mcp_tools, tool_names)

        logger.info(f"{WAIT_ICON} Initializing MultiServerMCPClient with config: {SERVER_CONFIGS}")
        try:
            _mcp_client_instance = MultiServerMCPClient(SERVER_CONFIGS)
            logger.info(f"{WAIT_ICON} Fetching tools from MCP server 'a_share_mcp_v2'...")
            loaded_tools = await _mcp_client_instance.get_tools()

            if not loaded_tools:
                logger.warning(f"{ERROR_ICON} No tools loaded from MCP server 'a_share_mcp_v2'.")
                _mcp_tools = []
                return []

            _mcp_tools = _wrap_tools_with_cache(loaded_tools)
            logger.info(f"{SUCCESS_ICON} Successfully loaded {len(_mcp_tools)} tools from 'a_share_mcp_v2'.")
            return _filter_tools(_mcp_tools, tool_names)
        except Exception as e:
            logger.error(f"{ERROR_ICON} Failed to initialize MCP client or load tools: {e}", exc_info=True)
            _mcp_tools = []
            return []


async def close_mcp_client_sessions():
    global _mcp_client_instance, _mcp_tools, _tool_call_semaphore
    if _mcp_client_instance:
        logger.info(f"{WAIT_ICON} Closing MCP client sessions...")
    _mcp_client_instance = None
    _mcp_tools = None
    _tool_call_semaphore = None
