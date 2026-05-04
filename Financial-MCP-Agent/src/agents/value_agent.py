"""Valuation analysis agent."""

import os
import time
from typing import Any, Dict
from datetime import datetime

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent

from src.tools.mcp_client import get_mcp_tools
from src.utils.execution_logger import get_execution_logger
from src.utils.logging_config import ERROR_ICON, SUCCESS_ICON, WAIT_ICON, setup_logger
from src.utils.prompt_loader import load_agent_prompt
from src.utils.state_definition import AgentState
from src.utils.structured_analysis import upsert_structured_analysis

load_dotenv(override=True)
logger = setup_logger(__name__)


def _latest_published_quarter(now: datetime) -> tuple[str, int]:
    year = now.year
    month = now.month
    if month <= 4:
        return str(year - 1), 3
    if month <= 7:
        return str(year), 1
    if month <= 10:
        return str(year), 2
    return str(year), 3


async def _invoke_tool_by_name(tools, name: str, params: dict[str, Any]) -> str:
    for t in tools:
        if getattr(t, "name", None) == name:
            try:
                result = await t.ainvoke(params)
                return str(result)
            except Exception as e:  # noqa: BLE001
                return f"Error calling {name}: {e}"
    return f"Tool not found: {name}"


async def _build_value_fallback(tools, stock_code: str, shared_context: dict | None = None) -> str:
    if shared_context and isinstance(shared_context, dict):
        year_quarter = shared_context.get("quarter", "unknown")
        basic = shared_context.get("stock_basic_info", "Not available")
        profit = shared_context.get("profit_data", "Not available")
        balance = shared_context.get("balance_data", "Not available")
        growth = shared_context.get("growth_data", "Not available")
    else:
        year, quarter = _latest_published_quarter(datetime.now())
        year_quarter = f"{year}Q{quarter}"
        basic = await _invoke_tool_by_name(tools, "get_stock_basic_info", {"code": stock_code})
        profit = await _invoke_tool_by_name(
            tools, "get_profit_data", {"code": stock_code, "year": year, "quarter": quarter}
        )
        balance = await _invoke_tool_by_name(
            tools, "get_balance_data", {"code": stock_code, "year": year, "quarter": quarter}
        )
        growth = await _invoke_tool_by_name(
            tools, "get_growth_data", {"code": stock_code, "year": year, "quarter": quarter}
        )

    return (
        f"## Valuation Fallback Snapshot ({stock_code})\n\n"
        f"- Latest reported quarter used: {year_quarter}\n"
        f"- Note: ReAct step budget was insufficient; this fallback uses direct tool pulls.\n\n"
        f"### Basic Info\n{basic}\n\n"
        f"### Profitability\n{profit}\n\n"
        f"### Balance Sheet\n{balance}\n\n"
        f"### Growth\n{growth}\n"
    )


def _extract_final_output(result: Any) -> str:
    messages = result.get("messages", []) if isinstance(result, dict) else []
    ai_messages = [m for m in messages if isinstance(m, AIMessage)]
    return ai_messages[-1].content if ai_messages else "No analysis generated."


def _looks_incomplete(output: Any) -> bool:
    if not isinstance(output, str):
        return True
    lowered = output.lower().strip()
    if not lowered:
        return True
    markers = (
        "need more steps",
        "no analysis generated",
        "out_of_steps",
        "insufficient react steps",
    )
    if any(marker in lowered for marker in markers):
        return True
    if len(lowered) < 80 and "sorry" in lowered:
        return True
    return False


async def value_agent(state: AgentState) -> AgentState:
    logger.info(f"{WAIT_ICON} ValueAgent: Starting valuation analysis using ReAct framework.")
    execution_logger = get_execution_logger()
    agent_name = "value_agent"

    current_data: Dict[str, Any] = state.get("data", {})
    current_messages = state.get("messages", [])
    current_metadata = state.get("metadata", {})
    user_query = current_data.get("query")

    execution_logger.log_agent_start(agent_name, {"user_query": user_query, "stock_code": current_data.get("stock_code")})
    if not user_query:
        err = "User query is missing."
        current_data["value_analysis_error"] = err
        execution_logger.log_agent_complete(agent_name, current_data, 0, False, err)
        return {"data": current_data, "messages": current_messages, "metadata": current_metadata}

    start = time.time()
    try:
        api_key = os.getenv("OPENAI_COMPATIBLE_API_KEY")
        base_url = os.getenv("OPENAI_COMPATIBLE_BASE_URL")
        model_name = os.getenv("OPENAI_COMPATIBLE_MODEL")
        recursion_limit = int(
            os.getenv("VALUE_REACT_RECURSION_LIMIT", os.getenv("REACT_RECURSION_LIMIT", "12"))
        )
        retry_increment = int(os.getenv("VALUE_REACT_RETRY_INCREMENT", "4"))

        if not all([api_key, base_url, model_name]):
            err = "Missing OpenAI environment variables."
            current_data["value_analysis_error"] = err
            execution_logger.log_agent_complete(agent_name, current_data, time.time() - start, False, err)
            return {"data": current_data, "messages": current_messages, "metadata": current_metadata}

        llm = ChatOpenAI(model=model_name, api_key=api_key, base_url=base_url, temperature=0.3, max_tokens=6000)
        mcp_tools = await get_mcp_tools([
            "get_historical_k_data",
            "get_stock_industry",
            "get_hs300_stocks",
            "get_latest_trading_date",
            "get_market_analysis_timeframe",
            "get_profit_data",
            "get_growth_data",
            "get_balance_data",
            "get_cash_flow_data",
            "get_dupont_data",
        ])
        if not mcp_tools:
            err = "No MCP tools available."
            current_data["value_analysis_error"] = err
            execution_logger.log_agent_complete(agent_name, current_data, time.time() - start, False, err)
            return {"data": current_data, "messages": current_messages, "metadata": current_metadata}

        agent = create_react_agent(llm, mcp_tools)
        stock_code = current_data.get("stock_code", "Unknown")
        company_name = current_data.get("company_name", "Unknown")
        current_time_info = current_data.get("current_time_info", "Unknown")
        shared_context_text = current_data.get("shared_financial_context_text", "No shared context.")

        prompt = load_agent_prompt(
            "value",
            company_name=company_name,
            stock_code=stock_code,
            current_time_info=current_time_info,
            current_date=current_data.get("current_date", "Unknown"),
            shared_context=shared_context_text,
        )

        used_fallback = False
        result = await agent.ainvoke({"messages": [HumanMessage(content=prompt)]}, config={"recursion_limit": recursion_limit})
        final_output = _extract_final_output(result)

        if _looks_incomplete(final_output):
            retry_limit = recursion_limit + retry_increment
            logger.warning(
                "ValueAgent incomplete output at recursion_limit=%s, retrying once at %s.",
                recursion_limit,
                retry_limit,
            )
            retry_result = await agent.ainvoke(
                {"messages": [HumanMessage(content=prompt)]},
                config={"recursion_limit": retry_limit},
            )
            final_output = _extract_final_output(retry_result)

        if _looks_incomplete(final_output):
            logger.warning("ValueAgent fallback triggered due insufficient ReAct steps.")
            final_output = await _build_value_fallback(
                mcp_tools, stock_code, current_data.get("shared_financial_context")
            )
            used_fallback = True

        elapsed = time.time() - start
        current_data["value_analysis"] = final_output
        upsert_structured_analysis(
            current_data,
            agent_name=agent_name,
            text=final_output,
            confidence="low" if used_fallback else "medium",
            data_gaps=(["ReAct budget insufficient, used fallback snapshot"] if used_fallback else []),
        )
        current_metadata["value_agent_executed"] = True
        current_metadata["value_agent_execution_time"] = f"{elapsed:.2f} seconds"
        updated_messages = current_messages + [{"role": "assistant", "content": "Valuation analysis completed"}]

        execution_logger.log_llm_interaction(
            agent_name=agent_name,
            interaction_type="react_agent",
            input_messages=[{"role": "user", "content": prompt}],
            output_content=final_output,
            model_config={"model": model_name, "temperature": 0.3, "max_tokens": 6000, "api_base": base_url},
            execution_time=elapsed,
        )
        execution_logger.log_agent_complete(agent_name, {"value_analysis_length": len(final_output)}, elapsed, True)
        logger.info(f"{SUCCESS_ICON} ValueAgent: Completed.")
        return {"data": current_data, "messages": updated_messages, "metadata": current_metadata}
    except Exception as e:
        err = f"Error in MCP or agent execution: {e}"
        logger.error(f"{ERROR_ICON} ValueAgent: {err}", exc_info=True)
        current_data["value_analysis_error"] = err
        current_data["value_analysis"] = f"Valuation analysis failed: {e}"
        current_metadata["value_agent_error"] = str(e)
        execution_logger.log_agent_complete(agent_name, current_data, time.time() - start, False, str(e))
        return {"data": current_data, "messages": current_messages, "metadata": current_metadata}
