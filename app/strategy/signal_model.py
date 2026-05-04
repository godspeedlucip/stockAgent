from __future__ import annotations

from typing import Any

from app.strategy.models import SignalResult, StockSignal
from app.strategy.risk_rules import _get_attr, _to_float


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _to_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "是"}


def _timing_to_multiplier(timing_signal: str) -> float:
    text = (timing_signal or "").strip()
    mapping = {
        "强买入": 0.9,
        "买入": 0.7,
        "小仓位试探": 0.5,
        "观察": 0.3,
        "减仓": 0.0,
        "止损": 0.0,
    }
    return mapping.get(text, 0.4)


def calculate_signal_multiplier(profile: Any, signal: StockSignal | None) -> SignalResult:
    reason_codes: list[str] = []
    risk_codes: list[str] = []

    allow_chasing = _to_bool(_get_attr(profile, "allow_chasing", True), True)
    allow_bottom_fishing = _to_bool(_get_attr(profile, "allow_bottom_fishing", True), True)
    allow_high_volatility = _to_bool(_get_attr(profile, "allow_high_volatility", True), True)

    if signal is None:
        return SignalResult(
            multiplier=0.5,
            reason_codes=["NO_MARKET_SIGNAL"],
            risk_codes=[],
            confidence_level="中",
            message="缺少行情信号，按中性信号处理。",
        )

    multiplier = _timing_to_multiplier(signal.timing_signal)
    confidence_level = "中"
    if signal.signal_confidence >= 0.75:
        confidence_level = "高"
    elif signal.signal_confidence < 0.4:
        confidence_level = "低"

    if not signal.data_complete:
        multiplier = min(multiplier, 0.5)
        reason_codes.append("INCOMPLETE_MARKET_SIGNAL")
        confidence_level = "中" if confidence_level == "高" else confidence_level

    p5 = _to_float(signal.price_change_pct_5d, 0.0)
    p20 = _to_float(signal.price_change_pct_20d, 0.0)
    vol20 = _to_float(signal.volatility_20d, 0.0)

    if not allow_chasing and p5 > 0.08:
        multiplier *= 0.5
        reason_codes.append("NO_CHASING_PENALTY")
        risk_codes.append("CHASING_RISK")

    if not allow_bottom_fishing and p20 < -0.15:
        multiplier *= 0.5
        reason_codes.append("NO_BOTTOM_FISHING_PENALTY")
        risk_codes.append("BOTTOM_FISHING_RISK")

    if not allow_high_volatility and vol20 > 0.03:
        multiplier *= 0.5
        reason_codes.append("HIGH_VOLATILITY_PENALTY")
        risk_codes.append("HIGH_VOLATILITY_RISK")

    multiplier = _clamp(multiplier, 0.0, 1.0)
    if multiplier <= 0:
        confidence_level = "高" if signal.timing_signal in {"减仓", "止损"} else confidence_level

    if not reason_codes:
        reason_codes.append("SIGNAL_BASELINE_APPLIED")

    message = f"信号乘数={multiplier:.2f}，时机信号={signal.timing_signal or '未知'}。"
    return SignalResult(
        multiplier=round(multiplier, 4),
        reason_codes=reason_codes,
        risk_codes=risk_codes,
        confidence_level=confidence_level,
        message=message,
    )
