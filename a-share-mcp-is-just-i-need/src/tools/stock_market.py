"""Stock market tools."""

from __future__ import annotations

import logging
import os
from typing import Callable, List, Optional

from mcp.server.fastmcp import FastMCP

from src.data_source_interface import DataSourceError, FinancialDataSource, LoginError, NoDataFoundError
from src.formatting.markdown_formatter import format_df_to_markdown
from src.tools.reliability import execute_with_reliability

logger = logging.getLogger(__name__)
_BAOSTOCK_MAX_KLINE_DATE = os.getenv("BAOSTOCK_MAX_KLINE_DATE", "2025-12-31")
ALLOWED_K_FIELDS = {
    "date", "code", "open", "high", "low", "close", "volume", "amount",
    "adjustflag", "turn", "tradestatus", "pctChg", "peTTM", "pbMRQ",
    "psTTM", "pcfNcfTTM", "isST"
}


def safe_data_fetch(func_name: str, data_source_func: Callable, *args, **kwargs) -> str:
    try:
        df = execute_with_reliability(
            func_name,
            data_source_func,
            *args,
            cache_ttl_seconds=30,
            max_calls=30,
            per_seconds=10,
            retries=2,
            failure_threshold=3,
            recovery_seconds=20,
            **kwargs,
        )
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


def register_stock_market_tools(app: FastMCP, active_data_source: FinancialDataSource):
    @app.tool()
    def get_historical_k_data(
        code: str,
        start_date: str,
        end_date: str,
        frequency: str = "d",
        adjust_flag: str = "3",
        fields: Optional[List[str]] = None,
    ) -> str:
        valid_freqs = ["d", "w", "m", "5", "15", "30", "60"]
        valid_adjusts = ["1", "2", "3"]
        if frequency not in valid_freqs:
            return f"Error: Invalid frequency '{frequency}'. Valid options are: {valid_freqs}"
        if adjust_flag not in valid_adjusts:
            return f"Error: Invalid adjust_flag '{adjust_flag}'. Valid options are: {valid_adjusts}"
        if fields:
            cleaned_fields = [f for f in fields if f in ALLOWED_K_FIELDS]
            if not cleaned_fields:
                cleaned_fields = None
            fields = cleaned_fields

        result = safe_data_fetch(
            "get_historical_k_data",
            active_data_source.get_historical_k_data,
            code=code,
            start_date=start_date,
            end_date=end_date,
            frequency=frequency,
            adjust_flag=adjust_flag,
            fields=fields,
        )

        # If no data in requested range, retry with a wider historical window
        if result.startswith("Error: No historical data found"):
            try:
                from datetime import datetime, timedelta
                orig_start = datetime.strptime(start_date, "%Y-%m-%d")
                orig_end = datetime.strptime(end_date, "%Y-%m-%d")
                max_date = datetime.strptime(_BAOSTOCK_MAX_KLINE_DATE, "%Y-%m-%d")
                effective_end = min(orig_end, max_date).strftime("%Y-%m-%d")
                fallback_start = (orig_start - timedelta(days=180)).strftime("%Y-%m-%d")
                logger.warning(
                    "No data for %s in %s~%s, retrying with wider range %s~%s (end capped to %s)",
                    code, start_date, end_date, fallback_start, effective_end, _BAOSTOCK_MAX_KLINE_DATE)
                result = safe_data_fetch(
                    "get_historical_k_data(fallback180d)",
                    active_data_source.get_historical_k_data,
                    code=code,
                    start_date=fallback_start,
                    end_date=effective_end,
                    frequency=frequency,
                    adjust_flag=adjust_flag,
                    fields=fields,
                )
                if result.startswith("Error: No historical data found"):
                    fallback_start = (orig_start - timedelta(days=365)).strftime("%Y-%m-%d")
                    logger.warning(
                        "Still no data for %s, retrying with 1-year range %s~%s",
                        code, fallback_start, effective_end)
                    result = safe_data_fetch(
                        "get_historical_k_data(fallback365d)",
                        active_data_source.get_historical_k_data,
                        code=code,
                        start_date=fallback_start,
                        end_date=effective_end,
                        frequency=frequency,
                        adjust_flag=adjust_flag,
                        fields=fields,
                    )
            except ValueError:
                pass

            if result.startswith("Error: No historical data found"):
                result = (
                    f"{result} 数据源可能未覆盖该时间段（当前仅支持{_BAOSTOCK_MAX_KLINE_DATE}及之前的数据）。"
                    f"建议：1) 使用更早的日期范围重试 2) 通过行情软件自行补充最新技术面数据。"
                )

        return result

    @app.tool()
    def get_stock_basic_info(code: str, fields: Optional[List[str]] = None) -> str:
        return safe_data_fetch(
            "get_stock_basic_info",
            active_data_source.get_stock_basic_info,
            code=code,
            fields=fields,
        )

    @app.tool()
    def get_dividend_data(code: str, year: str, year_type: str = "report") -> str:
        if year_type not in ["report", "operate"]:
            return f"Error: Invalid year_type '{year_type}'. Valid options are: 'report', 'operate'"
        if not year.isdigit() or len(year) != 4:
            return f"Error: Invalid year '{year}'. Please provide a 4-digit year."

        return safe_data_fetch(
            "get_dividend_data",
            active_data_source.get_dividend_data,
            code=code,
            year=year,
            year_type=year_type,
        )

    @app.tool()
    def get_adjust_factor_data(code: str, start_date: str, end_date: str) -> str:
        return safe_data_fetch(
            "get_adjust_factor_data",
            active_data_source.get_adjust_factor_data,
            code=code,
            start_date=start_date,
            end_date=end_date,
        )
