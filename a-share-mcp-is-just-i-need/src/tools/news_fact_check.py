"""
Web search and news fact-check tools for MCP server.
"""

from __future__ import annotations

import logging

from mcp.server.fastmcp import FastMCP

from ..data_source_interface import FinancialDataSource

logger = logging.getLogger(__name__)


def register_news_fact_check_tools(app: FastMCP, data_source: FinancialDataSource):
    @app.tool()
    def web_search(query: str, top_k: int = 8, days: int = 7) -> str:
        """
        Search web news links for a query and return compact results.

        Args:
            query: Search query text.
            top_k: Max number of links to return (1-20).
            days: Recency hint in days (currently advisory for search engines).
        """
        try:
            logger.info("Tool 'web_search' called. query=%s, top_k=%s, days=%s", query, top_k, days)
            if not hasattr(data_source, "web_search"):
                return "Error: data source does not implement web_search."
            return data_source.web_search(query=query, top_k=top_k, days=days)
        except Exception as e:  # noqa: BLE001
            logger.exception("Tool 'web_search' failed: %s", e)
            return f"Error: web_search failed: {e}"

    @app.tool()
    def fact_check_news_claim(claim: str, company_name: str = "", stock_code: str = "", top_k: int = 8) -> str:
        """
        Fact-check a news claim with multi-query web evidence.

        Args:
            claim: Claim text to verify.
            company_name: Optional company name for query expansion.
            stock_code: Optional stock code for query expansion.
            top_k: Max evidence links to inspect (1-20).
        """
        try:
            logger.info(
                "Tool 'fact_check_news_claim' called. claim=%s, company=%s, stock=%s, top_k=%s",
                claim,
                company_name,
                stock_code,
                top_k,
            )
            if not hasattr(data_source, "fact_check_news_claim"):
                return "Error: data source does not implement fact_check_news_claim."
            return data_source.fact_check_news_claim(
                claim=claim,
                company_name=company_name,
                stock_code=stock_code,
                top_k=top_k,
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("Tool 'fact_check_news_claim' failed: %s", e)
            return f"Error: fact_check_news_claim failed: {e}"

