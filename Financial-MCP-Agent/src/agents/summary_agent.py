"""Summary agent that consolidates analyst outputs into the final report."""

from __future__ import annotations

import os
import re
import time
from typing import Any, Dict

import torch
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from transformers import AutoModelForCausalLM, AutoTokenizer

from src.utils.execution_logger import get_execution_logger
from src.utils.logging_config import ERROR_ICON, SUCCESS_ICON, WAIT_ICON, setup_logger
from src.utils.state_definition import AgentState
from src.utils.structured_analysis import build_conflict_coordination, to_json_block

load_dotenv(override=True)
logger = setup_logger(__name__)


def truncate_report_at_baseline_time(report_content: str, current_time_info: str) -> str:
    """Optionally trim tail content after the report baseline timestamp line."""
    if not report_content or not current_time_info:
        return report_content
    lines = report_content.splitlines()
    idx = -1
    for i, line in enumerate(lines):
        if current_time_info in line:
            idx = i
    if idx == -1:
        return report_content
    candidate = "\n".join(lines[: idx + 1]).strip()
    if len(candidate) < 1200 or len(report_content) - len(candidate) < 300:
        return report_content
    return candidate


def load_finr1_model(model_path: str = "/root/code/Finance/FinR1"):
    """Load local FinR1 model for report generation."""
    logger.info(f"{WAIT_ICON} Loading FinR1 model from {model_path}...")
    tokenizer = AutoTokenizer.from_pretrained(model_path)
    model = AutoModelForCausalLM.from_pretrained(
        model_path,
        torch_dtype=torch.float16,
        device_map="auto",
        trust_remote_code=True,
    )
    model.eval()
    logger.info(f"{SUCCESS_ICON} FinR1 model loaded successfully")
    return model, tokenizer


def generate_report_with_finr1(model, tokenizer, prompt: str, max_new_tokens: int = 5000) -> str:
    """Generate final report with local FinR1 model."""
    inputs = tokenizer(prompt, return_tensors="pt", truncation=True, max_length=4096)
    inputs = {k: v.to(model.device) for k, v in inputs.items()}
    with torch.no_grad():
        outputs = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            do_sample=True,
            temperature=0.5,
            pad_token_id=tokenizer.eos_token_id,
            eos_token_id=tokenizer.eos_token_id,
        )

    generated_text = tokenizer.decode(outputs[0], skip_special_tokens=True)
    if prompt in generated_text:
        return generated_text[len(prompt) :].strip()

    input_length = len(tokenizer.encode(prompt, return_tensors="pt")[0])
    output_length = len(outputs[0])
    if output_length > input_length:
        new_tokens = outputs[0][input_length:]
        return tokenizer.decode(new_tokens, skip_special_tokens=True).strip()
    return generated_text.strip()


def get_model_choice() -> str:
    """Select report-generation backend."""
    return os.getenv("USE_LOCAL_MODEL", "api").lower()


def _build_system_prompt(current_time_info: str, current_date: str) -> str:
    return f"""
You are a senior buy-side equity research writer.

Current baseline time: {current_time_info}
Current baseline date: {current_date}

Write a complete stock analysis report in Chinese with clean Markdown.
Requirements:
1. Use only information available in the provided analyst sections.
2. Keep all time references consistent with the baseline date/time.
3. If some sections are weak or fallback-based, state uncertainty explicitly.
4. Include a dedicated conflict-coordination section (if conflicts exist).
5. Must include a "??????" with raw_count/valid_count/high_credibility_ratio/stale_filtered_count and a short top-events table.
6. End with a clear recommendation and key risk points.
7. MUST include a section titled "????????????".
8. In that section, explicitly use concrete user numbers when provided:
   - current holding pct, current total position pct, available cash,
   - single-stock/total-position limits, and constraint flags.
9. The final recommendation must be executable and constraint-aware:
   action + suggested_position_pct + suggested_amount + clear conditions.

Output format:
- Title
- Executive Summary
- Fundamental Analysis
- Technical Analysis
- Valuation Analysis
- News & Event Analysis
- Conflict Coordination
- News Quality Panel
- Risks and Unknowns
- ????????????
- Recommendation (Bull/Base/Bear + rationale)

Do not include code fences.
""".strip()


def _extract_price_anchor_from_technical(technical_analysis: str) -> float | None:
    if not technical_analysis:
        return None
    patterns = [
        r"收盘\s*([0-9][0-9,]*\.?[0-9]*)\s*元",
        r"当前价格[:：]?\s*([0-9][0-9,]*\.?[0-9]*)\s*元",
    ]
    for p in patterns:
        m = re.search(p, technical_analysis)
        if m:
            try:
                return float(m.group(1).replace(",", ""))
            except ValueError:
                continue
    return None


def _extract_value_price(value_analysis: str) -> float | None:
    if not value_analysis:
        return None
    patterns = [
        r"最新收盘价[:：]?\s*约?\s*([0-9][0-9,]*\.?[0-9]*)\s*元",
        r"股价[:：]?\s*约?\s*([0-9][0-9,]*\.?[0-9]*)\s*元",
        r"市盈率[（\(]?PE[）\)]?[:：].*?股价\s*([0-9][0-9,]*\.?[0-9]*)\s*元",
    ]
    for p in patterns:
        m = re.search(p, value_analysis, flags=re.IGNORECASE | re.DOTALL)
        if m:
            try:
                return float(m.group(1).replace(",", ""))
            except ValueError:
                continue
    return None


def _format_price_anchor_instruction(technical_analysis: str, value_analysis: str) -> str:
    tech_price = _extract_price_anchor_from_technical(technical_analysis)
    value_price = _extract_value_price(value_analysis)
    if not tech_price:
        return ""
    if value_price and tech_price > 0:
        gap = abs(value_price - tech_price) / tech_price
        if gap >= 0.01:
            return (
                f"Price Consistency Rule: use {tech_price:.2f} CNY as the single current-price anchor "
                "across all sections. If previous sections contain a different spot price, explicitly "
                "correct and align them."
            )
    return f"Price Consistency Rule: use {tech_price:.2f} CNY as the single current-price anchor across all sections."


def _enforce_single_price_anchor(report_text: str, price_anchor: float | None) -> str:
    """Normalize current-price mentions to one anchor after LLM generation."""
    if not report_text or not price_anchor or price_anchor <= 0:
        return report_text

    anchor_text = f"{price_anchor:.2f}"

    patterns = [
        re.compile(r"(当前价格\s*[:：]\s*)([0-9][0-9,]*\.?[0-9]*)(\s*元)?"),
        re.compile(r"(现价\s*[:：]\s*)([0-9][0-9,]*\.?[0-9]*)(\s*元)?"),
        re.compile(r"(current\s*price\s*[:：]\s*)([0-9][0-9,]*\.?[0-9]*)(\s*(?:CNY|RMB|yuan))?", re.IGNORECASE),
    ]

    normalized = report_text
    for pattern in patterns:
        normalized = pattern.sub(lambda m: f"{m.group(1)}{anchor_text}{m.group(3) or ''}", normalized)
    return normalized


def _build_user_prompt(
    user_query: str,
    company_name: str,
    stock_code: str,
    fundamental_analysis: str,
    technical_analysis: str,
    value_analysis: str,
    news_analysis: str,
    errors: list[str],
    structured_json: str,
    conflict_json: str,
    news_quality_panel: str,
    news_reliability_instruction: str = "",
    price_consistency_instruction: str = "",
    user_context_text: str = "",
) -> str:
    return f"""
Please create a comprehensive analysis report for {company_name} ({stock_code}) based on the following analyses.

Original user query: {user_query}

{price_consistency_instruction}
{news_reliability_instruction}

FUNDAMENTAL ANALYSIS:
{fundamental_analysis}

TECHNICAL ANALYSIS:
{technical_analysis}

VALUE ANALYSIS:
{value_analysis}

NEWS ANALYSIS:
{news_analysis}

STRUCTURED INTERMEDIATE ANALYSIS (JSON):
{structured_json}

CONFLICT COORDINATION (JSON):
{conflict_json}

NEWS QUALITY PANEL (must be shown in final report):
{news_quality_panel}

USER INVESTMENT CONTEXT (must be respected in recommendation):
{user_context_text}

{"ANALYSIS ISSUES:" if errors else ""}
{". ".join(errors) if errors else ""}
""".strip()


def _format_user_context_text(user_context: dict | None, portfolio_constraints: dict | None) -> str:
    if not isinstance(user_context, dict) and not isinstance(portfolio_constraints, dict):
        return "No user context provided. Give generic recommendation and mark it as non-personalized."

    lines = [
        "用户投资画像与持仓约束信息:",
        "请在最终建议中严格遵守以下约束条件:",
    ]
    if isinstance(user_context, dict):
        lines.extend(
            [
                f"- risk_profile: {user_context.get('risk_profile', '')}",
                f"- investment_horizon: {user_context.get('investment_horizon', '')}",
                f"- max_drawdown_pct: {user_context.get('max_drawdown_pct', '')}",
                f"- single_stock_position_limit_pct: {user_context.get('single_stock_position_limit_pct', '')}",
                f"- total_position_limit_pct: {user_context.get('total_position_limit_pct', '')}",
                f"- current_total_position_pct: {user_context.get('current_total_position_pct', '')}",
                f"- available_cash: {user_context.get('available_cash', '')}",
                f"- already_holding_target: {user_context.get('already_holding_target', '')}",
                f"- target_holding_position_pct: {user_context.get('target_holding_position_pct', '')}",
                f"- allow_chasing: {user_context.get('allow_chasing', '')}",
                f"- allow_bottom_fishing: {user_context.get('allow_bottom_fishing', '')}",
                f"- allow_high_volatility: {user_context.get('allow_high_volatility', '')}",
                f"- blacklist_stocks: {user_context.get('blacklist_stocks', [])}",
                f"- whitelist_stocks: {user_context.get('whitelist_stocks', [])}",
            ]
        )
    if isinstance(portfolio_constraints, dict):
        lines.append(f"- portfolio_constraints: {portfolio_constraints}")
    lines.extend(
        [
            "最终推荐必须包含明确的 action / suggested_position_pct / suggested_amount 三个字段。",
            "所有建议必须基于用户风险偏好 + 持仓约束条件生成。",
            "若为买入/加仓建议，需说明具体理由和止损/止盈触发条件。若为卖出/减仓，需说明风险来源。",
            "明确标注本次分析的整体置信度水平（高/中/低）。",
        ]
    )
    return "\n".join(lines)


def _extract_valid_news_count(news_quality_panel: str) -> int:
    m = re.search(r"valid_count=(\d+)", news_quality_panel or "")
    if not m:
        return 0
    try:
        return int(m.group(1))
    except Exception:
        return 0


def _extract_news_quality_panel(news_analysis: str) -> str:
    if not news_analysis:
        return (
            "raw_count=0\nvalid_count=0\nhigh_credibility_ratio=0.00\n"
            "stale_filtered_count=0\ntop_events=unavailable"
        )

    raw_count = 0
    valid_count = 0
    high_ratio = 0.0
    stale = 0
    top_events: list[str] = []
    sentiment_scores: list[int] = []
    risk_scores: list[int] = []

    m = re.search(
        r"Stats:\s*raw=(\d+),\s*valid=(\d+),\s*high_credibility_ratio=([0-9.]+),\s*stale_filtered=(\d+)",
        news_analysis,
        flags=re.IGNORECASE,
    )

    panel_text = news_analysis
    panel_anchor = "### News Top Items"
    panel_idx = news_analysis.find(panel_anchor)
    if panel_idx >= 0:
        panel_text = news_analysis[panel_idx:]

    if m:
        raw_count = int(m.group(1))
        valid_count = int(m.group(2))
        high_ratio = float(m.group(3))
        stale = int(m.group(4))
    else:
        numbered = re.findall(r"^\s*\d+\.\s+", panel_text, flags=re.MULTILINE)
        raw_count = len(numbered)
        valid_count = raw_count

    for line in panel_text.splitlines():
        line = line.strip()
        if re.match(r"^\d+\.\s+", line):
            top_events.append(line)
        score_match = re.search(r"ModelScore:\s*sentiment=([^,]+),\s*risk=([^\s]+)", line, flags=re.IGNORECASE)
        if score_match:
            try:
                s = int(score_match.group(1))
                if 1 <= s <= 5:
                    sentiment_scores.append(s)
            except Exception:
                pass
            try:
                r = int(score_match.group(2))
                if 1 <= r <= 5:
                    risk_scores.append(r)
            except Exception:
                pass
        if len(top_events) >= 5:
            break

    event_rows = "\n".join(top_events) if top_events else "top_events=unavailable"
    sentiment_mean = f"{(sum(sentiment_scores) / len(sentiment_scores)):.2f}" if sentiment_scores else "NA"
    risk_mean = f"{(sum(risk_scores) / len(risk_scores)):.2f}" if risk_scores else "NA"
    return (
        f"raw_count={raw_count}\n"
        f"valid_count={valid_count}\n"
        f"high_credibility_ratio={high_ratio:.2f}\n"
        f"stale_filtered_count={stale}\n"
        f"avg_sentiment_score={sentiment_mean}\n"
        f"avg_risk_score={risk_mean}\n"
        f"top_events:\n{event_rows}"
    )


def _safe_file_token(text: str, fallback: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", text or "").strip("_")
    return cleaned or fallback


async def summary_agent(state: AgentState) -> Dict[str, Any]:
    """Merge per-agent analyses and generate the final markdown report."""
    logger.info(f"{WAIT_ICON} SummaryAgent: Starting to consolidate analyses.")
    execution_logger = get_execution_logger()
    agent_name = "summary_agent"

    current_data = state.get("data", {})
    messages = state.get("messages", [])
    user_query = current_data.get("query", "")

    execution_logger.log_agent_start(
        agent_name,
        {
            "user_query": user_query,
            "available_analyses": {
                "fundamental": "fundamental_analysis" in current_data,
                "technical": "technical_analysis" in current_data,
                "value": "value_analysis" in current_data,
                "news": "news_analysis" in current_data,
            },
            "input_data_keys": list(current_data.keys()),
        },
    )

    agent_start_time = time.time()
    fundamental_analysis = current_data.get("fundamental_analysis", "Not available")
    technical_analysis = current_data.get("technical_analysis", "Not available")
    value_analysis = current_data.get("value_analysis", "Not available")
    news_analysis = current_data.get("news_analysis", "Not available")
    stock_code = current_data.get("stock_code", "Unknown Stock")
    company_name = current_data.get("company_name", "Unknown Company")
    structured_analysis = current_data.get("structured_analysis", {})
    conflict_coordination = build_conflict_coordination(structured_analysis)
    news_quality_panel = _extract_news_quality_panel(news_analysis)
    user_context_text = _format_user_context_text(
        current_data.get("user_context"),
        current_data.get("portfolio_constraints"),
    )
    valid_news_count = _extract_valid_news_count(news_quality_panel)
    low_confidence_news = valid_news_count < 3

    errors: list[str] = []
    if "fundamental_analysis_error" in current_data:
        errors.append(f"Fundamental Analysis Error: {current_data['fundamental_analysis_error']}")
    if "technical_analysis_error" in current_data:
        errors.append(f"Technical Analysis Error: {current_data['technical_analysis_error']}")
    if "value_analysis_error" in current_data:
        errors.append(f"Value Analysis Error: {current_data['value_analysis_error']}")
    if "news_analysis_error" in current_data:
        errors.append(f"News Analysis Error: {current_data['news_analysis_error']}")
    if low_confidence_news:
        errors.append(
            f"News reliability warning: valid_count={valid_news_count} (<3). "
            "Do not output a strong direction based on news; present it as low-confidence."
        )

    try:
        model_choice = get_model_choice()
        logger.info(f"{WAIT_ICON} SummaryAgent: Using model choice: {model_choice}")

        current_time_info = current_data.get("current_time_info", "Unknown time")
        current_date = current_data.get("current_date", "Unknown date")

        system_prompt = _build_system_prompt(current_time_info, current_date)
        user_prompt = _build_user_prompt(
            user_query=user_query,
            company_name=company_name,
            stock_code=stock_code,
            fundamental_analysis=fundamental_analysis,
            technical_analysis=technical_analysis,
            value_analysis=value_analysis,
            news_analysis=news_analysis,
            errors=errors,
            structured_json=to_json_block(structured_analysis if isinstance(structured_analysis, dict) else {}),
            conflict_json=to_json_block(conflict_coordination),
            news_quality_panel=news_quality_panel,
            news_reliability_instruction=(
                "News Reliability Rule: if valid_count < 3, treat news as low-confidence signal only, "
                "and avoid strong directional conclusions from news."
                if low_confidence_news
                else ""
            ),
            price_consistency_instruction=_format_price_anchor_instruction(technical_analysis, value_analysis),
            user_context_text=user_context_text,
        )

        if model_choice == "local":
            logger.info(f"{WAIT_ICON} SummaryAgent: Using local FinR1 model...")
            model_config = {"model": "FinR1", "temperature": 0.5, "max_tokens": 5000, "model_path": "/root/code/Finance/FinR1"}
            model, tokenizer = load_finr1_model()
            full_prompt = f"{system_prompt}\n\n{user_prompt}"
            llm_start_time = time.time()
            final_report = generate_report_with_finr1(model, tokenizer, full_prompt)
            llm_execution_time = time.time() - llm_start_time
        else:
            logger.info(f"{WAIT_ICON} SummaryAgent: Using OpenAI API...")
            api_key = os.getenv("OPENAI_COMPATIBLE_API_KEY")
            base_url = os.getenv("OPENAI_COMPATIBLE_BASE_URL")
            model_name = os.getenv("OPENAI_COMPATIBLE_MODEL")
            if not all([api_key, base_url, model_name]):
                err = "Missing OpenAI environment variables."
                current_data["summary_error"] = err
                execution_logger.log_agent_complete(agent_name, current_data, time.time() - agent_start_time, False, err)
                return {"data": current_data, "messages": messages}

            model_config = {"model": model_name, "temperature": 0.5, "max_tokens": 5000, "api_base": base_url}
            prompt_messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]
            logger.info(f"{WAIT_ICON} SummaryAgent: Creating ChatOpenAI with model {model_name}")
            llm = ChatOpenAI(
                model=model_name,
                api_key=api_key,
                base_url=base_url,
                temperature=0.5,
                max_tokens=5000,
            )
            llm_start_time = time.time()
            llm_message = await llm.ainvoke(prompt_messages)
            final_report = llm_message.content
            llm_execution_time = time.time() - llm_start_time

        execution_logger.log_llm_interaction(
            agent_name=agent_name,
            interaction_type="summary_generation",
            input_messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            output_content=final_report,
            model_config=model_config,
            execution_time=llm_execution_time,
        )

        final_report = final_report.replace("```markdown", "").replace("```", "").strip()
        if os.getenv("SUMMARY_ENABLE_TRUNCATION", "false").lower() in {"1", "true", "yes"}:
            final_report = truncate_report_at_baseline_time(final_report, current_time_info)
        final_report = _enforce_single_price_anchor(
            final_report,
            _extract_price_anchor_from_technical(technical_analysis),
        )
        if "新闻质量面板" not in final_report and "News Quality Panel" not in final_report:
            final_report += "\n\n## 新闻质量面板\n" + news_quality_panel + "\n"

        timestamp = time.strftime("%Y%m%d_%H%M%S")
        clean_stock_code = stock_code.replace("sh.", "").replace("sz.", "")
        safe_company_name = _safe_file_token(company_name, "company")
        if stock_code in {"Unknown Stock", "Extracted from analysis"}:
            prefix = _safe_file_token(user_query.replace("分析", ""), "financial_analysis")
            report_filename = f"report_{prefix}_{timestamp}.md"
        else:
            report_filename = f"report_{safe_company_name}_{clean_stock_code}_{timestamp}.md"

        reports_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "reports",
        )
        os.makedirs(reports_dir, exist_ok=True)
        report_path = os.path.join(reports_dir, report_filename)
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(final_report)

        logger.info(f"{SUCCESS_ICON} SummaryAgent: Final report generated for {company_name} ({stock_code}).")
        logger.info(f"{SUCCESS_ICON} SummaryAgent: Report saved to {report_path}")

        current_data["final_report"] = final_report
        current_data["report_path"] = report_path
        current_data["conflict_coordination"] = conflict_coordination

        total_execution_time = time.time() - agent_start_time
        execution_logger.log_agent_complete(
            agent_name,
            {
                "final_report_length": len(final_report),
                "report_path": report_path,
                "report_preview": final_report,
                "llm_execution_time": llm_execution_time,
                "total_execution_time": total_execution_time,
            },
            total_execution_time,
            True,
        )
        return {"data": current_data, "messages": messages}
    except Exception as e:  # noqa: BLE001
        logger.error(f"{ERROR_ICON} SummaryAgent: Error generating final report: {e}", exc_info=True)
        current_data["summary_error"] = f"Error generating final report: {e}"
        error_report = f"""# Analysis Report for {company_name} ({stock_code})

**Error encountered during report generation**: {e}

## Available Analysis Fragments
- Fundamental Analysis: {"Available" if fundamental_analysis != "Not available" else "Not available"}
- Technical Analysis: {"Available" if technical_analysis != "Not available" else "Not available"}
- Value Analysis: {"Available" if value_analysis != "Not available" else "Not available"}
- News Analysis: {"Available" if news_analysis != "Not available" else "Not available"}
"""
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        reports_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "reports",
        )
        os.makedirs(reports_dir, exist_ok=True)
        report_path = os.path.join(reports_dir, f"error_report_{timestamp}.md")
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(error_report)
        current_data["final_report"] = error_report
        current_data["report_path"] = report_path
        execution_logger.log_agent_complete(agent_name, current_data, time.time() - agent_start_time, False, str(e))
        return {"data": current_data, "messages": messages}
