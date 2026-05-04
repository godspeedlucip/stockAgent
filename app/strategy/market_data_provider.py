from __future__ import annotations

import json
import logging
import math
import statistics
import time
import urllib.error
import urllib.request
from typing import Any

from app.strategy.models import StockSignal

logger = logging.getLogger(__name__)


def normalize_a_share_code(code: str) -> str:
    raw = (code or "").strip()
    if not raw:
        return ""

    lower = raw.lower().replace(" ", "")
    if lower.startswith(("sh.", "sz.")):
        prefix, base = lower.split(".", 1)
        if len(base) == 6 and base.isdigit():
            return f"{prefix}.{base}"
        cleaned = "".join(ch for ch in base if ch.isdigit())
        if len(cleaned) == 6:
            return f"{prefix}.{cleaned}"
        logger.debug("unrecognized A-share code with market prefix: %s", raw)
        return lower

    if lower.startswith(("sh", "sz")) and len(lower) >= 8:
        prefix = lower[:2]
        base = "".join(ch for ch in lower[2:] if ch.isdigit())
        if len(base) == 6:
            return f"{prefix}.{base}"

    digits = "".join(ch for ch in lower if ch.isdigit())
    if len(digits) == 6:
        if digits.startswith(("600", "601", "603", "605", "688")):
            return f"sh.{digits}"
        if digits.startswith(("000", "001", "002", "003", "300", "301")):
            return f"sz.{digits}"

    cleaned = lower
    logger.debug("unable to standardize A-share code: %s -> %s", raw, cleaned)
    return cleaned


def _safe_float(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _round_optional(value: float | None, digits: int = 6) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


class TTLCache:
    def __init__(self) -> None:
        self._store: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any:
        item = self._store.get(key)
        if not item:
            return None
        expire_at, value = item
        if expire_at < time.time():
            self._store.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any, ttl_sec: int) -> None:
        if ttl_sec <= 0:
            return
        self._store[key] = (time.time() + ttl_sec, value)


class MarketDataProvider:
    def fetch_realtime_quotes(self, codes: list[str]) -> dict[str, dict]:
        del codes
        return {}

    def fetch_kline(self, codes: list[str], lookback_days: int = 80) -> dict[str, list[dict]]:
        del codes
        del lookback_days
        return {}

    def fetch_signals(self, codes: list[str]) -> dict[str, StockSignal]:
        del codes
        return {}


class StubMarketDataProvider(MarketDataProvider):
    pass


def _returns_from_closes(closes: list[float]) -> list[float]:
    rets: list[float] = []
    for idx in range(1, len(closes)):
        prev = closes[idx - 1]
        curr = closes[idx]
        if prev <= 0:
            continue
        rets.append(curr / prev - 1.0)
    return rets


def _max_drawdown_from_peak(current_price: float | None, closes: list[float], lookback: int = 60) -> float | None:
    if current_price is None or current_price <= 0:
        return None
    if not closes:
        return None
    window = closes[-lookback:]
    peak = max(window) if window else None
    if not peak or peak <= 0:
        return None
    return current_price / peak - 1.0


def build_stock_signal_from_market_data(
    stock_code: str,
    quote: dict | None,
    kline: list[dict] | None,
) -> StockSignal:
    normalized_code = normalize_a_share_code(stock_code)
    rows = kline or []
    closes = [_safe_float(row.get("close")) for row in rows]
    closes = [x for x in closes if x is not None and x > 0]

    quote_price = _safe_float((quote or {}).get("current_price"))
    current_price = quote_price
    if current_price is None and closes:
        current_price = closes[-1]

    quote_pct_1d = _safe_float((quote or {}).get("price_change_pct_1d"))
    price_change_pct_1d = quote_pct_1d
    if price_change_pct_1d is None and len(closes) >= 2 and closes[-2] > 0 and current_price is not None:
        price_change_pct_1d = current_price / closes[-2] - 1.0

    price_change_pct_5d = None
    if len(closes) >= 6 and closes[-6] > 0 and current_price is not None:
        price_change_pct_5d = current_price / closes[-6] - 1.0

    price_change_pct_20d = None
    if len(closes) >= 21 and closes[-21] > 0 and current_price is not None:
        price_change_pct_20d = current_price / closes[-21] - 1.0

    ma5 = statistics.fmean(closes[-5:]) if len(closes) >= 5 else None
    ma20 = statistics.fmean(closes[-20:]) if len(closes) >= 20 else None
    ma60 = statistics.fmean(closes[-60:]) if len(closes) >= 60 else None

    distance_to_ma20_pct = None
    if current_price is not None and ma20 is not None and ma20 > 0:
        distance_to_ma20_pct = (current_price - ma20) / ma20

    volatility_20d = None
    if len(closes) >= 21:
        recent_returns = _returns_from_closes(closes[-21:])
        if len(recent_returns) >= 2:
            volatility_20d = statistics.stdev(recent_returns)

    drawdown_60d_pct = _max_drawdown_from_peak(current_price, closes, 60)

    data_complete = bool(current_price is not None and len(closes) >= 60)
    timing_signal = "观察"
    signal_confidence = 0.5

    if data_complete:
        if price_change_pct_20d is not None and ma20 is not None and current_price is not None:
            if price_change_pct_20d <= -0.20 and current_price < ma20:
                timing_signal = "观察"
                signal_confidence = 0.5
            elif volatility_20d is not None and volatility_20d > 0.04:
                timing_signal = "观察"
                signal_confidence = 0.5
            elif current_price > ma5 if (ma5 is not None) else False:
                if ma5 is not None and ma20 is not None and ma60 is not None and current_price > ma5 > ma20 > ma60:
                    timing_signal = "强买入"
                    signal_confidence = 0.8
                elif ma20 is not None and ma60 is not None and current_price > ma20 > ma60 and price_change_pct_20d > 0:
                    timing_signal = "买入"
                    signal_confidence = 0.7
                elif ma60 is not None and current_price < ma60:
                    timing_signal = "减仓"
                    signal_confidence = 0.7
                else:
                    timing_signal = "小仓位试探"
                    signal_confidence = 0.6
            elif ma60 is not None and current_price is not None and current_price < ma60:
                timing_signal = "减仓"
                signal_confidence = 0.7
            elif ma20 is not None and current_price is not None and current_price < ma20 and price_change_pct_20d < -0.10:
                timing_signal = "观察"
                signal_confidence = 0.6
            else:
                timing_signal = "小仓位试探"
                signal_confidence = 0.6
        else:
            timing_signal = "观察"
            signal_confidence = 0.5

    return StockSignal(
        stock_code=normalized_code or stock_code,
        current_price=_round_optional(current_price, 4),
        price_change_pct_1d=_round_optional(price_change_pct_1d, 6),
        price_change_pct_5d=_round_optional(price_change_pct_5d, 6),
        price_change_pct_20d=_round_optional(price_change_pct_20d, 6),
        ma5=_round_optional(ma5, 4),
        ma20=_round_optional(ma20, 4),
        ma60=_round_optional(ma60, 4),
        distance_to_ma20_pct=_round_optional(distance_to_ma20_pct, 6),
        volatility_20d=_round_optional(volatility_20d, 6),
        drawdown_60d_pct=_round_optional(drawdown_60d_pct, 6),
        timing_signal=timing_signal,
        signal_confidence=_round_optional(signal_confidence, 4) or 0.5,
        data_complete=data_complete,
    )


class RealMarketDataProvider(MarketDataProvider):
    def __init__(
        self,
        *,
        timeout_sec: int = 5,
        quote_ttl_sec: int = 30,
        kline_ttl_sec: int = 600,
        cache: TTLCache | None = None,
    ) -> None:
        self.timeout_sec = max(1, int(timeout_sec))
        self.quote_ttl_sec = max(0, int(quote_ttl_sec))
        self.kline_ttl_sec = max(0, int(kline_ttl_sec))
        self.cache = cache or TTLCache()

    @staticmethod
    def _to_secid(code: str) -> str:
        normalized = normalize_a_share_code(code)
        if normalized.startswith("sh."):
            return f"1.{normalized.split('.', 1)[1]}"
        if normalized.startswith("sz."):
            return f"0.{normalized.split('.', 1)[1]}"
        return normalized

    def _get_json(self, url: str) -> dict | None:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, ValueError):
            return None

    def fetch_realtime_quotes(self, codes: list[str]) -> dict[str, dict]:
        result: dict[str, dict] = {}
        for code in codes or []:
            normalized = normalize_a_share_code(code)
            if not normalized:
                continue
            cache_key = f"quote:{normalized}"
            cached = self.cache.get(cache_key)
            if isinstance(cached, dict):
                result[normalized] = cached
                continue

            secid = self._to_secid(normalized)
            url = (
                "https://push2.eastmoney.com/api/qt/stock/get"
                f"?invt=2&fltt=2&secid={secid}&fields=f57,f43,f170,f58,f124"
            )
            payload = self._get_json(url)
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, dict):
                continue

            price_raw = _safe_float(data.get("f43"))
            current_price = (price_raw / 100.0) if price_raw is not None else None
            pct_raw = _safe_float(data.get("f170"))
            price_change_pct_1d = (pct_raw / 100.0) if pct_raw is not None else None
            quote_item = {
                "stock_code": normalized,
                "current_price": current_price,
                "price_change_pct_1d": price_change_pct_1d,
                "trade_time": str(data.get("f124", "")),
            }
            result[normalized] = quote_item
            self.cache.set(cache_key, quote_item, self.quote_ttl_sec)
        return result

    def fetch_kline(self, codes: list[str], lookback_days: int = 80) -> dict[str, list[dict]]:
        result: dict[str, list[dict]] = {}
        lmt = max(80, int(lookback_days))
        for code in codes or []:
            normalized = normalize_a_share_code(code)
            if not normalized:
                continue
            cache_key = f"kline:{normalized}:{lmt}"
            cached = self.cache.get(cache_key)
            if isinstance(cached, list):
                result[normalized] = cached
                continue

            secid = self._to_secid(normalized)
            url = (
                "https://push2his.eastmoney.com/api/qt/stock/kline/get"
                f"?secid={secid}&klt=101&fqt=1&lmt={lmt}"
                "&fields1=f1,f2,f3,f4,f5,f6"
                "&fields2=f51,f52,f53,f54,f55,f56,f57,f58"
            )
            payload = self._get_json(url)
            data = payload.get("data") if isinstance(payload, dict) else None
            klines = data.get("klines") if isinstance(data, dict) else None
            if not isinstance(klines, list):
                continue

            rows: list[dict] = []
            for line in klines:
                if not isinstance(line, str):
                    continue
                parts = line.split(",")
                if len(parts) < 6:
                    continue
                open_price = _safe_float(parts[1])
                close_price = _safe_float(parts[2])
                high_price = _safe_float(parts[3])
                low_price = _safe_float(parts[4])
                volume = _safe_float(parts[5], 0.0)
                rows.append(
                    {
                        "date": parts[0],
                        "open": open_price,
                        "close": close_price,
                        "high": high_price,
                        "low": low_price,
                        "volume": volume,
                    }
                )
            if rows:
                result[normalized] = rows
                self.cache.set(cache_key, rows, self.kline_ttl_sec)
        return result

    def fetch_signals(self, codes: list[str]) -> dict[str, StockSignal]:
        normalized_codes = [normalize_a_share_code(code) for code in (codes or [])]
        normalized_codes = sorted({code for code in normalized_codes if code})
        if not normalized_codes:
            return {}
        try:
            quotes = self.fetch_realtime_quotes(normalized_codes)
            klines = self.fetch_kline(normalized_codes, lookback_days=80)
            signals: dict[str, StockSignal] = {}
            for code in normalized_codes:
                signal = build_stock_signal_from_market_data(
                    stock_code=code,
                    quote=quotes.get(code),
                    kline=klines.get(code),
                )
                signals[code] = signal
            return signals
        except Exception as exc:  # noqa: BLE001
            logger.warning("real market provider failed to fetch signals: %s", exc)
            return {}


def create_market_data_provider(settings: Any | None = None) -> MarketDataProvider:
    if settings is None:
        try:
            from app.config import settings as global_settings  # local import to avoid cycle

            settings = global_settings
        except Exception:  # pragma: no cover
            settings = None

    provider_name = str(getattr(settings, "market_data_provider", "stub") or "stub").strip().lower()
    timeout_sec = int(getattr(settings, "market_data_timeout_sec", 5) or 5)
    quote_ttl_sec = int(getattr(settings, "market_data_cache_quote_ttl_sec", 30) or 30)
    kline_ttl_sec = int(getattr(settings, "market_data_cache_kline_ttl_sec", 600) or 600)

    if provider_name != "real":
        return StubMarketDataProvider()

    try:
        return RealMarketDataProvider(
            timeout_sec=timeout_sec,
            quote_ttl_sec=quote_ttl_sec,
            kline_ttl_sec=kline_ttl_sec,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to initialize real market provider, fallback to stub: %s", exc)
        return StubMarketDataProvider()

