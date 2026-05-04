import logging
import os
import sys
import threading
import time
from contextlib import contextmanager
from typing import Callable, List, Optional

import baostock as bs
import pandas as pd

from .data_source_interface import DataSourceError, LoginError, NoDataFoundError


def setup_logging(level=logging.INFO):
    """Configure basic logging for MCP server."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


logger = logging.getLogger(__name__)


def _get_parallel_limit() -> int:
    # Pool size for concurrent in-flight Baostock requests.
    limit = int(os.getenv("BAOSTOCK_PARALLEL_LIMIT", "3"))
    return max(1, limit)


_BAOSTOCK_SEMAPHORE = threading.BoundedSemaphore(_get_parallel_limit())
_BAOSTOCK_LOGIN_LOCK = threading.Lock()
_BAOSTOCK_ACTIVE_USERS = 0
_BAOSTOCK_IS_LOGGED_IN = False


@contextmanager
def _suppress_baostock_stdout():
    original_stdout_fd = sys.stdout.fileno()
    saved_stdout_fd = os.dup(original_stdout_fd)
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull_fd, original_stdout_fd)
        yield
    finally:
        try:
            os.dup2(saved_stdout_fd, original_stdout_fd)
        finally:
            os.close(devnull_fd)
            os.close(saved_stdout_fd)


def _format_baostock_error(error_code: str, error_msg: str) -> str:
    known = {
        "10001001": "用户未登录（session 已失效或被并发登出）",
        "10004012": "请求字段不合法（字段名不被当前接口支持）",
        "10002": "未查询到记录",
    }
    detail = known.get(str(error_code), error_msg or "Unknown error")
    return f"{detail} (code: {error_code})"


def _is_not_logged_in(error_code: str) -> bool:
    return str(error_code) == "10001001"


def _is_transient_error(error_code: str) -> bool:
    # Network/transport errors that are often recoverable on retry.
    return str(error_code) in {"10002007", "10002004", "10002002"}


def _invalidate_baostock_session():
    global _BAOSTOCK_IS_LOGGED_IN
    with _BAOSTOCK_LOGIN_LOCK:
        _BAOSTOCK_IS_LOGGED_IN = False


def _get_retry_config() -> tuple[int, float]:
    retries = int(os.getenv("BAOSTOCK_MAX_RETRIES", "4"))
    base_wait = float(os.getenv("BAOSTOCK_RETRY_WAIT_SECONDS", "1.2"))
    retries = max(1, retries)
    base_wait = max(0.1, base_wait)
    return retries, base_wait


def _sleep_before_retry(attempt: int, base_wait: float, data_type_name: str):
    # Exponential backoff: base, 2*base, 4*base...
    wait_s = base_wait * (2 ** attempt)
    logger.warning(f"Retrying {data_type_name} after {wait_s:.1f}s wait.")
    time.sleep(wait_s)


@contextmanager
def baostock_login_context():
    """Shared Baostock session with bounded concurrency (pool-like slots)."""
    global _BAOSTOCK_ACTIVE_USERS, _BAOSTOCK_IS_LOGGED_IN

    _BAOSTOCK_SEMAPHORE.acquire()
    try:
        with _BAOSTOCK_LOGIN_LOCK:
            if not _BAOSTOCK_IS_LOGGED_IN:
                logger.debug("Attempting Baostock login...")
                with _suppress_baostock_stdout():
                    lg = bs.login()
                logger.debug(f"Login result: code={lg.error_code}, msg={lg.error_msg}")
                if lg.error_code != "0":
                    logger.error(f"Baostock login failed: {lg.error_msg}")
                    raise LoginError(f"Baostock login failed: {lg.error_msg}")
                _BAOSTOCK_IS_LOGGED_IN = True
                logger.info("Baostock login successful.")
            _BAOSTOCK_ACTIVE_USERS += 1

        try:
            yield
        finally:
            with _BAOSTOCK_LOGIN_LOCK:
                _BAOSTOCK_ACTIVE_USERS = max(0, _BAOSTOCK_ACTIVE_USERS - 1)
                keep_session = os.getenv("BAOSTOCK_KEEP_SESSION", "true").lower() in {"1", "true", "yes"}
                if _BAOSTOCK_ACTIVE_USERS == 0 and _BAOSTOCK_IS_LOGGED_IN and not keep_session:
                    with _suppress_baostock_stdout():
                        logger.debug("Attempting Baostock logout...")
                        bs.logout()
                    _BAOSTOCK_IS_LOGGED_IN = False
                    logger.info("Baostock logout successful.")
    finally:
        _BAOSTOCK_SEMAPHORE.release()


def _collect_rows(rs) -> pd.DataFrame:
    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    if not rows:
        raise NoDataFoundError("No data found (empty result set).")
    return pd.DataFrame(rows, columns=rs.fields)


def fetch_financial_data(
    bs_query_func: Callable,
    data_type_name: str,
    code: str,
    year: str,
    quarter: int,
    **kwargs,
) -> pd.DataFrame:
    logger.info(f"Fetching {data_type_name} data for {code}, year={year}, quarter={quarter}")
    max_retries, base_wait = _get_retry_config()
    try:
        for attempt in range(max_retries):
            with baostock_login_context():
                rs = bs_query_func(code=code, year=year, quarter=quarter, **kwargs)
                if rs.error_code != "0":
                    formatted_error = _format_baostock_error(rs.error_code, rs.error_msg)
                    logger.error(f"Baostock API error ({data_type_name}) for {code}: {formatted_error}")

                    if (_is_not_logged_in(rs.error_code) or _is_transient_error(rs.error_code)) and attempt < max_retries - 1:
                        _invalidate_baostock_session()
                        _sleep_before_retry(attempt, base_wait, data_type_name)
                        continue

                    if "no record found" in (rs.error_msg or "").lower() or rs.error_code == "10002":
                        raise NoDataFoundError(
                            f"No {data_type_name} data found for {code}, {year}Q{quarter}. Baostock msg: {formatted_error}"
                        )
                    raise DataSourceError(f"Baostock API error fetching {data_type_name} data: {formatted_error}")

                df = _collect_rows(rs)
                logger.info(f"Retrieved {len(df)} {data_type_name} records for {code}, {year}Q{quarter}.")
                return df

    except (LoginError, NoDataFoundError, DataSourceError, ValueError):
        raise
    except Exception as e:
        logger.exception(f"Unexpected error fetching {data_type_name} data for {code}: {e}")
        raise DataSourceError(f"Unexpected error fetching {data_type_name} data: {e}")


def fetch_index_constituent_data(
    bs_query_func: Callable,
    index_name: str,
    date: Optional[str] = None,
    **kwargs,
) -> pd.DataFrame:
    logger.info(f"Fetching {index_name} constituents for date={date or 'latest'}")
    max_retries, base_wait = _get_retry_config()
    try:
        for attempt in range(max_retries):
            with baostock_login_context():
                rs = bs_query_func(date=date, **kwargs)
                if rs.error_code != "0":
                    formatted_error = _format_baostock_error(rs.error_code, rs.error_msg)
                    logger.error(f"Baostock API error ({index_name} Constituents) for date {date}: {formatted_error}")

                    if (_is_not_logged_in(rs.error_code) or _is_transient_error(rs.error_code)) and attempt < max_retries - 1:
                        _invalidate_baostock_session()
                        _sleep_before_retry(attempt, base_wait, f"{index_name} constituents")
                        continue

                    if "no record found" in (rs.error_msg or "").lower() or rs.error_code == "10002":
                        raise NoDataFoundError(
                            f"No {index_name} constituent data found for date {date}. Baostock msg: {formatted_error}"
                        )
                    raise DataSourceError(f"Baostock API error fetching {index_name} constituents: {formatted_error}")

                df = _collect_rows(rs)
                logger.info(f"Retrieved {len(df)} {index_name} constituents for date {date or 'latest'}.")
                return df

    except (LoginError, NoDataFoundError, DataSourceError, ValueError):
        raise
    except Exception as e:
        logger.exception(f"Unexpected error fetching {index_name} constituents for date {date}: {e}")
        raise DataSourceError(f"Unexpected error fetching {index_name} constituents for date {date}: {e}")


def fetch_macro_data(
    bs_query_func: Callable,
    data_type_name: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    **kwargs,
) -> pd.DataFrame:
    date_range_log = f"from {start_date or 'default'} to {end_date or 'default'}"
    kwargs_log = f", extra_args={kwargs}" if kwargs else ""
    logger.info(f"Fetching {data_type_name} data {date_range_log}{kwargs_log}")

    max_retries, base_wait = _get_retry_config()
    try:
        for attempt in range(max_retries):
            with baostock_login_context():
                rs = bs_query_func(start_date=start_date, end_date=end_date, **kwargs)
                if rs.error_code != "0":
                    formatted_error = _format_baostock_error(rs.error_code, rs.error_msg)
                    logger.error(f"Baostock API error ({data_type_name}): {formatted_error}")

                    if (_is_not_logged_in(rs.error_code) or _is_transient_error(rs.error_code)) and attempt < max_retries - 1:
                        _invalidate_baostock_session()
                        _sleep_before_retry(attempt, base_wait, data_type_name)
                        continue

                    if "no record found" in (rs.error_msg or "").lower() or rs.error_code == "10002":
                        raise NoDataFoundError(
                            f"No {data_type_name} data found for the specified criteria. Baostock msg: {formatted_error}"
                        )
                    raise DataSourceError(f"Baostock API error fetching {data_type_name} data: {formatted_error}")

                df = _collect_rows(rs)
                logger.info(f"Retrieved {len(df)} {data_type_name} records.")
                return df

    except (LoginError, NoDataFoundError, DataSourceError, ValueError):
        raise
    except Exception as e:
        logger.exception(f"Unexpected error fetching {data_type_name} data: {e}")
        raise DataSourceError(f"Unexpected error fetching {data_type_name} data: {e}")


def fetch_generic_data(
    bs_query_func: Callable,
    data_type_name: str,
    **kwargs,
) -> pd.DataFrame:
    kwargs_log = f" with args: {kwargs}" if kwargs else ""
    logger.info(f"Fetching {data_type_name} data{kwargs_log}")

    max_retries, base_wait = _get_retry_config()
    try:
        for attempt in range(max_retries):
            with baostock_login_context():
                rs = bs_query_func(**kwargs)
                if rs.error_code != "0":
                    formatted_error = _format_baostock_error(rs.error_code, rs.error_msg)
                    logger.error(f"Baostock API error ({data_type_name}): {formatted_error}")

                    if (_is_not_logged_in(rs.error_code) or _is_transient_error(rs.error_code)) and attempt < max_retries - 1:
                        _invalidate_baostock_session()
                        _sleep_before_retry(attempt, base_wait, data_type_name)
                        continue

                    if "no record found" in (rs.error_msg or "").lower() or rs.error_code == "10002":
                        raise NoDataFoundError(
                            f"No {data_type_name} data found for the specified criteria. Baostock msg: {formatted_error}"
                        )
                    raise DataSourceError(f"Baostock API error fetching {data_type_name} data: {formatted_error}")

                df = _collect_rows(rs)
                logger.info(f"Retrieved {len(df)} {data_type_name} records.")
                return df

    except (LoginError, NoDataFoundError, DataSourceError, ValueError):
        raise
    except Exception as e:
        logger.exception(f"Unexpected error fetching {data_type_name} data: {e}")
        raise DataSourceError(f"Unexpected error fetching {data_type_name} data: {e}")


def format_fields(fields: Optional[List[str]], default_fields: List[str]) -> str:
    """Format field list for Baostock APIs."""
    if not fields:
        logger.debug(f"No specific fields requested, using defaults: {default_fields}")
        return ",".join(default_fields)

    if not all(isinstance(f, str) for f in fields):
        raise ValueError("All items in the fields list must be strings")

    logger.debug(f"Using requested fields: {fields}")
    return ",".join(fields)
