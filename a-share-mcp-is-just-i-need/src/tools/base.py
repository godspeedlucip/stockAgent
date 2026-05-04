"""Base helpers for MCP tools with reliability middleware."""

from __future__ import annotations

import logging
from typing import Callable, Optional

from src.data_source_interface import DataSourceError, LoginError, NoDataFoundError
from src.formatting.markdown_formatter import format_df_to_markdown
from src.tools.reliability import execute_with_reliability

logger = logging.getLogger(__name__)


def _no_data_response(tool_name: str, data_type_name: str) -> str:
    return f"status=no_data\ntool={tool_name}\ndata_type={data_type_name}\nmessage=No data found for the requested query."


def safe_data_source_call(tool_name: str, data_source_method: Callable, data_type_name: str, **kwargs) -> str:
    try:
        df = execute_with_reliability(
            tool_name,
            data_source_method,
            cache_ttl_seconds=30,
            max_calls=30,
            per_seconds=10,
            retries=2,
            failure_threshold=3,
            recovery_seconds=20,
            **kwargs,
        )
        logger.info("Successfully retrieved %s data", data_type_name)
        return format_df_to_markdown(df)
    except NoDataFoundError as e:
        logger.warning("NoDataFoundError: %s", e)
        return _no_data_response(tool_name, data_type_name)
    except LoginError as e:
        logger.error("LoginError: %s", e)
        return f"Error: Could not connect to data source. {e}"
    except DataSourceError as e:
        logger.error("DataSourceError: %s", e)
        return f"Error: An error occurred while fetching data. {e}"
    except ValueError as e:
        logger.warning("ValueError: %s", e)
        return f"Error: Invalid input parameter. {e}"
    except Exception as e:  # noqa: BLE001
        logger.exception("Unexpected Exception processing %s: %s", tool_name, e)
        return f"Error: An unexpected error occurred: {e}"


def call_financial_data_tool(
    tool_name: str,
    data_source_method: Callable,
    data_type_name: str,
    code: str,
    year: str,
    quarter: int,
) -> str:
    logger.info("Tool '%s' called for %s, %sQ%s", tool_name, code, year, quarter)
    try:
        if not year.isdigit() or len(year) != 4:
            return f"Error: Invalid year '{year}'. Please provide a 4-digit year."
        if not 1 <= quarter <= 4:
            return f"Error: Invalid quarter '{quarter}'. Must be between 1 and 4."

        df = execute_with_reliability(
            tool_name,
            data_source_method,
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
        logger.info("Successfully retrieved %s data for %s, %sQ%s", data_type_name, code, year, quarter)
        return format_df_to_markdown(df)
    except NoDataFoundError as e:
        logger.info("NoDataFoundError: %s", e)
        return _no_data_response(tool_name, data_type_name)
    except LoginError as e:
        return f"Error: Could not connect to data source. {e}"
    except DataSourceError as e:
        return f"Error: An error occurred while fetching data. {e}"
    except ValueError as e:
        return f"Error: Invalid input parameter. {e}"
    except Exception as e:  # noqa: BLE001
        logger.exception("Unexpected Exception processing %s for %s: %s", tool_name, code, e)
        return f"Error: An unexpected error occurred: {e}"


def call_macro_data_tool(
    tool_name: str,
    data_source_method: Callable,
    data_type_name: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    **kwargs,
) -> str:
    return safe_data_source_call(
        tool_name,
        data_source_method,
        data_type_name,
        start_date=start_date,
        end_date=end_date,
        **kwargs,
    )


def call_index_constituent_tool(
    tool_name: str,
    data_source_method: Callable,
    index_name: str,
    date: Optional[str] = None,
) -> str:
    return safe_data_source_call(tool_name, data_source_method, index_name, date=date)
