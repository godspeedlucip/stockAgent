"""Financial Analysis AI Agent System Main Program."""

import argparse
import asyncio
import json
import os
import re
import sys
from datetime import datetime

# Ensure `src` package is importable when running `python src/main.py`
PROJECT_ROOT = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Reduce noisy logs from heavy libs
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("CUDA_LAUNCH_BLOCKING", "1")
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "max_split_size_mb:128")

import logging
from dotenv import load_dotenv
from langgraph.graph import END, StateGraph

from src.agents.fundamental_agent import fundamental_agent
from src.agents.news_agent import news_agent
from src.agents.summary_agent import summary_agent
from src.agents.technical_agent import technical_agent
from src.agents.value_agent import value_agent
from src.tools.mcp_client import get_mcp_tools
from src.utils.execution_logger import (
    finalize_execution_logger,
    get_execution_logger,
    initialize_execution_logger,
)
from src.utils.logging_config import ERROR_ICON, SUCCESS_ICON, WAIT_ICON, setup_logger
from src.utils.state_definition import AgentState

logging.getLogger("transformers").setLevel(logging.ERROR)
logging.getLogger("accelerate").setLevel(logging.ERROR)
logging.getLogger("torch").setLevel(logging.ERROR)
logging.getLogger("huggingface_hub").setLevel(logging.ERROR)
logging.getLogger("requests").setLevel(logging.ERROR)
logging.getLogger("urllib3").setLevel(logging.ERROR)

logger = setup_logger(__name__)
ENV_FILE = os.path.join(PROJECT_ROOT, ".env")
load_dotenv(dotenv_path=ENV_FILE, override=True)


def extract_stock_info(query: str) -> tuple[str | None, str | None]:
    """Extract optional company name and 6-digit stock code from query."""
    stock_code = None
    company_name = None

    # Capture 6-digit code anywhere
    m_code = re.search(r"\b(\d{6})\b", query)
    if m_code:
        stock_code = m_code.group(1)

    # Try to capture company name near stock-related words
    patterns = [
        r"分析\s*([^\d\(\)\s]{2,})\s*\(?\d{6}\)?",
        r"([^\d\(\)\s]{2,})\s*\(?\d{6}\)?\s*(?:股票|个股)?",
        r"(?:股票|个股)\s*([^\d\(\)\s]{2,})",
    ]
    for p in patterns:
        m = re.search(p, query)
        if m:
            company_name = m.group(1).strip()
            break

    return company_name, stock_code


def normalize_stock_code(code: str | None) -> str | None:
    if not code:
        return None
    if code.startswith(("sh.", "sz.")):
        return code
    if code.startswith("6"):
        return f"sh.{code}"
    if code.startswith(("0", "3")):
        return f"sz.{code}"
    return code


async def _invoke_tool_by_name(tools, name: str, params: dict[str, str]) -> str:
    for t in tools:
        if getattr(t, "name", None) == name:
            try:
                result = await t.ainvoke(params)
                return str(result)
            except Exception as e:  # noqa: BLE001
                return f"Error: {e}"
    return f"Tool not found: {name}"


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


def _shared_context_to_text(shared: dict) -> str:
    if not shared:
        return "No shared financial context preloaded."
    lines = ["Shared Financial Context (preloaded, use this first):"]
    for k, v in shared.items():
        if k == "quarter":
            continue
        value_text = str(v)
        if value_text.startswith("Error:"):
            short_key = k.replace("_data", "").replace("_", " ")
            value_text = f"[{short_key}暂不可用]"
        lines.append(f"- {k}: {value_text[:800]}")
    return "\n".join(lines)


async def _prefetch_shared_financial_context(initial_data: dict) -> dict:
    if os.getenv("MCP_ENABLE_SHARED_PREFETCH", "true").strip().lower() not in {"1", "true", "yes", "on"}:
        return {}
    stock_code = initial_data.get("stock_code")
    if not stock_code:
        return {}

    now = datetime.now()
    year, quarter = _latest_published_quarter(now)
    tools = await get_mcp_tools(
        [
            "get_stock_basic_info",
            "get_latest_trading_date",
            "get_market_analysis_timeframe",
            "get_profit_data",
            "get_growth_data",
            "get_balance_data",
            "get_cash_flow_data",
            "get_dupont_data",
        ]
    )
    if not tools:
        return {}

    tasks = {
        "stock_basic_info": _invoke_tool_by_name(tools, "get_stock_basic_info", {"code": stock_code}),
        "latest_trading_date": _invoke_tool_by_name(tools, "get_latest_trading_date", {}),
        "market_timeframe": _invoke_tool_by_name(tools, "get_market_analysis_timeframe", {}),
        "profit_data": _invoke_tool_by_name(
            tools, "get_profit_data", {"code": stock_code, "year": year, "quarter": quarter}
        ),
        "growth_data": _invoke_tool_by_name(
            tools, "get_growth_data", {"code": stock_code, "year": year, "quarter": quarter}
        ),
        "balance_data": _invoke_tool_by_name(
            tools, "get_balance_data", {"code": stock_code, "year": year, "quarter": quarter}
        ),
        "cash_flow_data": _invoke_tool_by_name(
            tools, "get_cash_flow_data", {"code": stock_code, "year": year, "quarter": quarter}
        ),
        "dupont_data": _invoke_tool_by_name(
            tools, "get_dupont_data", {"code": stock_code, "year": year, "quarter": quarter}
        ),
    }
    values = await asyncio.gather(*tasks.values())
    shared = dict(zip(tasks.keys(), values))
    shared["quarter"] = f"{year}Q{quarter}"
    initial_data["shared_financial_context"] = shared
    initial_data["shared_financial_context_text"] = _shared_context_to_text(shared)
    return shared


def _build_workflow():
    workflow = StateGraph(AgentState)
    workflow.add_node("start_node", lambda state: state)
    workflow.add_node("fundamental_analyst", fundamental_agent)
    workflow.add_node("technical_analyst", technical_agent)
    workflow.add_node("value_analyst", value_agent)
    workflow.add_node("news_analyst", news_agent)
    workflow.add_node("summarizer", summary_agent)

    workflow.set_entry_point("start_node")
    # Modes:
    # - baostock_parallel3 (default): fundamental/technical/value parallel, news parallel.
    # - hybrid: baostock-heavy agents serial, news agent parallel.
    # - parallel: all analysts parallel.
    # - serial: all analysts serial.
    execution_mode = os.getenv("AGENT_EXECUTION_MODE", "baostock_parallel3").strip().lower()
    logger.info("Agent execution mode: %s", execution_mode)

    if execution_mode == "baostock_parallel3":
        workflow.add_edge("start_node", "fundamental_analyst")
        workflow.add_edge("start_node", "technical_analyst")
        workflow.add_edge("start_node", "value_analyst")
        workflow.add_edge("start_node", "news_analyst")

        workflow.add_edge("fundamental_analyst", "summarizer")
        workflow.add_edge("technical_analyst", "summarizer")
        workflow.add_edge("value_analyst", "summarizer")
        workflow.add_edge("news_analyst", "summarizer")
    elif execution_mode == "parallel":
        workflow.add_edge("start_node", "fundamental_analyst")
        workflow.add_edge("start_node", "technical_analyst")
        workflow.add_edge("start_node", "value_analyst")
        workflow.add_edge("start_node", "news_analyst")

        workflow.add_edge("fundamental_analyst", "summarizer")
        workflow.add_edge("technical_analyst", "summarizer")
        workflow.add_edge("value_analyst", "summarizer")
        workflow.add_edge("news_analyst", "summarizer")
    elif execution_mode == "serial":
        workflow.add_edge("start_node", "fundamental_analyst")
        workflow.add_edge("fundamental_analyst", "technical_analyst")
        workflow.add_edge("technical_analyst", "value_analyst")
        workflow.add_edge("value_analyst", "news_analyst")
        workflow.add_edge("news_analyst", "summarizer")
    else:
        # hybrid: fundamental -> technical -> value serialized, news in parallel.
        workflow.add_edge("start_node", "fundamental_analyst")
        workflow.add_edge("start_node", "news_analyst")
        workflow.add_edge("fundamental_analyst", "technical_analyst")
        workflow.add_edge("technical_analyst", "value_analyst")
        workflow.add_edge("value_analyst", "summarizer")
        workflow.add_edge("news_analyst", "summarizer")
    workflow.add_edge("summarizer", END)
    return workflow.compile()


async def run_analysis_workflow(
    user_query: str,
    initial_data: dict | None = None,
) -> dict:
    now = datetime.now()
    current_date_cn = now.strftime("%Y年%m月%d日")
    current_date_en = now.strftime("%Y-%m-%d")
    current_time = now.strftime("%H:%M:%S")
    weekday_cn = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"][now.weekday()]
    current_time_info = f"{current_date_cn} ({current_date_en}) {weekday_cn} {current_time}"

    company_name, stock_code = extract_stock_info(user_query)
    normalized_code = normalize_stock_code(stock_code)

    data = {
        "query": user_query,
        "current_date": current_date_en,
        "current_date_cn": current_date_cn,
        "current_time": current_time,
        "current_weekday_cn": weekday_cn,
        "current_time_info": current_time_info,
        "analysis_timestamp": now.isoformat(),
    }
    if company_name:
        data["company_name"] = company_name
    if normalized_code:
        data["stock_code"] = normalized_code
    if initial_data:
        for key, value in initial_data.items():
            if value:
                data[key] = value
        if data.get("stock_code"):
            data["stock_code"] = normalize_stock_code(str(data["stock_code"])) or data["stock_code"]

    shared = await _prefetch_shared_financial_context(data)
    if shared:
        logger.info(
            "%s Prefetched shared financial context for %s (%s).",
            SUCCESS_ICON,
            data.get("company_name", "unknown"),
            shared.get("quarter", "unknown"),
        )

    app = _build_workflow()
    final_state = await app.ainvoke(AgentState(messages=[], data=data, metadata={}))
    return final_state


async def main() -> None:
    execution_logger = initialize_execution_logger()
    logger.info("Environment Variables Loaded:")
    logger.info("  ENV_FILE: %s (%s)", ENV_FILE, "exists" if os.path.exists(ENV_FILE) else "missing")
    logger.info("  OPENAI_COMPATIBLE_MODEL: %s", os.getenv("OPENAI_COMPATIBLE_MODEL", "Not Set"))
    logger.info("  OPENAI_COMPATIBLE_BASE_URL: %s", os.getenv("OPENAI_COMPATIBLE_BASE_URL", "Not Set"))
    logger.info("  OPENAI_COMPATIBLE_API_KEY: %s", "*" * 20 if os.getenv("OPENAI_COMPATIBLE_API_KEY") else "Not Set")

    try:

        parser = argparse.ArgumentParser(description="Financial Agent CLI")
        parser.add_argument("--command", type=str, required=False, help="User query")
        args = parser.parse_args()

        if args.command:
            user_query = args.command.strip()
        else:
            user_query = input("请输入分析请求: ").strip()
            while not user_query:
                print(f"{ERROR_ICON} 查询不能为空，请重新输入。")
                user_query = input("请输入分析请求: ").strip()

        company_name, stock_code = extract_stock_info(user_query)
        normalized_code = normalize_stock_code(stock_code)

        execution_logger.log_agent_start("main", {"user_query": user_query, "company_name": company_name, "stock_code": normalized_code})

        print(f"\n{WAIT_ICON} 正在分析: {user_query}")
        if company_name:
            print(f"{WAIT_ICON} 公司: {company_name}")
        if normalized_code:
            print(f"{WAIT_ICON} 代码: {normalized_code}")

        final_state = await run_analysis_workflow(user_query=user_query)

        if final_state and final_state.get("data") and "final_report" in final_state["data"]:
            print(f"\n{SUCCESS_ICON} 分析完成")
            report_path = final_state["data"].get("report_path")
            if report_path:
                print(f"{SUCCESS_ICON} 报告已保存: {report_path}")
                execution_logger.log_final_report(final_state["data"]["final_report"], report_path)
        else:
            print(f"\n{ERROR_ICON} 未获取到最终报告")
            logger.error("Could not retrieve final report from workflow")

        finalize_execution_logger(success=True)
        print(f"{SUCCESS_ICON} 执行日志目录: {execution_logger.execution_dir}")

    except Exception as e:
        print(f"\n{ERROR_ICON} 运行失败: {e}")
        logger.error("Error during workflow execution", exc_info=True)
        finalize_execution_logger(success=False, error=str(e))
        print(f"{ERROR_ICON} 错误日志目录: {get_execution_logger().execution_dir}")


if __name__ == "__main__":
    asyncio.run(main())
