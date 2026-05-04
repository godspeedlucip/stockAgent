"""Market overview tools."""

from __future__ import annotations

import logging
from typing import Optional

from mcp.server.fastmcp import FastMCP

from src.data_source_interface import DataSourceError, FinancialDataSource, LoginError, NoDataFoundError
from src.formatting.markdown_formatter import format_df_to_markdown
from src.tools.reliability import execute_with_reliability

logger = logging.getLogger(__name__)


def safe_market_data_fetch(func_name: str, data_source_func, data_type: str, **kwargs) -> str:
    try:
        df = execute_with_reliability(
            func_name,
            data_source_func,
            cache_ttl_seconds=30,
            max_calls=30,
            per_seconds=10,
            retries=2,
            failure_threshold=3,
            recovery_seconds=20,
            **kwargs,
        )
        logger.info("Successfully retrieved %s data", data_type)
        return format_df_to_markdown(df)
    except NoDataFoundError as e:
        return f"Error: {e}"
    except LoginError as e:
        return f"Error: Could not connect to data source. {e}"
    except DataSourceError as e:
        return f"Error: An error occurred while fetching data. {e}"
    except ValueError as e:
        return f"Error: Invalid input parameter. {e}"
    except Exception as e:  # noqa: BLE001
        logger.exception("Unexpected Exception processing %s: %s", func_name, e)
        return f"Error: An unexpected error occurred: {e}"


def register_market_overview_tools(app: FastMCP, active_data_source: FinancialDataSource):
    @app.tool()
    def get_trade_dates(start_date: Optional[str] = None, end_date: Optional[str] = None) -> str:
        return safe_market_data_fetch(
            "get_trade_dates",
            active_data_source.get_trade_dates,
            "trade_dates",
            start_date=start_date,
            end_date=end_date,
        )

    @app.tool()
    def get_all_stock(date: Optional[str] = None) -> str:
        return safe_market_data_fetch(
            "get_all_stock",
            active_data_source.get_all_stock,
            "all_stock",
            date=date,
        )
