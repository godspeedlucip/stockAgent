from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

from pydantic import BaseModel, Field

from app.schemas.task_models import StructuredAnalysisResult
from app.schemas.user_context import UserInvestmentContext


class ConstraintResult(BaseModel):
    already_holding: bool
    allow_open_new_position: bool
    allow_add_position: bool
    is_blacklisted: bool
    is_whitelisted: bool
    current_stock_position_pct: float
    remaining_single_stock_pct: float
    remaining_total_position_pct: float
    max_additional_position_pct: float
    max_additional_amount: float
    industry_concentration_ok: bool
    triggered_constraints: List[str] = Field(default_factory=list)



def _normalize_stock_code(stock_code: str) -> str:
    return (stock_code or "").replace("sh.", "").replace("sz.", "").strip()



def _clip_non_negative(value: float) -> float:
    return max(0.0, float(value))



def evaluate_portfolio_constraints(context: UserInvestmentContext, stock_code: str) -> ConstraintResult:
    profile = context.profile
    snapshot = context.snapshot
    target_code = _normalize_stock_code(stock_code)

    single_limit = _clip_non_negative(profile.single_stock_position_limit_pct)
    total_limit = _clip_non_negative(profile.total_position_limit_pct)
    industry_limit = _clip_non_negative(profile.industry_concentration_limit_pct)

    current_total_pct = _clip_non_negative(snapshot.total_position_pct)
    available_cash = _clip_non_negative(snapshot.available_cash)
    total_assets = _clip_non_negative(snapshot.total_assets)

    target_holding = context.find_holding(target_code)
    already_holding = target_holding is not None
    current_stock_position_pct = _clip_non_negative(target_holding.asset_position_pct if target_holding else 0.0)

    blacklist = {_normalize_stock_code(item) for item in profile.blacklist_stocks}
    whitelist = {_normalize_stock_code(item) for item in profile.whitelist_stocks if _normalize_stock_code(item)}

    is_blacklisted = target_code in blacklist
    is_whitelisted = (target_code in whitelist) if whitelist else True

    remaining_single_stock_pct = _clip_non_negative(single_limit - current_stock_position_pct)
    remaining_total_position_pct = _clip_non_negative(total_limit - current_total_pct)

    allow_open_new_position = bool(
        snapshot.can_open_new_position is not False
        and remaining_total_position_pct > 0
        and not is_blacklisted
    )

    industry_totals: Dict[str, float] = defaultdict(float)
    for item in context.holdings:
        if item.industry:
            industry_totals[item.industry] += _clip_non_negative(item.asset_position_pct)

    target_industry = target_holding.industry if target_holding and target_holding.industry else ""
    industry_concentration_ok = True
    if target_industry and industry_limit > 0:
        industry_concentration_ok = industry_totals.get(target_industry, 0.0) <= industry_limit

    max_additional_position_pct = min(remaining_single_stock_pct, remaining_total_position_pct)
    by_assets = max_additional_position_pct * total_assets
    by_trade_limit = _clip_non_negative(profile.max_single_trade_amount)
    if by_trade_limit <= 0:
        by_trade_limit = by_assets

    max_additional_amount = min(by_assets, available_cash, by_trade_limit)
    max_additional_amount = _clip_non_negative(max_additional_amount)

    allow_add_position = bool(
        already_holding
        and max_additional_position_pct > 0
        and max_additional_amount > 0
        and not is_blacklisted
        and industry_concentration_ok
    )

    triggered_constraints: List[str] = []
    if is_blacklisted:
        triggered_constraints.append("BLACKLISTED_STOCK")
    if whitelist and not is_whitelisted:
        triggered_constraints.append("NOT_IN_WHITELIST")
    if not allow_open_new_position:
        triggered_constraints.append("OPEN_NEW_POSITION_DISABLED")
    if remaining_total_position_pct <= 0:
        triggered_constraints.append("TOTAL_POSITION_LIMIT_REACHED")
    elif total_limit > 0 and current_total_pct >= total_limit * 0.9:
        triggered_constraints.append("TOTAL_POSITION_NEAR_LIMIT")
    if remaining_single_stock_pct <= 0:
        triggered_constraints.append("SINGLE_STOCK_LIMIT_REACHED")
    elif single_limit > 0 and current_stock_position_pct >= single_limit * 0.8:
        triggered_constraints.append("SINGLE_STOCK_POSITION_HIGH")
    if available_cash <= 0:
        triggered_constraints.append("INSUFFICIENT_CASH")
    if max_additional_amount <= 0:
        triggered_constraints.append("NO_ADDITIONAL_BUYING_POWER")
    if not industry_concentration_ok:
        triggered_constraints.append("INDUSTRY_CONCENTRATION_EXCEEDED")

    return ConstraintResult(
        already_holding=already_holding,
        allow_open_new_position=allow_open_new_position,
        allow_add_position=allow_add_position,
        is_blacklisted=is_blacklisted,
        is_whitelisted=is_whitelisted,
        current_stock_position_pct=current_stock_position_pct,
        remaining_single_stock_pct=remaining_single_stock_pct,
        remaining_total_position_pct=remaining_total_position_pct,
        max_additional_position_pct=max_additional_position_pct,
        max_additional_amount=max_additional_amount,
        industry_concentration_ok=industry_concentration_ok,
        triggered_constraints=triggered_constraints,
    )



def apply_constraints_to_advice(
    raw_advice: StructuredAnalysisResult,
    constraint_result: ConstraintResult,
    user_context: UserInvestmentContext,
) -> StructuredAnalysisResult:
    final = raw_advice.model_copy(deep=True)
    adjustments: List[str] = []

    aggressive_actions = {"买入", "加仓", "重仓买入", "建仓"}
    risk_profile = (user_context.profile.risk_profile or "").strip()

    # Rule 1: blacklisted stock cannot be buy/add.
    if constraint_result.is_blacklisted:
        if final.action in aggressive_actions:
            final.action = "持有" if constraint_result.already_holding else "观察"
        final.suitability = "暂不参与"
        adjustments.append("命中黑名单，禁止买入/加仓")

    # Rule 2: if opening new position is not allowed, position suggestion must be zero.
    if not constraint_result.allow_open_new_position:
        final.suggested_position_pct = 0.0
        final.suggested_amount = 0.0
        if not constraint_result.already_holding:
            final.action = "观察"
            final.suitability = "继续观察"
        adjustments.append("不允许开新仓，建议仓位归零")

    # Rule 3: cap by remaining single/total limits.
    hard_cap_pct = constraint_result.max_additional_position_pct
    if constraint_result.already_holding:
        hard_cap_pct = min(hard_cap_pct, constraint_result.remaining_single_stock_pct)

    if final.suggested_position_pct > hard_cap_pct:
        final.suggested_position_pct = hard_cap_pct
        adjustments.append(f"建议仓位受限于剩余仓位空间，已下调到 {hard_cap_pct:.2%}")

    # Rule 4: cash cap.
    total_assets = max(0.0, user_context.snapshot.total_assets)
    available_cash = max(0.0, user_context.snapshot.available_cash)
    amount_cap_from_pct = final.suggested_position_pct * total_assets
    amount_cap = min(constraint_result.max_additional_amount, available_cash, amount_cap_from_pct)

    if final.suggested_amount > amount_cap:
        final.suggested_amount = amount_cap
        adjustments.append("建议金额受可用现金/仓位上限约束，已下调")

    # Normalize zero-amount results.
    if final.suggested_position_pct <= 0 or final.suggested_amount <= 0:
        final.suggested_position_pct = 0.0
        final.suggested_amount = 0.0
        if final.action in aggressive_actions:
            final.action = "持有" if constraint_result.already_holding else "观察"
        if final.suitability in {"重点关注", "小仓位试探"}:
            final.suitability = "继续观察"

    # Rule 5: industry concentration overflow -> downgrade suitability/action.
    if not constraint_result.industry_concentration_ok:
        if final.action in aggressive_actions:
            final.action = "持有" if constraint_result.already_holding else "观察"
        final.suitability = "继续观察"
        adjustments.append("行业集中度超限，降级为观察/持有")

    # Rule 6: near total position limit -> no aggressive build-up.
    near_total_limit = "TOTAL_POSITION_NEAR_LIMIT" in constraint_result.triggered_constraints
    if near_total_limit and final.action in aggressive_actions:
        if constraint_result.already_holding:
            final.action = "小幅加仓" if final.suggested_position_pct > 0 else "持有"
            final.suitability = "小仓位试探" if final.suggested_position_pct > 0 else "继续观察"
        else:
            final.action = "观察"
            final.suitability = "继续观察"
        adjustments.append("总仓位逼近上限，禁止激进建仓")

    if constraint_result.already_holding and final.action == "买入":
        final.action = "小幅加仓" if final.suggested_position_pct > 0 else "持有"
        if final.suitability == "重点关注":
            final.suitability = "小仓位试探"
        adjustments.append("已持仓标的不建议重复给出“买入”，改为小幅加仓/持有")

    if "SINGLE_STOCK_POSITION_HIGH" in constraint_result.triggered_constraints and final.action in aggressive_actions:
        final.action = "小幅加仓" if final.suggested_position_pct > 0 else "持有"
        final.suitability = "小仓位试探" if final.suggested_position_pct > 0 else "继续观察"
        adjustments.append("单票仓位已高，建议降级为小幅加仓或持有")

    if risk_profile == "平衡" and final.suggested_position_pct > 0.03:
        final.suggested_position_pct = 0.03
        final.suggested_amount = min(final.suggested_amount, final.suggested_position_pct * total_assets, available_cash)
        if final.action == "买入":
            final.action = "小幅加仓" if constraint_result.already_holding else "小仓位建仓"
        final.suitability = "小仓位试探"
        adjustments.append("平衡型风险偏好，仓位上限收敛到 3%")

    if adjustments:
        final.core_reasons = (final.core_reasons[:2] + [f"风控修正: {'；'.join(adjustments)}"])[:3]

    cr = constraint_result
    lines = []
    lines.append("### 风控约束后处理摘要")
    lines.append("")
    lines.append("| 检查项 | 结果 |")
    lines.append("|--------|------|")
    lines.append(f"| 已持仓 | {'是' if cr.already_holding else '否'} |")
    lines.append(f"| 允许开新仓 | {'是' if cr.allow_open_new_position else '否'} |")
    lines.append(f"| 允许加仓 | {'是' if cr.allow_add_position else '否'} |")
    lines.append(f"| 黑名单 | {'是' if cr.is_blacklisted else '否'} |")
    lines.append(f"| 白名单通过 | {'是' if cr.is_whitelisted else '否'} |")
    lines.append(f"| 当前持仓占比 | {cr.current_stock_position_pct:.2%} |")
    lines.append(f"| 剩余单票仓位空间 | {cr.remaining_single_stock_pct:.2%} |")
    lines.append(f"| 剩余总仓位空间 | {cr.remaining_total_position_pct:.2%} |")
    lines.append(f"| 最大可加仓比例 | {cr.max_additional_position_pct:.2%} |")
    lines.append(f"| 最大可加仓金额 | {cr.max_additional_amount:,.2f} |")
    lines.append(f"| 行业集中度OK | {'是' if cr.industry_concentration_ok else '否'} |")
    if cr.triggered_constraints:
        triggered = ', '.join(cr.triggered_constraints)
        lines.append(f"| 触发约束 | {triggered} |")
    if adjustments:
        lines.append("")
        lines.append("**风控调整项**:")
        for adj in adjustments:
            lines.append(f"- {adj}")
    final.full_report = f"{final.full_report}\n\n---\n" + "\n".join(lines)

    return final


# backward-compatible alias
PortfolioConstraintResult = ConstraintResult
evaluate_constraints = evaluate_portfolio_constraints
