from __future__ import annotations

from typing import Any

from app.strategy.market_data_provider import normalize_a_share_code
from app.strategy.models import (
    EngineAdviceResult,
    HoldingScore,
    StockSignal,
    SwapSuggestion,
)
from app.strategy.position_model import calculate_position_capacity
from app.strategy.risk_rules import (
    _get_attr,
    _get_current_stock_position,
    _normalize_stock_code,
    _to_float,
    check_hard_risk_rules,
)
from app.strategy.signal_model import calculate_signal_multiplier

RULE_ENGINE_VERSION = "v1.1.0"

# Swap threshold: holdings scoring below this are flagged as sell candidates
_SWAP_SCORE_THRESHOLD = 0.20


def _score_holdings(
    holdings: list[Any],
    profile: Any,
    signals: dict[str, StockSignal] | None,
) -> list[HoldingScore]:
    """Score every holding: signal_multiplier × position_health. Lower = worse."""
    single_limit = max(0.01, _to_float(_get_attr(profile, "single_stock_position_limit_pct", 0.10), 0.10))
    scored: list[HoldingScore] = []

    for h in holdings or []:
        code = _normalize_stock_code(_get_attr(h, "stock_code", ""))
        if not code:
            continue

        current_pct = max(0.0, _to_float(_get_attr(h, "asset_position_pct", 0.0), 0.0))
        if current_pct <= 0:
            continue

        position_health = max(0.0, min(1.0, 1.0 - current_pct / single_limit))

        signal_mult = 0.5  # neutral default
        if signals:
            sig = signals.get(code)
            if sig is not None:
                result = calculate_signal_multiplier(profile, sig)
                signal_mult = float(result.multiplier)

        score = round(signal_mult * position_health, 4)
        stock_name = str(_get_attr(h, "stock_name", "") or "")

        scored.append(HoldingScore(
            stock_code=code,
            stock_name=stock_name,
            score=score,
            signal_multiplier=round(signal_mult, 4),
            position_health=round(position_health, 4),
            current_position_pct=round(current_pct, 4),
            single_stock_limit=round(single_limit, 4),
        ))

    scored.sort(key=lambda x: x.score)
    return scored


def _build_swap_chain(
    scored: list[HoldingScore],
    total_assets: float,
) -> tuple[list[SwapSuggestion], float]:
    """Identify bottom-scoring holdings as sell candidates. Return suggestions + total freed cash."""
    suggestions: list[SwapSuggestion] = []
    total_freed = 0.0

    for hs in scored:
        if hs.score >= _SWAP_SCORE_THRESHOLD:
            continue
        if hs.current_position_pct <= 0.001:
            continue

        # Reduce to 70% of single-stock limit or 25% haircut, whichever reduces more
        healthy_target_pct = hs.single_stock_limit * 0.7
        reduce_pct = max(hs.current_position_pct - healthy_target_pct, hs.current_position_pct * 0.25)
        reduce_pct = min(reduce_pct, hs.current_position_pct)  # can't reduce more than 100%
        reduce_pct = round(max(0.0, reduce_pct), 4)
        if reduce_pct <= 0.001:
            continue

        reduce_amount = round(total_assets * reduce_pct, 2)
        if reduce_amount <= 0:
            continue

        reason_parts = []
        if hs.signal_multiplier < 0.4:
            reason_parts.append("信号偏弱")
        if hs.position_health < 0.3:
            reason_parts.append("仓位逼近上限")
        if not reason_parts:
            reason_parts.append("综合评分偏低")

        suggestions.append(SwapSuggestion(
            stock_code=hs.stock_code,
            stock_name=hs.stock_name,
            score=hs.score,
            current_position_pct=hs.current_position_pct,
            suggested_reduce_pct=reduce_pct,
            suggested_reduce_amount=reduce_amount,
            reason="；".join(reason_parts),
        ))
        total_freed += reduce_amount

    return suggestions, round(total_freed, 2)


def _resolve_target_stock_code(task: Any, target_signal: StockSignal | None) -> str:
    task_code = normalize_a_share_code(str(_get_attr(task, "stock_code", "") or ""))
    if task_code:
        return task_code
    if target_signal and target_signal.stock_code:
        return normalize_a_share_code(target_signal.stock_code)
    return ""


def _resolve_target_industry(holdings: list[Any], target_stock_code: str) -> str | None:
    normalized = _normalize_stock_code(target_stock_code)
    if not normalized:
        return None
    for holding in holdings or []:
        code = _normalize_stock_code(_get_attr(holding, "stock_code", ""))
        if code != normalized:
            continue
        industry = str(_get_attr(holding, "industry", "") or "").strip()
        if industry:
            return industry
    return None


def _get_intent(task: Any) -> str:
    intent = str(_get_attr(task, "intent_type", "诊股") or "").strip()
    if "加仓" in intent:
        return "加仓"
    if "减仓" in intent or "卖" in intent:
        return "减仓"
    if "买" in intent or "建仓" in intent:
        return "买入"
    if "观察" in intent:
        return "观察"
    if "诊股" in intent:
        return "诊股"
    return intent or "诊股"


def _build_capacity_detail(capacity) -> dict:
    return {
        "max_allowed_amount": float(capacity.max_allowed_amount),
        "max_allowed_position_pct": float(capacity.max_allowed_position_pct),
        "total_position_room": float(capacity.total_position_room),
        "single_stock_room": float(capacity.single_stock_room),
        "industry_room": float(capacity.industry_room),
        "cash_room": float(capacity.cash_room),
        "risk_based_position_pct": float(capacity.risk_based_position_pct),
        "limiting_factor": str(capacity.limiting_factor or "-"),
    }


def _build_signal_detail(signal_result, target_signal: StockSignal | None) -> dict:
    return {
        "multiplier": float(signal_result.multiplier),
        "timing_signal": target_signal.timing_signal if target_signal else None,
        "signal_confidence": target_signal.signal_confidence if target_signal else None,
        "data_complete": bool(target_signal.data_complete) if target_signal else False,
        "current_price": target_signal.current_price if target_signal else None,
        "price_change_pct_5d": target_signal.price_change_pct_5d if target_signal else None,
        "price_change_pct_20d": target_signal.price_change_pct_20d if target_signal else None,
        "volatility_20d": target_signal.volatility_20d if target_signal else None,
        "drawdown_60d_pct": target_signal.drawdown_60d_pct if target_signal else None,
        "reason_codes": list(signal_result.reason_codes),
        "risk_codes": list(signal_result.risk_codes),
    }


def _build_risk_rule_detail(rule_result) -> dict:
    return {
        "blocked": bool(rule_result.blocked),
        "action": rule_result.action,
        "suitability": rule_result.suitability,
        "message": rule_result.message,
        "reason_codes": list(rule_result.reason_codes),
        "risk_codes": list(rule_result.risk_codes),
    }


def _build_blocked_result(
    rule_result,
    signal_result=None,
    *,
    market_data_status: str,
    fallback_reason: str | None = None,
) -> EngineAdviceResult:
    risk_codes = list(rule_result.risk_codes)
    reason_codes = list(rule_result.reason_codes)
    if signal_result is not None:
        risk_codes.extend([code for code in signal_result.risk_codes if code not in risk_codes])
        reason_codes.extend([code for code in signal_result.reason_codes if code not in reason_codes])

    risk_rule_detail = _build_risk_rule_detail(rule_result)
    signal_detail = _build_signal_detail(signal_result, None) if signal_result is not None else None

    return EngineAdviceResult(
        suitability=rule_result.suitability,
        action=rule_result.action,
        suggested_position_pct=0.0,
        suggested_amount=0.0,
        execution_style="暂不交易",
        core_reasons=[rule_result.message or "命中风控规则，策略阻断"],
        key_risks=rule_result.risk_codes or ["RISK_RULE_BLOCKED"],
        add_position_condition="待风控限制解除后再评估。",
        reduce_position_condition="若风险继续上升，执行分批降仓。",
        confidence_level=rule_result.confidence_level,
        reason_codes=reason_codes,
        risk_codes=risk_codes,
        rule_engine_version=RULE_ENGINE_VERSION,
        capacity_detail={
            "max_allowed_amount": 0.0,
            "max_allowed_position_pct": 0.0,
            "total_position_room": 0.0,
            "single_stock_room": 0.0,
            "industry_room": 0.0,
            "cash_room": 0.0,
            "risk_based_position_pct": 0.0,
            "limiting_factor": "风控阻断",
        },
        signal_detail=signal_detail,
        risk_rule_detail=risk_rule_detail,
        market_data_status=market_data_status,
        fallback_reason=fallback_reason,
        swap_suggestions=[],
        swap_freed_cash=0.0,
    )


def _default_no_target_result(market_data_status: str = "unknown") -> EngineAdviceResult:
    return EngineAdviceResult(
        suitability="观察",
        action="不操作",
        suggested_position_pct=0.0,
        suggested_amount=0.0,
        execution_style="暂不交易",
        core_reasons=["缺少目标股票代码，无法生成个性化建议。"],
        key_risks=["MISSING_TARGET_STOCK_CODE"],
        add_position_condition="补充目标股票代码后再分析。",
        reduce_position_condition="若已有持仓超限，优先控制仓位。",
        confidence_level="中",
        reason_codes=["MISSING_TARGET_STOCK_CODE"],
        risk_codes=["INPUT_DATA_INCOMPLETE"],
        rule_engine_version=RULE_ENGINE_VERSION,
        capacity_detail={
            "max_allowed_amount": 0.0,
            "max_allowed_position_pct": 0.0,
            "total_position_room": 0.0,
            "single_stock_room": 0.0,
            "industry_room": 0.0,
            "cash_room": 0.0,
            "risk_based_position_pct": 0.0,
            "limiting_factor": "目标缺失",
        },
        signal_detail={
            "multiplier": 0.0,
            "timing_signal": None,
            "signal_confidence": None,
            "data_complete": False,
            "current_price": None,
            "price_change_pct_5d": None,
            "price_change_pct_20d": None,
            "volatility_20d": None,
            "drawdown_60d_pct": None,
            "reason_codes": ["NO_TARGET"],
            "risk_codes": ["INPUT_DATA_INCOMPLETE"],
        },
        risk_rule_detail={
            "blocked": True,
            "action": "不操作",
            "suitability": "观察",
            "message": "缺少目标股票代码",
            "reason_codes": ["MISSING_TARGET_STOCK_CODE"],
            "risk_codes": ["INPUT_DATA_INCOMPLETE"],
        },
        market_data_status=market_data_status,
        swap_suggestions=[],
        swap_freed_cash=0.0,
    )


def _build_execution_style(intent: str, action: str, multiplier: float) -> str:
    if intent == "减仓" or action in {"分批减仓", "清仓规避"}:
        return "逢高分批减仓"
    if action in {"买入", "小仓位试探", "小幅加仓"}:
        if multiplier >= 0.7:
            return "分批执行，避免一次性成交"
        return "先小仓位试探，确认后再加仓"
    if action in {"持有观察", "观察", "不操作"}:
        return "暂不交易，等待条件触发"
    return "分批执行"


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def generate_personalized_advice(
    profile: Any,
    snapshot: Any,
    holdings: list[Any],
    task: Any,
    target_signal: StockSignal | None = None,
    analysis_summary: str | None = None,
    market_data_status: str = "unknown",
    holdings_signals: dict[str, StockSignal] | None = None,
) -> EngineAdviceResult:
    target_stock_code = _resolve_target_stock_code(task, target_signal)
    if not target_stock_code:
        return _default_no_target_result(market_data_status=market_data_status)

    target_industry = _resolve_target_industry(holdings, target_stock_code)
    intent = _get_intent(task)
    total_assets = max(0.0, _to_float(_get_attr(snapshot, "total_assets", 0.0), 0.0))

    rule_result = check_hard_risk_rules(
        profile=profile,
        snapshot=snapshot,
        holdings=holdings,
        task=task,
        target_stock_code=target_stock_code,
        target_industry=target_industry,
    )

    signal_result = calculate_signal_multiplier(profile, target_signal)
    signal_detail = _build_signal_detail(signal_result, target_signal)
    risk_rule_detail = _build_risk_rule_detail(rule_result)

    if rule_result.blocked:
        return _build_blocked_result(
            rule_result,
            signal_result,
            market_data_status=market_data_status,
            fallback_reason="hard_risk_blocked",
        )

    capacity = calculate_position_capacity(
        profile=profile,
        snapshot=snapshot,
        holdings=holdings,
        task=task,
        target_stock_code=target_stock_code,
        target_industry=target_industry,
    )
    capacity_detail = _build_capacity_detail(capacity)

    # --- Swap chain: score all holdings, identify sell candidates ---
    scored = _score_holdings(holdings, profile, holdings_signals)
    swap_suggestions, swap_freed_cash = _build_swap_chain(scored, total_assets)

    reason_codes = list(dict.fromkeys(rule_result.reason_codes + signal_result.reason_codes + [f"LIMIT_{capacity.limiting_factor}"]))
    risk_codes = list(dict.fromkeys(rule_result.risk_codes + signal_result.risk_codes))

    suggested_amount = 0.0
    suggested_position_pct = 0.0
    action = "观察"
    suitability = "观察"

    current_stock_position_pct = _get_current_stock_position(holdings, target_stock_code)
    single_limit = _to_float(_get_attr(profile, "single_stock_position_limit_pct", 0.10), 0.10)
    if single_limit <= 0:
        single_limit = 0.10

    if intent in {"买入", "加仓"}:
        effective_capacity = capacity.max_allowed_amount + swap_freed_cash
        suggested_amount = effective_capacity * signal_result.multiplier
        suggested_amount = round(max(0.0, suggested_amount), 2)
        suggested_position_pct = round((suggested_amount / total_assets), 4) if total_assets > 0 else 0.0
        if suggested_amount <= 0:
            action = "观察"
            suitability = "观察"
            suggested_position_pct = 0.0
        elif intent == "加仓":
            action = "小幅加仓"
            suitability = "分批加仓" if signal_result.multiplier >= 0.6 else "小仓位试探"
        else:
            action = "买入" if signal_result.multiplier >= 0.65 else "小仓位试探"
            suitability = "适度配置" if signal_result.multiplier >= 0.65 else "小仓位试探"
    elif intent == "减仓":
        reduce_pct = min(max(current_stock_position_pct * 0.25, 0.0), 0.10)
        if current_stock_position_pct > single_limit:
            reduce_pct = max(reduce_pct, current_stock_position_pct - single_limit)
        if reduce_pct > 0 and total_assets > 0:
            suggested_amount = round(total_assets * reduce_pct, 2)
            suggested_position_pct = round(-reduce_pct, 4)
            action = "分批减仓"
            suitability = "仓位偏高"
        else:
            action = "观察"
            suitability = "观察"
            suggested_amount = 0.0
            suggested_position_pct = 0.0
    elif intent == "观察":
        action = "观察"
        suitability = "观察"
    elif intent == "诊股":
        if current_stock_position_pct > single_limit:
            action = "调整仓位"
            suitability = "仓位偏高"
        else:
            action = "持有观察"
            suitability = "观察"
    else:
        action = "观察"
        suitability = "观察"

    if suggested_amount <= 0 and action in {"买入", "小仓位试探", "小幅加仓"}:
        action = "观察"
        suitability = "观察"
        suggested_position_pct = 0.0

    suggested_amount = round(_clamp(suggested_amount, 0.0, 10**12), 2)
    suggested_position_pct = round(suggested_position_pct, 4)

    execution_style = _build_execution_style(intent, action, signal_result.multiplier)

    summary = (analysis_summary or "").strip()
    summary_line = summary[:80] if summary else ""
    core_reasons = [
        f"仓位容量约束：{capacity.limiting_factor}。",
        f"信号乘数：{signal_result.multiplier:.2f}（{signal_result.message}）。",
    ]
    if summary_line:
        core_reasons.append(f"分析摘要参考：{summary_line}")

    key_risks = [
        "市场波动可能导致建议偏离预期。",
        "执行中需持续监控仓位与集中度约束。",
    ]
    if risk_codes:
        key_risks = [f"风险标签：{', '.join(risk_codes[:3])}"] + key_risks[:1]

    confidence_level = signal_result.confidence_level
    if action in {"观察", "不操作"} and suggested_amount == 0:
        confidence_level = "高" if rule_result.confidence_level == "高" else confidence_level

    return EngineAdviceResult(
        suitability=suitability,
        action=action,
        suggested_position_pct=suggested_position_pct,
        suggested_amount=suggested_amount,
        execution_style=execution_style,
        core_reasons=core_reasons[:3],
        key_risks=key_risks[:2],
        add_position_condition="总仓位、单股仓位与行业集中度均满足限制，且信号未恶化时再加仓。",
        reduce_position_condition="当仓位超限、信号转弱或波动风险显著上升时执行减仓。",
        confidence_level=confidence_level,
        reason_codes=reason_codes,
        risk_codes=risk_codes,
        rule_engine_version=RULE_ENGINE_VERSION,
        capacity_detail=capacity_detail,
        signal_detail=signal_detail,
        risk_rule_detail=risk_rule_detail,
        market_data_status=market_data_status,
        fallback_reason=None,
        swap_suggestions=swap_suggestions,
        swap_freed_cash=swap_freed_cash,
    )
