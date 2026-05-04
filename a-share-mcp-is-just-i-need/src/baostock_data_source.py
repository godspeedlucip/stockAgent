"""Baostock-backed data source implementation."""

from __future__ import annotations

import logging
import os
import re
import time
from typing import List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import baostock as bs
import pandas as pd
import requests
from bs4 import BeautifulSoup

from .ai.structured_output import ScoreCalibration, fallback_parse_score, parse_score_payload
from .data_source_interface import DataSourceError, FinancialDataSource, LoginError, NoDataFoundError
from .tools.prompt_loader import load_prompt
from .utils import (
    _format_baostock_error,
    baostock_login_context,
    fetch_financial_data,
    fetch_generic_data,
    fetch_index_constituent_data,
    fetch_macro_data,
    format_fields,
)

logger = logging.getLogger(__name__)


DEFAULT_K_FIELDS = [
    "date",
    "code",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "adjustflag",
    "turn",
    "tradestatus",
    "pctChg",
    "peTTM",
    "pbMRQ",
    "psTTM",
    "pcfNcfTTM",
    "isST",
]

DEFAULT_K_BASE_FIELDS = [
    "date",
    "code",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "adjustflag",
]

KDATA_FIELD_DROP_PRIORITY = [
    "preclose",
    "turn",
    "tradestatus",
    "pctChg",
    "peTTM",
    "pbMRQ",
    "psTTM",
    "pcfNcfTTM",
    "isST",
    "adjustflag",
]

DEFAULT_BASIC_FIELDS = [
    "code",
    "code_name",
    "ipoDate",
    "outDate",
    "type",
    "status",
]


class BaostockDataSource(FinancialDataSource):
    """Financial data source using Baostock APIs."""

    def __init__(self) -> None:
        self._risk_model = None
        self._risk_tokenizer = None
        self._sentiment_model = None
        self._sentiment_tokenizer = None
        self._http_timeout_seconds = float(os.getenv("NEWS_HTTP_TIMEOUT_SECONDS", "10"))
        self._news_max_content_chars = int(os.getenv("NEWS_MAX_CONTENT_CHARS", "1800"))

    def _format_fields(self, fields: Optional[List[str]], default_fields: List[str]) -> str:
        return format_fields(fields, default_fields)

    def _build_k_query_field_list(self, fields: Optional[List[str]], frequency: str) -> List[str]:
        parsed = [item.strip() for item in self._format_fields(fields, DEFAULT_K_FIELDS).split(",") if item.strip()]
        # Weekly/monthly K data is more restrictive; start from a conservative field set to avoid 10004012 loops.
        if frequency in {"w", "m"}:
            conservative = [f for f in DEFAULT_K_BASE_FIELDS if f in parsed]
            if conservative:
                parsed = conservative
        # Keep stable order while removing duplicates.
        deduped = list(dict.fromkeys(parsed))
        return deduped or list(DEFAULT_K_BASE_FIELDS)

    def _drop_next_problematic_k_field(self, field_list: List[str]) -> Tuple[List[str], Optional[str]]:
        if not field_list:
            return field_list, None

        minimum_fields = {"date", "code", "open", "high", "low", "close"}
        if len(field_list) <= len(minimum_fields):
            return field_list, None

        for name in KDATA_FIELD_DROP_PRIORITY:
            if name in field_list:
                candidate = [f for f in field_list if f != name]
                if minimum_fields.issubset(set(candidate)):
                    return candidate, name

        for name in list(field_list):
            if name not in minimum_fields:
                candidate = [f for f in field_list if f != name]
                if minimum_fields.issubset(set(candidate)):
                    return candidate, name

        return field_list, None

    def get_profit_data(self, code: str, year: str, quarter: int) -> pd.DataFrame:
        return fetch_financial_data(bs.query_profit_data, "Profitability", code, year, quarter)

    def get_operation_data(self, code: str, year: str, quarter: int) -> pd.DataFrame:
        return fetch_financial_data(bs.query_operation_data, "Operation Capability", code, year, quarter)

    def get_growth_data(self, code: str, year: str, quarter: int) -> pd.DataFrame:
        return fetch_financial_data(bs.query_growth_data, "Growth Capability", code, year, quarter)

    def get_balance_data(self, code: str, year: str, quarter: int) -> pd.DataFrame:
        return fetch_financial_data(bs.query_balance_data, "Balance Sheet", code, year, quarter)

    def get_cash_flow_data(self, code: str, year: str, quarter: int) -> pd.DataFrame:
        return fetch_financial_data(bs.query_cash_flow_data, "Cash Flow", code, year, quarter)

    def get_dupont_data(self, code: str, year: str, quarter: int) -> pd.DataFrame:
        return fetch_financial_data(bs.query_dupont_data, "DuPont Analysis", code, year, quarter)

    def get_sz50_stocks(self, date: Optional[str] = None) -> pd.DataFrame:
        return fetch_index_constituent_data(bs.query_sz50_stocks, "SZSE 50", date)

    def get_hs300_stocks(self, date: Optional[str] = None) -> pd.DataFrame:
        return fetch_index_constituent_data(bs.query_hs300_stocks, "CSI 300", date)

    def get_zz500_stocks(self, date: Optional[str] = None) -> pd.DataFrame:
        return fetch_index_constituent_data(bs.query_zz500_stocks, "CSI 500", date)

    def get_deposit_rate_data(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        return fetch_macro_data(bs.query_deposit_rate_data, "Deposit Rate", start_date, end_date)

    def get_loan_rate_data(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        return fetch_macro_data(bs.query_loan_rate_data, "Loan Rate", start_date, end_date)

    def get_required_reserve_ratio_data(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        year_type: str = "0",
    ) -> pd.DataFrame:
        return fetch_macro_data(
            bs.query_required_reserve_ratio_data,
            "Required Reserve Ratio",
            start_date,
            end_date,
            yearType=year_type,
        )

    def get_money_supply_data_month(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        return fetch_macro_data(
            bs.query_money_supply_data_month,
            "Monthly Money Supply",
            start_date,
            end_date,
        )

    def get_money_supply_data_year(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        return fetch_macro_data(
            bs.query_money_supply_data_year,
            "Yearly Money Supply",
            start_date,
            end_date,
        )

    def get_trade_dates(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        return fetch_macro_data(bs.query_trade_dates, "Trade Dates", start_date, end_date)

    def get_historical_k_data(
        self,
        code: str,
        start_date: str,
        end_date: str,
        frequency: str = "d",
        adjust_flag: str = "3",
        fields: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        logger.info(
            "Fetching K-data for %s (%s to %s), freq=%s, adjust=%s",
            code,
            start_date,
            end_date,
            frequency,
            adjust_flag,
        )

        query_field_list = self._build_k_query_field_list(fields, frequency)
        max_retries = max(1, int(os.getenv("BAOSTOCK_MAX_RETRIES", "4")))
        base_wait = max(0.1, float(os.getenv("BAOSTOCK_RETRY_WAIT_SECONDS", "1.2")))

        try:
            with baostock_login_context():
                rs = None
                for attempt in range(max_retries):
                    query_fields = ",".join(query_field_list)
                    rs = bs.query_history_k_data_plus(
                        code,
                        query_fields,
                        start_date=start_date,
                        end_date=end_date,
                        frequency=frequency,
                        adjustflag=adjust_flag,
                    )
                    if rs.error_code == "0":
                        break

                    formatted_error = _format_baostock_error(rs.error_code, rs.error_msg)
                    logger.warning("K-data API error (%s): %s", code, formatted_error)

                    if rs.error_code == "10004012":
                        updated_fields, dropped = self._drop_next_problematic_k_field(query_field_list)
                        if dropped and updated_fields != query_field_list:
                            query_field_list = updated_fields
                            logger.warning(
                                "Retrying K-data with reduced fields; dropped '%s'. now=%s",
                                dropped,
                                ",".join(query_field_list),
                            )
                            continue

                    if attempt < max_retries - 1:
                        time.sleep(base_wait * (2**attempt))

                if rs is None or rs.error_code != "0":
                    final_msg = _format_baostock_error(rs.error_code if rs else "unknown", rs.error_msg if rs else "")
                    if rs and ("no record found" in (rs.error_msg or "").lower() or rs.error_code == "10002"):
                        raise NoDataFoundError(f"No historical data found for {code}. Baostock msg: {final_msg}")
                    raise DataSourceError(f"Baostock API error fetching K-data: {final_msg}")

                rows = []
                while rs.next():
                    rows.append(rs.get_row_data())
                if not rows:
                    raise NoDataFoundError(f"No historical data found for {code} in the specified range.")
                return pd.DataFrame(rows, columns=rs.fields)
        except (LoginError, NoDataFoundError, DataSourceError, ValueError):
            raise
        except Exception as exc:
            logger.exception("Unexpected error fetching K-data for %s: %s", code, exc)
            raise DataSourceError(f"Unexpected error fetching K-data for {code}: {exc}")

    def get_stock_basic_info(self, code: str, fields: Optional[List[str]] = None) -> pd.DataFrame:
        logger.info("Fetching basic info for %s", code)
        try:
            with baostock_login_context():
                rs = bs.query_stock_basic(code=code)
                if rs.error_code != "0":
                    formatted_error = _format_baostock_error(rs.error_code, rs.error_msg)
                    if "no record found" in (rs.error_msg or "").lower() or rs.error_code == "10002":
                        raise NoDataFoundError(f"No basic info found for {code}. Baostock msg: {formatted_error}")
                    raise DataSourceError(f"Baostock API error fetching basic info: {formatted_error}")

                rows = []
                while rs.next():
                    rows.append(rs.get_row_data())
                if not rows:
                    raise NoDataFoundError(f"No basic info found for {code}.")

                df = pd.DataFrame(rows, columns=rs.fields)
                if not fields:
                    return df

                valid_fields = [col for col in fields if col in df.columns]
                if not valid_fields:
                    raise ValueError(f"None of requested fields exist. available={df.columns.tolist()}")
                return df[valid_fields]
        except (LoginError, NoDataFoundError, DataSourceError, ValueError):
            raise
        except Exception as exc:
            logger.exception("Unexpected error fetching basic info for %s: %s", code, exc)
            raise DataSourceError(f"Unexpected error fetching basic info for {code}: {exc}")

    def get_dividend_data(self, code: str, year: str, year_type: str = "report") -> pd.DataFrame:
        return fetch_generic_data(
            bs.query_dividend_data,
            "Dividend",
            code=code,
            year=year,
            yearType=year_type,
        )

    def get_adjust_factor_data(self, code: str, start_date: str, end_date: str) -> pd.DataFrame:
        return fetch_generic_data(
            bs.query_adjust_factor,
            "Adjustment Factor",
            code=code,
            start_date=start_date,
            end_date=end_date,
        )

    def get_performance_express_report(self, code: str, start_date: str, end_date: str) -> pd.DataFrame:
        return fetch_generic_data(
            bs.query_performance_express_report,
            "Performance Express Report",
            code=code,
            start_date=start_date,
            end_date=end_date,
        )

    def get_forecast_report(self, code: str, start_date: str, end_date: str) -> pd.DataFrame:
        return fetch_generic_data(
            bs.query_forecast_report,
            "Performance Forecast Report",
            code=code,
            start_date=start_date,
            end_date=end_date,
        )

    def get_stock_industry(self, code: Optional[str] = None, date: Optional[str] = None) -> pd.DataFrame:
        df = fetch_generic_data(bs.query_stock_industry, "Industry", date=date)
        if code:
            return df[df["code"] == code].reset_index(drop=True)
        return df

    def get_all_stock(self, date: Optional[str] = None) -> pd.DataFrame:
        return fetch_generic_data(bs.query_all_stock, "All Stocks", date=date)

    def crawl_news(self, query: str, top_k: int = 10) -> str:
        top_k = max(1, min(20, int(top_k)))
        # Try multiple search engines: Sogou (least anti-bot) → Bing → Baidu
        candidates = self._search_sogou_news(query=query, top_k=top_k * 2)
        if not candidates:
            candidates = self._search_bing_news(query=query, top_k=top_k * 2)
        if not candidates:
            candidates = self._search_baidu_news(query=query, top_k=top_k * 2)
        if not candidates:
            return f"No news found for '{query}'."

        risk_model, risk_tokenizer = self._load_risk_model()
        sentiment_model, sentiment_tokenizer = self._load_sentiment_model()

        selected = []
        for item in candidates:
            content = self._get_article_content(item["url"])
            summary = (content or item.get("summary", "")).strip()
            if not summary:
                continue
            summary = summary[: self._news_max_content_chars]

            risk_text = self._analyze_risk(summary, risk_model, risk_tokenizer) if risk_model else "Risk: n/a"
            sentiment_text = (
                self._analyze_sentiment(summary, sentiment_model, sentiment_tokenizer)
                if sentiment_model
                else "Sentiment: n/a"
            )

            selected.append(
                {
                    "title": item["title"],
                    "source": item.get("source", "unknown"),
                    "summary": summary,
                    "url": item["url"],
                    "risk": risk_text,
                    "sentiment": sentiment_text,
                }
            )
            if len(selected) >= top_k:
                break

        if not selected:
            return f"No usable news content found for '{query}'."

        lines = [f"Found {len(selected)} news items for '{query}':", ""]
        for idx, item in enumerate(selected, start=1):
            lines.append(f"{idx}. {item['title']}")
            lines.append(f"   Source: {item['source']}")
            lines.append(f"   Risk: {item['risk']}")
            lines.append(f"   Sentiment: {item['sentiment']}")
            lines.append(f"   Summary: {item['summary'][:280]}")
            lines.append(f"   Link: {item['url']}")
            lines.append("")
        return "\n".join(lines).strip()

    def web_search(self, query: str, top_k: int = 8, days: int = 7) -> str:
        top_k = max(1, min(20, int(top_k)))
        days = max(1, min(30, int(days)))
        records = self._search_baidu_news(query=query, top_k=max(top_k, 12))
        if not records:
            return f"status=no_data\nquery={query}\nmessage=No web results found."

        lines = [f"status=ok", f"query={query}", f"days_hint={days}", "results:"]
        for idx, item in enumerate(records[:top_k], start=1):
            source = item.get("source", "unknown")
            title = item.get("title", "").replace("\n", " ").strip()
            summary = item.get("summary", "").replace("\n", " ").strip()
            url = item.get("url", "").strip()
            lines.append(f"{idx}. title={title}")
            lines.append(f"   source={source}")
            lines.append(f"   summary={summary[:180]}")
            lines.append(f"   link={url}")
        return "\n".join(lines).strip()

    def fact_check_news_claim(self, claim: str, company_name: str = "", stock_code: str = "", top_k: int = 8) -> str:
        cleaned_claim = (claim or "").strip()
        if not cleaned_claim:
            return "status=error\nmessage=claim is required."

        top_k = max(1, min(20, int(top_k)))

        queries = [cleaned_claim]
        if company_name:
            queries.append(f"{company_name} {cleaned_claim}")
        if stock_code:
            queries.append(f"{stock_code} {cleaned_claim}")
        if company_name and stock_code:
            queries.append(f"{company_name} {stock_code} {cleaned_claim}")
        queries = list(dict.fromkeys([q.strip() for q in queries if q.strip()]))

        candidates: list[dict] = []
        seen_urls: set[str] = set()
        for q in queries:
            for item in self._search_baidu_news(query=q, top_k=max(top_k * 2, 12)):
                url = (item.get("url") or "").strip()
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                candidates.append(item)
                if len(candidates) >= top_k * 4:
                    break
            if len(candidates) >= top_k * 4:
                break

        if not candidates:
            return f"status=no_data\nclaim={cleaned_claim}\nmessage=No candidate evidence found."

        claim_tokens = self._claim_tokens(cleaned_claim)
        evidence: list[dict] = []
        support_count = 0
        refute_count = 0
        tier1_count = 0
        tier2_count = 0
        used_domains: set[str] = set()

        for item in candidates:
            title = item.get("title", "")
            summary = item.get("summary", "")
            url = item.get("url", "")
            body = self._get_article_content(url)[:1000]
            text = f"{title} {summary} {body}".strip()
            overlap = self._calc_overlap_score(claim_tokens, text)
            if overlap < 0.15:
                continue

            tier = self._source_tier_from_item(item, text)
            stance = self._stance_from_text(text)
            domain = self._domain(url)
            if domain:
                used_domains.add(domain)

            if tier == "tier1":
                tier1_count += 1
            elif tier == "tier2":
                tier2_count += 1

            if stance == "refute":
                refute_count += 1
            elif stance == "support":
                support_count += 1

            evidence.append(
                {
                    "title": title,
                    "url": url,
                    "tier": tier,
                    "stance": stance,
                    "overlap": overlap,
                    "domain": domain,
                }
            )
            if len(evidence) >= top_k:
                break

        if not evidence:
            return (
                "status=ok\n"
                f"claim={cleaned_claim}\n"
                "fact_check_status=unverified\n"
                "fact_check_score=45\n"
                "support_count=0\n"
                "refute_count=0\n"
                "tier1_count=0\n"
                "tier2_count=0\n"
                "basis=low_relevance_results\n"
                "links=\n"
            )

        corroboration = len(used_domains)
        score = 48
        score += min(24, tier1_count * 10 + tier2_count * 5)
        score += min(18, corroboration * 6)
        score += min(16, support_count * 6)
        score -= min(30, refute_count * 10)
        if refute_count > support_count:
            score -= 8
        elif support_count > 0 and refute_count == 0:
            score += 6
        score = max(0, min(100, score))

        if refute_count >= 2 and refute_count > support_count:
            status = "high_risk_false" if score < 35 else "likely_false"
        elif support_count >= 2 and refute_count == 0 and (tier1_count > 0 or tier2_count >= 2):
            status = "confirmed_true" if score >= 82 else "likely_true"
        elif score >= 68:
            status = "likely_true"
        elif score >= 45:
            status = "unverified"
        elif score >= 28:
            status = "likely_false"
        else:
            status = "high_risk_false"

        sorted_ev = sorted(evidence, key=lambda x: (x["tier"], -x["overlap"]), reverse=False)
        top_links = [ev["url"] for ev in sorted_ev[: min(4, len(sorted_ev))] if ev.get("url")]
        basis = (
            f"cross_source_domains={corroboration};"
            f"tier1={tier1_count};tier2={tier2_count};"
            f"support={support_count};refute={refute_count}"
        )

        lines = [
            "status=ok",
            f"claim={cleaned_claim}",
            f"fact_check_status={status}",
            f"fact_check_score={score}",
            f"support_count={support_count}",
            f"refute_count={refute_count}",
            f"tier1_count={tier1_count}",
            f"tier2_count={tier2_count}",
            f"basis={basis}",
            "links=",
        ]
        lines.extend([f"- {lnk}" for lnk in top_links])
        return "\n".join(lines).strip()

    def _search_sogou_news(self, query: str, top_k: int) -> list[dict]:
        """Search news via Sogou (less aggressive anti-bot than Baidu).

        Sogou's result structure: div.vrwrap > h3.vr-title > a (with Sogou redirect
        href), plus div.fz-mid.space-txt for summary, and a.citeLinkClass with the
        real destination URL.
        """
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        url = "https://www.sogou.com/web"
        params = {"query": query}
        try:
            response = requests.get(url, params=params, headers=headers, timeout=self._http_timeout_seconds, allow_redirects=True)
            response.raise_for_status()
        except Exception as exc:
            logger.warning("Sogou news search failed for '%s': %s", query, exc)
            return []

        soup = BeautifulSoup(response.text, "html.parser")
        records = []
        seen = set()

        for vrwrap in soup.select("div.vrwrap"):
            # Title: h3.vr-title a
            title_a = vrwrap.select_one("h3.vr-title a, h3 a")
            if not title_a:
                continue
            title = title_a.get_text(" ", strip=True)
            if not title or len(title) < 5:
                continue

            # Summary: div.fz-mid.space-txt, div.text-layout, etc.
            summary = ""
            for sel in ["div.fz-mid.space-txt", "div.text-layout", "div.img-flex", "div.star-wiki"]:
                summary_div = vrwrap.select_one(sel)
                if summary_div:
                    summary = summary_div.get_text(" ", strip=True)
                    if len(summary) > 20:
                        break

            # Real URL: prefer citeLinkClass href, but Sogou often truncates it.
            # Use the Sogou redirect link as primary URL, keep real URL as reference.
            real_url = ""
            sogou_url = (title_a.get("href") or "").strip()
            if sogou_url.startswith("/"):
                sogou_url = urljoin("https://www.sogou.com", sogou_url)

            source_name = "Sogou"
            cite_a = vrwrap.select_one("a.citeLinkClass")
            if cite_a:
                cite_href = (cite_a.get("href") or "").strip()
                if cite_href and cite_href.startswith("http") and not cite_href.startswith("https://www.sogou.com"):
                    real_url = cite_href
                cite_text = cite_a.get_text(" ", strip=True)
                url_match = re.search(r"(https?://)", cite_text)
                if url_match:
                    source_name = cite_text[: url_match.start()].strip() or "Sogou"

            # Use real URL if available, otherwise Sogou redirect link
            final_url = real_url if real_url else sogou_url

            if final_url in seen:
                continue
            seen.add(final_url)

            records.append({
                "title": title,
                "url": final_url,
                "summary": summary[:300],
                "source": source_name,
            })
            if len(records) >= top_k:
                break

        if not records:
            logger.warning("Sogou news parsing found 0 results for '%s'", query)
        return records

    def _search_bing_news(self, query: str, top_k: int) -> list[dict]:
        """Search news via Bing."""
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        url = "https://www.bing.com/search"
        params = {"q": query, "mkt": "zh-CN", "count": str(min(top_k, 15))}
        try:
            response = requests.get(url, params=params, headers=headers, timeout=self._http_timeout_seconds)
            response.raise_for_status()
        except Exception as exc:
            logger.warning("Bing news search failed for '%s': %s", query, exc)
            return []

        soup = BeautifulSoup(response.text, "html.parser")
        records = []
        seen = set()

        for anchor in soup.select("li.b_algo h2 a, .b_title h2 a, h2 a[href], ol#b_results li h2 a"):
            href = (anchor.get("href") or "").strip()
            title = anchor.get_text(" ", strip=True)
            if not href or not title or len(title) < 5:
                continue
            if href in seen:
                continue
            seen.add(href)
            # Try to find snippet
            summary = ""
            parent_li = anchor.find_parent("li")
            if parent_li:
                p_tag = parent_li.find("p")
                if p_tag:
                    summary = p_tag.get_text(" ", strip=True)[:300]
            records.append({"title": title, "url": href, "summary": summary, "source": "Bing"})
            if len(records) >= top_k:
                break

        if not records:
            logger.warning("Bing news parsing found 0 results for '%s'", query)
        return records

    def _search_baidu_news(self, query: str, top_k: int) -> list[dict]:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": "https://www.baidu.com/",
        }
        url = "https://www.baidu.com/s"
        params = {"wd": query, "tn": "news"}
        try:
            response = requests.get(url, params=params, headers=headers, timeout=self._http_timeout_seconds)
            response.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            logger.warning("News search failed for '%s': %s", query, exc)
            return []

        soup = BeautifulSoup(response.text, "html.parser")

        # Detect CAPTCHA / block page — check URL after redirect and page content
        final_url = response.url or ""
        page_text = soup.get_text(" ", strip=True)
        if any(kw in final_url + " " + page_text for kw in [
            "wappass.baidu.com", "百度安全验证", "请输入验证码", "verify", "captcha", "tuxing",
        ]):
            logger.warning("Baidu returned a CAPTCHA/verification page for query '%s' (url=%s)", query, final_url[:80])
            return []

        # If page is suspiciously short, likely blocked
        if len(page_text) < 200:
            logger.warning("Baidu returned unusually short page (%d chars) for '%s', likely blocked", len(page_text), query)
            return []

        records = []
        seen = set()

        selector_groups = [
            # Current Baidu news result selectors (try multiple patterns)
            ["h3.news-title_1YtI1 a", "h3.c-title a", ".result h3 a", "h3 a"],
            # More generic patterns
            [".c-container h3 a", ".result-op h3 a", "div.result h3 a"],
            # Broadest fallback: any h3 with a link
            ["h3 a[href]"],
        ]

        anchors = []
        for selectors in selector_groups:
            for sel in selectors:
                found = soup.select(sel)
                if found:
                    anchors = found
                    break
            if anchors:
                break

        # Last resort: find all links that look like news results
        if not anchors:
            anchors = [
                a for a in soup.find_all("a", href=True)
                if a.get_text(" ", strip=True) and len(a.get_text(" ", strip=True)) > 4
            ]

        for anchor in anchors:
            href = (anchor.get("href") or "").strip()
            title = anchor.get_text(" ", strip=True)
            if not href or not title:
                continue
            if len(title) < 5:
                continue
            if href in seen:
                continue
            seen.add(href)
            # Try to find a summary sibling
            summary = ""
            parent = anchor.find_parent(["div", "li", "section"])
            if parent:
                summary_candidates = parent.find_all(["div", "p", "span"], limit=3)
                for sc in summary_candidates:
                    text = sc.get_text(" ", strip=True)
                    if len(text) > len(title) + 10:
                        summary = text
                        break
            records.append({"title": title, "url": href, "summary": summary, "source": "Baidu"})
            if len(records) >= top_k:
                break

        if not records:
            logger.warning("Baidu news parsing found 0 results for '%s' (page length=%d)", query, len(page_text))
        return records

    def _domain(self, url: str) -> str:
        try:
            return (urlparse(url).netloc or "").lower()
        except Exception:
            return ""

    def _source_tier_from_item(self, item: dict, text: str) -> str:
        source_hint = (item.get("source") or "").lower()
        domain = self._domain(item.get("url", ""))
        blob = f"{source_hint} {domain} {text}".lower()
        tier1_signals = (
            "cninfo",
            "sse.com",
            "szse.cn",
            "gov.cn",
            "证监会",
            "交易所",
            "公告",
            "公司官网",
        )
        tier2_signals = (
            "reuters",
            "bloomberg",
            "wsj",
            "cnbc",
            "finance.sina",
            "eastmoney",
            "财联社",
            "证券时报",
            "上证报",
            "中证报",
            "新华网",
        )
        if any(sig in blob for sig in tier1_signals):
            return "tier1"
        if any(sig in blob for sig in tier2_signals):
            return "tier2"
        return "tier3"

    def _claim_tokens(self, text: str) -> list[str]:
        if not text:
            return []
        tokens = re.findall(r"[A-Za-z0-9]{2,}|[\u4e00-\u9fff]{2,}", text.lower())
        stop = {"公司", "新闻", "消息", "相关", "有关", "this", "that", "with", "from"}
        return [t for t in tokens if t not in stop]

    def _calc_overlap_score(self, claim_tokens: list[str], text: str) -> float:
        if not claim_tokens or not text:
            return 0.0
        lowered = text.lower()
        hit = 0
        for token in claim_tokens:
            if token in lowered:
                hit += 1
        return hit / max(1, len(claim_tokens))

    def _stance_from_text(self, text: str) -> str:
        lowered = (text or "").lower()
        refute_markers = (
            "谣言",
            "不实",
            "假消息",
            "辟谣",
            "澄清",
            "并非",
            "未发生",
            "警方通报",
            "debunk",
            "false",
            "not true",
            "misleading",
        )
        support_markers = (
            "公告",
            "确认",
            "证实",
            "发布",
            "official",
            "announced",
            "reported",
            "statement",
        )
        if any(m in lowered for m in refute_markers):
            return "refute"
        if any(m in lowered for m in support_markers):
            return "support"
        return "neutral"

    def _get_article_content(self, url: str) -> str:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        try:
            resp = requests.get(url, headers=headers, timeout=self._http_timeout_seconds, allow_redirects=True)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            parts = []
            # Chinese financial/news sites typically use these content containers
            for node in soup.select(
                "article p, .article p, .content p, .article-content p, "
                ".news-content p, .post-content p, .entry-content p, "
                "#article p, #content p, .text p, .body p, p"
            ):
                text = node.get_text(" ", strip=True)
                if len(text) < 30:
                    continue
                parts.append(text)
                if len(" ".join(parts)) >= self._news_max_content_chars:
                    break
            return " ".join(parts).strip()[: self._news_max_content_chars]
        except Exception:  # noqa: BLE001
            return ""

    def _load_risk_model(self):
        if self._risk_model is not None and self._risk_tokenizer is not None:
            return self._risk_model, self._risk_tokenizer
        model_path = os.getenv("RISK_MODEL_PATH", "").strip()
        if not model_path:
            return None, None
        try:
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self._risk_tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
            self._risk_model = AutoModelForCausalLM.from_pretrained(model_path, trust_remote_code=True)
            self._risk_model.eval()
            return self._risk_model, self._risk_tokenizer
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to load risk model from '%s': %s", model_path, exc)
            self._risk_model, self._risk_tokenizer = None, None
            return None, None

    def _load_sentiment_model(self):
        if self._sentiment_model is not None and self._sentiment_tokenizer is not None:
            return self._sentiment_model, self._sentiment_tokenizer
        model_path = os.getenv("SENTIMENT_MODEL_PATH", "").strip()
        if not model_path:
            return None, None
        try:
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self._sentiment_tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
            self._sentiment_model = AutoModelForCausalLM.from_pretrained(model_path, trust_remote_code=True)
            self._sentiment_model.eval()
            return self._sentiment_model, self._sentiment_tokenizer
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to load sentiment model from '%s': %s", model_path, exc)
            self._sentiment_model, self._sentiment_tokenizer = None, None
            return None, None

    def _score_text(
        self,
        *,
        task: str,
        content: str,
        model,
        tokenizer,
        system_prompt_name: str,
        fewshot_names: List[str],
    ) -> Tuple[Optional[int], str]:
        system_prompt = load_prompt(system_prompt_name)
        fewshots = [load_prompt(name) for name in fewshot_names]
        user_prompt = (
            "News Content:\n"
            f"{content}\n\n"
            "Return only one JSON object with keys: score (1-5), label, reason."
        )
        prompt = "\n\n".join([system_prompt] + fewshots + [user_prompt])

        try:
            import torch

            inputs = tokenizer(prompt, return_tensors="pt", truncation=True, max_length=2048)
            with torch.no_grad():
                output_ids = model.generate(
                    **inputs,
                    max_new_tokens=128,
                    do_sample=False,
                    pad_token_id=tokenizer.eos_token_id,
                )
            text = tokenizer.decode(output_ids[0], skip_special_tokens=True)
            payload = parse_score_payload(text)
            score = payload["score"] if payload else fallback_parse_score(text)
            if score is None:
                return None, "model output unparseable"

            slope = float(os.getenv(f"{task.upper()}_CALIBRATION_SLOPE", "1.0"))
            intercept = float(os.getenv(f"{task.upper()}_CALIBRATION_INTERCEPT", "0.0"))
            calibrated = ScoreCalibration(task=task, slope=slope, intercept=intercept).apply(score)
            reason = payload.get("reason", "") if payload else ""
            return calibrated, reason
        except Exception as exc:  # noqa: BLE001
            logger.warning("Scoring failed for task '%s': %s", task, exc)
            return None, str(exc)

    def _analyze_risk(self, content: str, model, tokenizer) -> str:
        score, reason = self._score_text(
            task="risk",
            content=content,
            model=model,
            tokenizer=tokenizer,
            system_prompt_name="risk_system.txt",
            fewshot_names=["risk_fewshot_down.txt", "risk_fewshot_flat.txt", "risk_fewshot_up.txt"],
        )
        if score is None:
            return "n/a"
        label_map = {1: "very low", 2: "low", 3: "neutral", 4: "high", 5: "very high"}
        if reason:
            return f"{score}/5 ({label_map.get(score, 'unknown')}): {reason}"
        return f"{score}/5 ({label_map.get(score, 'unknown')})"

    def _analyze_sentiment(self, content: str, model, tokenizer) -> str:
        score, reason = self._score_text(
            task="sentiment",
            content=content,
            model=model,
            tokenizer=tokenizer,
            system_prompt_name="sentiment_system.txt",
            fewshot_names=["sentiment_fewshot_neg.txt", "sentiment_fewshot_neu.txt", "sentiment_fewshot_pos.txt"],
        )
        if score is None:
            return "n/a"
        label_map = {1: "very negative", 2: "negative", 3: "neutral", 4: "positive", 5: "very positive"}
        if reason:
            return f"{score}/5 ({label_map.get(score, 'unknown')}): {reason}"
        return f"{score}/5 ({label_map.get(score, 'unknown')})"
