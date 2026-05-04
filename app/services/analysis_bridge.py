from __future__ import annotations

import importlib
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

from app.config import settings
from app.schemas.task_models import StructuredAnalysisResult
from app.schemas.user_context import UserInvestmentContext
from app.services.portfolio_constraints import ConstraintResult, apply_constraints_to_advice


class AnalysisBridgeError(RuntimeError):
    pass


def _ensure_financial_agent_importable() -> None:
    agent_root = Path(settings.financial_agent_root).resolve()
    if not agent_root.exists():
        raise AnalysisBridgeError(f"Financial-MCP-Agent root not found: {agent_root}")
    path_text = str(agent_root)
    if path_text not in sys.path:
        sys.path.insert(0, path_text)


def _extract_first_section(text: str, max_len: int = 220) -> str:
    if not text:
        return ""
    stripped = re.sub(r"\s+", " ", text).strip()
    return stripped[:max_len]


def _infer_market_bias(report: str) -> str:
    lower = (report or "").lower()
    bullish_words = ["买入", "增持", "看多", "bull", "积极"]
    bearish_words = ["卖出", "减持", "看空", "bear", "谨慎", "回避"]
    bull_score = sum(1 for word in bullish_words if word in lower)
    bear_score = sum(1 for word in bearish_words if word in lower)
    if bull_score > bear_score:
        return "bullish"
    if bear_score > bull_score:
        return "bearish"
    return "neutral"


def _extract_lines_by_markers(report: str, markers: List[str], limit: int) -> List[str]:
    lines = []
    for raw in (report or "").splitlines():
        line = raw.strip().lstrip("-•0123456789. ").strip()
        if len(line) < 8:
            continue
        lower = line.lower()
        if any(marker.lower() in lower for marker in markers):
            lines.append(line)
        if len(lines) >= limit:
            break
    return lines


def _estimate_expected_return_pct(
    *,
    action: str,
    market_bias: str,
    confidence_level: str,
    risk_profile: str,
    triggered_constraints: List[str],
) -> float:
    if action not in {"买入", "加仓", "小幅加仓", "小仓位建仓"}:
        return 0.0

    base = 0.08 if market_bias == "bullish" else (0.03 if market_bias == "neutral" else -0.02)
    risk_multiplier = {"保守": 0.8, "平衡": 1.0, "激进": 1.2}.get(risk_profile, 1.0)
    confidence_multiplier = {"中高": 1.1, "中": 1.0, "中低": 0.8, "高": 1.15, "低": 0.7}.get(confidence_level, 1.0)

    constrained_multiplier = 1.0
    if "TOTAL_POSITION_NEAR_LIMIT" in triggered_constraints:
        constrained_multiplier *= 0.9
    if "SINGLE_STOCK_POSITION_HIGH" in triggered_constraints:
        constrained_multiplier *= 0.9
    if "INDUSTRY_CONCENTRATION_EXCEEDED" in triggered_constraints:
        constrained_multiplier *= 0.85

    estimated = base * risk_multiplier * confidence_multiplier * constrained_multiplier
    if estimated <= 0:
        return 0.0
    return min(max(estimated, 0.01), 0.18)


def _decide_action(
    intent_type: str,
    market_bias: str,
) -> tuple[str, str, str]:
    if market_bias == "bearish":
        return "减仓", "继续观察", "反弹分批减仓"

    if intent_type == "减仓":
        return "减仓", "继续观察", "分批执行"
    if intent_type == "加仓":
        return "加仓", "小仓位试探", "分批低吸"
    if intent_type == "买入":
        return "买入", "小仓位试探", "分批建仓"

    if market_bias == "bullish":
        return "买入", "重点关注", "分批执行"
    return "观察", "继续观察", "等待确认"


def _build_user_context_payload(context: UserInvestmentContext, constraints: ConstraintResult) -> Dict[str, Any]:
    return {
        "risk_profile": context.profile.risk_profile,
        "investment_horizon": context.profile.investment_horizon,
        "max_drawdown_pct": context.profile.max_drawdown_pct,
        "single_stock_position_limit_pct": context.profile.single_stock_position_limit_pct,
        "total_position_limit_pct": context.profile.total_position_limit_pct,
        "industry_concentration_limit_pct": context.profile.industry_concentration_limit_pct,
        "allow_chasing": context.profile.allow_chasing,
        "allow_bottom_fishing": context.profile.allow_bottom_fishing,
        "allow_high_volatility": context.profile.allow_high_volatility,
        "blacklist_stocks": context.profile.blacklist_stocks,
        "whitelist_stocks": context.profile.whitelist_stocks,
        "current_total_position_pct": context.snapshot.total_position_pct,
        "available_cash": context.snapshot.available_cash,
        "total_assets": context.snapshot.total_assets,
        "already_holding_target": context.already_holding_target,
        "target_holding_position_pct": context.target_holding_position_pct,
        "industry_exposure_pct": context.industry_exposure_pct,
        "constraints": constraints.model_dump(),
    }


class AnalysisBridge:
    async def analyze(
        self,
        *,
        stock_code: str,
        stock_name: str,
        user_query: str,
        intent_type: str,
        user_context: UserInvestmentContext,
        constraint_result: ConstraintResult,
        analysis_mode: str,
    ) -> StructuredAnalysisResult:
        _ensure_financial_agent_importable()

        original_mode = os.getenv("AGENT_EXECUTION_MODE")
        os.environ["AGENT_EXECUTION_MODE"] = analysis_mode or settings.default_analysis_mode

        try:
            financial_main = importlib.import_module("src.main")
            if not hasattr(financial_main, "run_analysis_workflow"):
                raise AnalysisBridgeError("run_analysis_workflow() not found in Financial-MCP-Agent/src/main.py")

            initial_data = {
                "company_name": stock_name,
                "stock_code": stock_code,
                "user_context": _build_user_context_payload(user_context, constraint_result),
                "portfolio_constraints": constraint_result.model_dump(),
            }
            final_state = await financial_main.run_analysis_workflow(user_query=user_query, initial_data=initial_data)
        finally:
            if original_mode is None:
                os.environ.pop("AGENT_EXECUTION_MODE", None)
            else:
                os.environ["AGENT_EXECUTION_MODE"] = original_mode

        data = (final_state or {}).get("data", {}) if isinstance(final_state, dict) else {}
        report = str(data.get("final_report", "")).strip()
        report_path = data.get("report_path")

        if not report:
            raise AnalysisBridgeError("analysis engine returned empty report")

        market_bias = _infer_market_bias(report)
        action, suitability, execution_style = _decide_action(intent_type, market_bias)

        core_reasons = _extract_lines_by_markers(report, ["增长", "估值", "趋势", "业绩", "逻辑", "支撑", "修复"], 3)
        if not core_reasons:
            core_reasons = [
                "多维分析结论与用户风险偏好基本匹配",
                "当前仓位与现金水平允许在控制风险前提下执行",
                "建议遵循分批和条件触发机制降低择时风险",
            ]

        key_risks = constraint_result.triggered_constraints[:2]
        if len(key_risks) < 2:
            extracted_risks = _extract_lines_by_markers(report, ["风险", "回撤", "波动", "不确定"], 3)
            for item in extracted_risks:
                if item not in key_risks:
                    key_risks.append(item)
                if len(key_risks) >= 2:
                    break
        if not key_risks:
            key_risks = ["市场波动可能放大短期回撤", "需持续跟踪行业与公司事件变化"]

        summary = _extract_first_section(report)

        confidence_level = "中"
        if market_bias == "bullish":
            confidence_level = "中高"
        if market_bias == "bearish":
            confidence_level = "中低"

        raw_advice = StructuredAnalysisResult(
            summary=summary,
            action=action,
            suitability=suitability,
            suggested_position_pct=0.12 if market_bias == "bullish" else (0.04 if market_bias == "neutral" else 0.0),
            suggested_amount=max(0.0, user_context.snapshot.total_assets * (0.12 if market_bias == "bullish" else 0.04)),
            execution_style=execution_style,
            core_reasons=core_reasons[:3],
            key_risks=key_risks[:2],
            add_position_condition="放量突破关键阻力且总仓位未超限时再执行",
            reduce_position_condition="跌破风控位或行业景气度持续下修时减仓",
            full_report=report,
            confidence_level=confidence_level,
            stock_code=stock_code,
            stock_name=stock_name,
            raw_report_path=str(report_path) if report_path else None,
            raw_action=action,
            raw_suitability=suitability,
            raw_suggested_position_pct=0.12 if market_bias == "bullish" else (0.04 if market_bias == "neutral" else 0.0),
            raw_suggested_amount=max(0.0, user_context.snapshot.total_assets * (0.12 if market_bias == "bullish" else 0.04)),
        )
        final_advice = apply_constraints_to_advice(raw_advice, constraint_result, user_context)
        final_advice.expected_return_pct = _estimate_expected_return_pct(
            action=final_advice.action,
            market_bias=market_bias,
            confidence_level=final_advice.confidence_level,
            risk_profile=user_context.profile.risk_profile,
            triggered_constraints=constraint_result.triggered_constraints,
        )
        final_advice.expected_profit_amount = round(
            max(0.0, final_advice.suggested_amount * final_advice.expected_return_pct),
            2,
        )
        if final_advice.expected_profit_amount > 0:
            final_advice.core_reasons = (
                final_advice.core_reasons[:2]
                + [f"按当前建议金额测算，预期收益约 {final_advice.expected_profit_amount:,.2f} 元"]
            )[:3]
        return final_advice


analysis_bridge = AnalysisBridge()
