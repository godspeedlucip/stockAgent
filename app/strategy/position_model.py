from __future__ import annotations

from typing import Any

from app.strategy.models import PositionCapacity
from app.strategy.risk_rules import _get_attr, _get_current_stock_position, _get_industry_position, _to_float


def _clamp_non_negative(value: float) -> float:
    return max(0.0, float(value))


def _resolve_risk_based_position_pct(profile: Any, single_stock_limit: float) -> float:
    risk_profile = str(_get_attr(profile, "risk_profile", "平衡") or "").strip()
    if "保守" in risk_profile:
        return min(0.02, single_stock_limit * 0.5)
    if "激进" in risk_profile:
        return min(0.10, single_stock_limit)
    return min(0.05, single_stock_limit * 0.7)


def calculate_position_capacity(
    profile: Any,
    snapshot: Any,
    holdings: list[Any],
    task: Any,
    target_stock_code: str,
    target_industry: str | None = None,
) -> PositionCapacity:
    del task  # reserved for future dynamic capacity logic

    total_assets = _clamp_non_negative(_to_float(_get_attr(snapshot, "total_assets", 0.0), 0.0))
    available_cash = _clamp_non_negative(_to_float(_get_attr(snapshot, "available_cash", 0.0), 0.0))
    current_total_position_pct = _clamp_non_negative(_to_float(_get_attr(snapshot, "total_position_pct", 0.0), 0.0))

    single_stock_limit = _to_float(_get_attr(profile, "single_stock_position_limit_pct", 0.10), 0.10)
    total_position_limit = _to_float(_get_attr(profile, "total_position_limit_pct", 0.80), 0.80)
    industry_limit = _to_float(_get_attr(profile, "industry_concentration_limit_pct", 0.30), 0.30)

    if single_stock_limit <= 0:
        single_stock_limit = 0.10
    if total_position_limit <= 0:
        total_position_limit = 0.80
    if industry_limit <= 0:
        industry_limit = 0.30

    current_stock_position_pct = _get_current_stock_position(holdings, target_stock_code)
    total_position_room = _clamp_non_negative(total_position_limit - current_total_position_pct)
    single_stock_room = _clamp_non_negative(single_stock_limit - current_stock_position_pct)

    if target_industry:
        current_industry_position_pct = _get_industry_position(holdings, target_industry)
        industry_room = _clamp_non_negative(industry_limit - current_industry_position_pct)
    else:
        industry_room = 1.0

    cash_room = _clamp_non_negative(available_cash / total_assets) if total_assets > 0 else 0.0
    risk_based_position_pct = _clamp_non_negative(_resolve_risk_based_position_pct(profile, single_stock_limit))

    if total_assets <= 0 or available_cash <= 0:
        return PositionCapacity(
            max_allowed_amount=0.0,
            max_allowed_position_pct=0.0,
            total_position_room=total_position_room,
            single_stock_room=single_stock_room,
            industry_room=industry_room,
            cash_room=cash_room,
            risk_based_position_pct=risk_based_position_pct,
            limiting_factor="可用现金" if available_cash <= 0 else "总资产异常",
        )

    max_single_trade_amount = _to_float(_get_attr(profile, "max_single_trade_amount", available_cash), available_cash)
    if max_single_trade_amount <= 0:
        max_single_trade_amount = available_cash

    components = {
        "单笔交易上限": _clamp_non_negative(max_single_trade_amount),
        "总仓位空间": _clamp_non_negative(total_assets * total_position_room),
        "单股仓位空间": _clamp_non_negative(total_assets * single_stock_room),
        "行业集中度空间": _clamp_non_negative(total_assets * industry_room),
        "可用现金": _clamp_non_negative(available_cash),
        "风险偏好仓位": _clamp_non_negative(total_assets * risk_based_position_pct),
    }

    limiting_factor = min(components, key=components.get)
    max_allowed_amount = _clamp_non_negative(components[limiting_factor])
    max_allowed_position_pct = _clamp_non_negative(max_allowed_amount / total_assets) if total_assets > 0 else 0.0

    if max_allowed_amount <= 0:
        max_allowed_position_pct = 0.0

    return PositionCapacity(
        max_allowed_amount=round(max_allowed_amount, 2),
        max_allowed_position_pct=round(max_allowed_position_pct, 4),
        total_position_room=round(total_position_room, 4),
        single_stock_room=round(single_stock_room, 4),
        industry_room=round(industry_room, 4),
        cash_room=round(cash_room, 4),
        risk_based_position_pct=round(risk_based_position_pct, 4),
        limiting_factor=limiting_factor,
    )
