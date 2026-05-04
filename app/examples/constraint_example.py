from __future__ import annotations

from app.schemas.task_models import StructuredAnalysisResult
from app.schemas.user_context import AccountSnapshot, Holding, UserProfile, build_user_investment_context
from app.services.portfolio_constraints import apply_constraints_to_advice, evaluate_portfolio_constraints


def run_example() -> None:
    profile = UserProfile(
        user_id="u001",
        feishu_open_id="ou_xxx",
        risk_profile="平衡",
        investment_horizon="中线",
        single_stock_position_limit_pct=0.15,
        total_position_limit_pct=0.70,
        industry_concentration_limit_pct=0.35,
        max_single_trade_amount=200000,
    )
    snapshot = AccountSnapshot(
        snapshot_id="s001",
        user_id="u001",
        total_assets=1_000_000,
        available_cash=80_000,
        total_position_pct=0.62,
        can_open_new_position=True,
    )
    holdings = [
        Holding(
            holding_id="h001",
            user_id="u001",
            snapshot_id="s001",
            stock_code="600519",
            stock_name="贵州茅台",
            market_value=120_000,
            asset_position_pct=0.12,
            industry="白酒",
        )
    ]

    user_context = build_user_investment_context(
        profile=profile,
        snapshot=snapshot,
        holdings=holdings,
        target_stock_code="600519",
        target_stock_name="贵州茅台",
    )

    constraint_result = evaluate_portfolio_constraints(user_context, "600519")

    raw_advice = StructuredAnalysisResult(
        summary="原始建议偏乐观",
        action="买入",
        suitability="重点关注",
        suggested_position_pct=0.12,
        suggested_amount=120_000,
        execution_style="一次性",
        core_reasons=["趋势向上", "估值合理", "基本面稳定"],
        key_risks=["波动", "回撤"],
        add_position_condition="突破即加",
        reduce_position_condition="跌破止损位",
        full_report="raw report",
        confidence_level="中高",
        stock_code="600519",
        stock_name="贵州茅台",
    )

    final_advice = apply_constraints_to_advice(raw_advice, constraint_result, user_context)

    print("ConstraintResult:")
    print(constraint_result.model_dump())
    print("\nFinalAdvice:")
    print(final_advice.model_dump())


if __name__ == "__main__":
    run_example()
