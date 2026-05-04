"""Financial report tools."""

from __future__ import annotations

import logging

from mcp.server.fastmcp import FastMCP

from src.data_source_interface import FinancialDataSource, NoDataFoundError
from src.formatting.markdown_formatter import format_df_to_markdown
from src.tools.base import call_financial_data_tool
from src.tools.reliability import execute_with_reliability

logger = logging.getLogger(__name__)


def _no_data_response(report_type: str, code: str, start_date: str | None, end_date: str | None) -> str:
    return (
        f"status=no_data\n"
        f"report_type={report_type}\n"
        f"code={code}\n"
        f"date_range={start_date or 'unknown'}~{end_date or 'unknown'}\n"
        "message=No disclosure found in requested period."
    )


def safe_financial_report_fetch(
    func_name: str,
    data_source_func,
    report_type: str,
    code: str,
    start_date: str | None = None,
    end_date: str | None = None,
    year: str | None = None,
    quarter: int | None = None,
) -> str:
    try:
        if year and quarter:
            df = execute_with_reliability(
                func_name,
                data_source_func,
                code=code,
                year=year,
                quarter=quarter,
                cache_ttl_seconds=60,
                max_calls=20,
                per_seconds=10,
                retries=2,
                failure_threshold=3,
                recovery_seconds=20,
            )
        elif start_date and end_date:
            df = execute_with_reliability(
                func_name,
                data_source_func,
                code=code,
                start_date=start_date,
                end_date=end_date,
                cache_ttl_seconds=60,
                max_calls=20,
                per_seconds=10,
                retries=2,
                failure_threshold=3,
                recovery_seconds=20,
            )
        else:
            raise ValueError("Invalid parameters provided")

        logger.info("Successfully retrieved %s for %s", report_type, code)
        return format_df_to_markdown(df)
    except NoDataFoundError as e:
        logger.info("No data for %s %s: %s", report_type, code, e)
        return _no_data_response(report_type, code, start_date, end_date)
    except Exception as e:  # noqa: BLE001
        logger.exception("Exception processing %s for %s: %s", func_name, code, e)
        return f"Error: An unexpected error occurred: {e}"


def register_financial_report_tools(app: FastMCP, active_data_source: FinancialDataSource):
    @app.tool()
    def get_profit_data(code: str, year: str, quarter: int) -> str:
        return call_financial_data_tool("get_profit_data", active_data_source.get_profit_data, "profitability", code, year, quarter)

    @app.tool()
    def get_operation_data(code: str, year: str, quarter: int) -> str:
        return call_financial_data_tool("get_operation_data", active_data_source.get_operation_data, "operation", code, year, quarter)

    @app.tool()
    def get_growth_data(code: str, year: str, quarter: int) -> str:
        return call_financial_data_tool("get_growth_data", active_data_source.get_growth_data, "growth", code, year, quarter)

    @app.tool()
    def get_balance_data(code: str, year: str, quarter: int) -> str:
        return call_financial_data_tool("get_balance_data", active_data_source.get_balance_data, "balance", code, year, quarter)

    @app.tool()
    def get_cash_flow_data(code: str, year: str, quarter: int) -> str:
        return call_financial_data_tool("get_cash_flow_data", active_data_source.get_cash_flow_data, "cash_flow", code, year, quarter)

    @app.tool()
    def get_dupont_data(code: str, year: str, quarter: int) -> str:
        return call_financial_data_tool("get_dupont_data", active_data_source.get_dupont_data, "dupont", code, year, quarter)

    @app.tool()
    def get_performance_express_report(code: str, start_date: str, end_date: str) -> str:
        return safe_financial_report_fetch(
            "get_performance_express_report",
            active_data_source.get_performance_express_report,
            "performance_express",
            code,
            start_date=start_date,
            end_date=end_date,
        )

    @app.tool()
    def get_forecast_report(code: str, start_date: str, end_date: str) -> str:
        return safe_financial_report_fetch(
            "get_forecast_report",
            active_data_source.get_forecast_report,
            "forecast",
            code,
            start_date=start_date,
            end_date=end_date,
        )
