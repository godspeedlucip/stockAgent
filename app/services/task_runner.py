from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime
from typing import Dict, List

from app.config import settings
from app.integrations.feishu_bitable import FeishuAPIError, FeishuBitableClient
from app.integrations.feishu_messenger import FeishuMessenger
from app.schemas.task_models import AnalysisTask, StrategyAdvice
from app.schemas.user_context import Holding, build_user_investment_context
from app.services.analysis_bridge import analysis_bridge
from app.services.portfolio_constraints import evaluate_portfolio_constraints
from app.strategy.market_data_provider import create_market_data_provider, normalize_a_share_code
from app.strategy.models import EngineAdviceResult
from app.strategy.strategy_engine import generate_personalized_advice
from app.utils.parser import parse_command

logger = logging.getLogger(__name__)


class TaskRunner:
    def __init__(self) -> None:
        self.bitable = FeishuBitableClient()
        self.messenger = FeishuMessenger()

    @staticmethod
    def _build_stock_name_map(holdings: List[Holding]) -> Dict[str, str]:
        return {holding.stock_name: holding.stock_code for holding in holdings if holding.stock_name and holding.stock_code}

    @staticmethod
    def _find_stock_name_by_code(holdings: List[Holding], stock_code: str) -> str:
        normalized = stock_code.replace("sh.", "").replace("sz.", "")
        for holding in holdings:
            code = holding.stock_code.replace("sh.", "").replace("sz.", "")
            if code == normalized and holding.stock_name:
                return holding.stock_name
        return ""

    @staticmethod
    def _new_task_id() -> str:
        return f"task_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}"

    @staticmethod
    def _new_advice_id() -> str:
        return f"adv_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}"

    @staticmethod
    def _render_result_message(result) -> str:
        reasons = "\n".join([f"- {item}" for item in result.core_reasons[:3]])
        risks = "\n".join([f"- {item}" for item in result.key_risks[:2]])
        expected_return_pct = getattr(result, "expected_return_pct", 0.0)
        expected_profit_amount = getattr(result, "expected_profit_amount", 0.0)
        msg = (
            f"【{result.stock_name or '-'} {result.stock_code}】\n"
            f"结论：{result.suitability} / {result.action}\n"
            f"建议仓位：{result.suggested_position_pct:.2%}\n"
            f"建议金额：{result.suggested_amount:,.2f}\n"
            f"预计收益率：{expected_return_pct:.2%}\n"
            f"预计可赚金额：{expected_profit_amount:,.2f}\n"
            f"执行方式：{result.execution_style}\n"
            f"核心理由：\n{reasons}\n"
            f"主要风险：\n{risks}\n"
            f"执行建议：{result.add_position_condition}\n"
            f"风险提示：{result.reduce_position_condition}"
        )
        swap_suggestions = getattr(result, "swap_suggestions", None)
        swap_freed_cash = getattr(result, "swap_freed_cash", 0.0)
        if swap_suggestions and isinstance(swap_suggestions, list) and len(swap_suggestions) > 0:
            swap_lines = "\n".join([
                f"- 建议减仓 {s.stock_name}({s.stock_code}) {s.suggested_reduce_amount:,.2f}元"
                f"（评分{s.score:.2f}，{s.reason}）"
                for s in swap_suggestions
            ])
            msg += (
                f"\n\n⚠️ 调仓建议：\n{swap_lines}\n"
                f"腾出资金合计：{swap_freed_cash:,.2f} 元，可用于加仓目标股票。"
            )
        return msg

    @staticmethod
    def _build_rule_engine_summary(rule_advice: EngineAdviceResult) -> str:
        def _safe(detail: dict | None, key: str, default: str = "-") -> str:
            if not isinstance(detail, dict):
                return default
            value = detail.get(key, default)
            if value is None or value == "":
                return default
            return str(value)

        def _safe_float(detail: dict | None, key: str, digits: int = 4, with_unit: bool = False) -> str:
            if not isinstance(detail, dict):
                return "-"
            value = detail.get(key)
            try:
                number = float(value)
            except (TypeError, ValueError):
                return "-"
            if with_unit:
                return f"{number:.{digits}f} 元"
            return f"{number:.{digits}f}"

        core_reason_1 = rule_advice.core_reasons[0] if len(rule_advice.core_reasons) > 0 else "-"
        core_reason_2 = rule_advice.core_reasons[1] if len(rule_advice.core_reasons) > 1 else "-"
        core_reason_3 = rule_advice.core_reasons[2] if len(rule_advice.core_reasons) > 2 else "-"
        key_risk_1 = rule_advice.key_risks[0] if len(rule_advice.key_risks) > 0 else "-"
        key_risk_2 = rule_advice.key_risks[1] if len(rule_advice.key_risks) > 1 else "-"

        capacity_detail = rule_advice.capacity_detail if isinstance(rule_advice.capacity_detail, dict) else {}
        signal_detail = rule_advice.signal_detail if isinstance(rule_advice.signal_detail, dict) else {}

        swap_section = ""
        swap_list = getattr(rule_advice, "swap_suggestions", None)
        swap_cash = getattr(rule_advice, "swap_freed_cash", 0.0)
        if swap_list and isinstance(swap_list, list) and len(swap_list) > 0:
            swap_lines = "\n".join([
                f"  - {s.stock_name}({s.stock_code}) 评分={s.score:.2f} 仓位={s.current_position_pct:.2%} "
                f"→ 建议减仓 {s.suggested_reduce_amount:,.2f}元（{s.reason}）"
                for s in swap_list
            ])
            swap_section = (
                "\n### 调仓建议 (Swap Chain)\n"
                f"持仓评分排名（由低到高），评分 < {0.20} 标记为卖出候选：\n"
                f"{swap_lines}\n"
                f"- 腾出资金合计：{swap_cash:,.2f} 元\n\n"
            )

        return (
            "\n\n---\n\n"
            "## 规则引擎摘要\n\n"
            "### 最终建议\n"
            f"- 最终动作：{rule_advice.action}\n"
            f"- 适配性：{rule_advice.suitability}\n"
            f"- 建议金额：{rule_advice.suggested_amount:.2f} 元\n"
            f"- 建议仓位：{rule_advice.suggested_position_pct:.4f}\n"
            f"- 执行方式：{rule_advice.execution_style}\n"
            f"- 置信等级：{rule_advice.confidence_level}\n\n"
            "### 仓位容量\n"
            f"- 最大允许金额：{_safe_float(capacity_detail, 'max_allowed_amount', 2, True)}\n"
            f"- 最大允许仓位：{_safe_float(capacity_detail, 'max_allowed_position_pct', 4)}\n"
            f"- 总仓位剩余额度：{_safe_float(capacity_detail, 'total_position_room', 4)}\n"
            f"- 单股仓位剩余额度：{_safe_float(capacity_detail, 'single_stock_room', 4)}\n"
            f"- 行业仓位剩余额度：{_safe_float(capacity_detail, 'industry_room', 4)}\n"
            f"- 现金仓位额度：{_safe_float(capacity_detail, 'cash_room', 4)}\n"
            f"- 风险偏好仓位：{_safe_float(capacity_detail, 'risk_based_position_pct', 4)}\n"
            f"- 限制因子：{_safe(capacity_detail, 'limiting_factor')}\n\n"
            "### 行情与信号\n"
            f"- 行情状态：{rule_advice.market_data_status or 'unknown'}\n"
            f"- 信号动作：{_safe(signal_detail, 'timing_signal')}\n"
            f"- 信号乘数：{_safe_float(signal_detail, 'multiplier', 4)}\n"
            f"- 信号置信度：{_safe(signal_detail, 'signal_confidence')}\n"
            f"- 数据完整：{_safe(signal_detail, 'data_complete')}\n"
            f"- 当前价格：{_safe(signal_detail, 'current_price')}\n"
            f"- 5日涨跌幅：{_safe(signal_detail, 'price_change_pct_5d')}\n"
            f"- 20日涨跌幅：{_safe(signal_detail, 'price_change_pct_20d')}\n"
            f"- 20日波动率：{_safe(signal_detail, 'volatility_20d')}\n"
            f"- 60日回撤：{_safe(signal_detail, 'drawdown_60d_pct')}\n\n"
            "### 风控与理由\n"
            "- 核心理由：\n"
            f"  1. {core_reason_1}\n"
            f"  2. {core_reason_2}\n"
            f"  3. {core_reason_3}\n"
            "- 主要风险：\n"
            f"  1. {key_risk_1}\n"
            f"  2. {key_risk_2}\n"
            f"- 加仓条件：{rule_advice.add_position_condition}\n"
            f"- 减仓条件：{rule_advice.reduce_position_condition}\n"
            f"- 命中规则：{', '.join(rule_advice.reason_codes) if rule_advice.reason_codes else '-'}\n"
            f"- 风险标签：{', '.join(rule_advice.risk_codes) if rule_advice.risk_codes else '-'}\n"
            f"- 规则版本：{rule_advice.rule_engine_version}"
        ) + swap_section

    async def process_analysis_task(
        self,
        *,
        feishu_open_id: str,
        chat_id: str,
        message_id: str,
        user_query: str,
    ) -> None:
        start = time.time()
        task_id = self._new_task_id()

        try:
            user_profile = self.bitable.get_user_profile_by_open_id(feishu_open_id)
            if not user_profile:
                self.messenger.send_text("未在用户画像表中找到你的账号，请先完成绑定。", chat_id=chat_id, open_id=feishu_open_id)
                return

            snapshot = self.bitable.get_latest_account_snapshot(user_profile.user_id)
            if not snapshot:
                self.messenger.send_text("未找到最新账户快照，暂时无法给出个性化建议。", chat_id=chat_id, open_id=feishu_open_id)
                return

            holdings = self.bitable.get_holdings_by_snapshot(snapshot.snapshot_id)
            stock_name_map = self._build_stock_name_map(holdings)
            parsed = parse_command(user_query, stock_name_map=stock_name_map)

            if not parsed.stock_code:
                self.messenger.send_text("暂时无法识别股票代码，请直接输入6位代码，例如：分析 600519", chat_id=chat_id, open_id=feishu_open_id)
                return
            stock_name = parsed.stock_name or self._find_stock_name_by_code(holdings, parsed.stock_code)

            task = AnalysisTask(
                task_id=task_id,
                user_id=user_profile.user_id,
                request_time=datetime.utcnow(),
                user_query=user_query,
                status="排队中",
                related_snapshot_id=snapshot.snapshot_id,
                stock_code=parsed.stock_code,
                stock_name=stock_name,
                intent_type=parsed.intent_type,
                feishu_chat_id=chat_id,
                feishu_message_id=message_id,
                analysis_mode=settings.default_analysis_mode,
            )
            self.bitable.create_analysis_task(task)
            self.bitable.update_analysis_task_status(task_id, status="执行中")

            user_context = build_user_investment_context(
                profile=user_profile,
                snapshot=snapshot,
                holdings=holdings,
                target_stock_code=parsed.stock_code,
                target_stock_name=stock_name,
            )
            constraint_result = evaluate_portfolio_constraints(user_context, parsed.stock_code)

            enable_rule_engine = bool(settings.enable_rule_engine)
            enable_market_signal = bool(settings.enable_market_signal)
            logger.info(
                "rule_engine enabled=%s, market_signal enabled=%s, stock_code=%s, holdings_count=%s",
                enable_rule_engine,
                enable_market_signal,
                parsed.stock_code,
                len(holdings),
            )

            result = await analysis_bridge.analyze(
                stock_code=parsed.stock_code,
                stock_name=stock_name,
                user_query=user_query,
                intent_type=parsed.intent_type,
                user_context=user_context,
                constraint_result=constraint_result,
                analysis_mode=settings.default_analysis_mode,
            )

            target_signal = None
            market_provider_called = False
            market_data_status = "unknown"
            if enable_rule_engine and not enable_market_signal:
                market_data_status = "disabled"

            if enable_rule_engine and enable_market_signal:
                market_provider_called = True
                try:
                    universe_codes = {
                        normalize_a_share_code(code)
                        for code in ([holding.stock_code for holding in holdings] + [parsed.stock_code])
                        if str(code).strip()
                    }
                    logger.info("market signal provider called=%s, universe_size=%s", market_provider_called, len(universe_codes))
                    provider = create_market_data_provider(settings)
                    signals = provider.fetch_signals(sorted(universe_codes)) if universe_codes else {}
                    raw_target = parsed.stock_code.replace("sh.", "").replace("sz.", "")
                    variants = {
                        parsed.stock_code,
                        normalize_a_share_code(parsed.stock_code),
                        raw_target,
                        f"sh.{raw_target}" if raw_target.startswith(("6", "688")) else "",
                        f"sz.{raw_target}" if raw_target.startswith(("0", "3")) else "",
                    }
                    for key in variants:
                        if key and key in signals:
                            target_signal = signals[key]
                            break
                    if target_signal is None:
                        market_data_status = "empty"
                        logger.warning("target signal missing for stock_code=%s, fallback to None", parsed.stock_code)
                    else:
                        market_data_status = "ok" if bool(getattr(target_signal, "data_complete", False)) else "incomplete"
                except Exception as exc:  # noqa: BLE001
                    market_data_status = "failed"
                    logger.warning("market signal provider failed, fallback to None: %s", exc)
                    target_signal = None
            else:
                logger.info("market signal provider called=%s", market_provider_called)

            rule_advice: EngineAdviceResult | None = None
            rule_engine_failed = False
            if enable_rule_engine:
                try:
                    rule_advice = generate_personalized_advice(
                        profile=user_profile,
                        snapshot=snapshot,
                        holdings=holdings,
                        task=task,
                        target_signal=target_signal,
                        analysis_summary=None,
                        market_data_status=market_data_status,
                        holdings_signals=signals,
                    )
                    if getattr(rule_advice, "market_data_status", "unknown") == "unknown":
                        rule_advice.market_data_status = market_data_status
                    logger.info(
                        "rule engine success=%s action=%s suggested_amount=%.2f",
                        True,
                        rule_advice.action,
                        rule_advice.suggested_amount,
                    )
                except Exception as exc:  # noqa: BLE001
                    rule_engine_failed = True
                    rule_advice = None
                    logger.exception("rule engine failed, fallback to legacy: %s", exc)
                    logger.info("rule engine fallback=%s", True)
            else:
                logger.info("rule engine fallback=%s", False)

            final_suitability = result.suitability
            final_action = result.action
            final_suggested_position_pct = result.suggested_position_pct
            final_suggested_amount = result.suggested_amount
            final_execution_style = result.execution_style
            final_core_reasons = result.core_reasons
            final_key_risks = result.key_risks
            final_add_position_condition = result.add_position_condition
            final_reduce_position_condition = result.reduce_position_condition
            final_confidence_level = result.confidence_level
            if rule_advice is not None:
                final_suitability = rule_advice.suitability
                final_action = rule_advice.action
                final_suggested_position_pct = rule_advice.suggested_position_pct
                final_suggested_amount = rule_advice.suggested_amount
                final_execution_style = rule_advice.execution_style
                final_core_reasons = rule_advice.core_reasons
                final_key_risks = rule_advice.key_risks
                final_add_position_condition = rule_advice.add_position_condition
                final_reduce_position_condition = rule_advice.reduce_position_condition
                final_confidence_level = rule_advice.confidence_level

            merged_report = (
                f"{result.full_report}\n\n"
                f"预期收益测算: return_pct={result.expected_return_pct:.4f}, "
                f"profit_amount={result.expected_profit_amount:.2f}"
            )
            if rule_advice is not None:
                merged_report += self._build_rule_engine_summary(rule_advice)
            elif rule_engine_failed:
                merged_report += "\n\n> 注：规则引擎生成失败，已回退旧逻辑。"

            if rule_advice is not None:
                limiting_factor = "-"
                if isinstance(rule_advice.capacity_detail, dict):
                    limiting_factor = str(rule_advice.capacity_detail.get("limiting_factor") or "-")
                result_summary = (
                    f"{rule_advice.suitability}：{rule_advice.action}，"
                    f"建议金额 {rule_advice.suggested_amount:.2f} 元，"
                    f"建议仓位 {rule_advice.suggested_position_pct:.4f}，"
                    f"限制因子：{limiting_factor}，"
                    f"行情状态：{rule_advice.market_data_status}"
                )
            else:
                result_summary = result.summary

            advice = StrategyAdvice(
                advice_id=self._new_advice_id(),
                task_id=task_id,
                user_id=user_profile.user_id,
                stock_code=result.stock_code,
                stock_name=result.stock_name,
                advice_time=datetime.utcnow(),
                suitability=final_suitability,
                action=final_action,
                suggested_position_pct=final_suggested_position_pct,
                suggested_amount=final_suggested_amount,
                execution_style=final_execution_style,
                core_reasons=final_core_reasons,
                key_risks=final_key_risks,
                add_position_condition=final_add_position_condition,
                reduce_position_condition=final_reduce_position_condition,
                full_report=merged_report,
                confidence_level=final_confidence_level,
                advice_status="已发送",
                expected_return_pct=result.expected_return_pct,
                expected_profit_amount=result.expected_profit_amount,
            )
            self.bitable.save_strategy_advice(advice)

            elapsed = round(time.time() - start, 2)
            self.bitable.update_analysis_task_status(
                task_id,
                status="已完成",
                result_summary=result_summary,
                execution_time_sec=elapsed,
            )

            self.messenger.send_text(self._render_result_message(advice), chat_id=chat_id, open_id=feishu_open_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("task processing failed: %s", exc)
            elapsed = round(time.time() - start, 2)
            try:
                self.bitable.update_analysis_task_status(
                    task_id,
                    status="失败",
                    error_message=str(exc),
                    execution_time_sec=elapsed,
                )
            except FeishuAPIError:
                logger.exception("failed to update analysis task status for task_id=%s", task_id)
            try:
                self.messenger.send_text(f"分析任务执行失败：{exc}", chat_id=chat_id, open_id=feishu_open_id)
            except FeishuAPIError:
                logger.exception("failed to send fail message to feishu")


_task_runner: TaskRunner | None = None


def get_task_runner() -> TaskRunner:
    global _task_runner
    if _task_runner is None:
        _task_runner = TaskRunner()
    return _task_runner
