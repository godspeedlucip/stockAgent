"""News analysis agent."""

from __future__ import annotations

import asyncio
import os
import re
import time
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any, Dict

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphRecursionError
from langgraph.prebuilt import create_react_agent

from src.tools.mcp_client import get_mcp_tools
from src.utils.execution_logger import get_execution_logger
from src.utils.lora_scorer import get_local_lora_scorer
from src.utils.logging_config import ERROR_ICON, SUCCESS_ICON, WAIT_ICON, setup_logger
from src.utils.prompt_loader import load_agent_prompt
from src.utils.state_definition import AgentState
from src.utils.structured_analysis import upsert_structured_analysis

load_dotenv(override=True)
logger = setup_logger(__name__)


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


def _is_weak_news_payload(text: str) -> bool:
    if not isinstance(text, str):
        return True
    lowered = text.lower().strip()
    if not lowered:
        return True
    if len(lowered) < 80:
        return True
    weak_markers = (
        "error:",
        "no news",
        "tool not found: crawl_news",
    )
    return any(marker in lowered for marker in weak_markers)


def _extract_date(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", text)
    if not m:
        return ""
    y, mm, dd = m.group(1), int(m.group(2)), int(m.group(3))
    return f"{y}-{mm:02d}-{dd:02d}"


def _safe_parse_date(date_text: str) -> datetime | None:
    if not date_text:
        return None
    try:
        return datetime.strptime(date_text, "%Y-%m-%d")
    except Exception:
        return None


def _normalize_url(url: str) -> str:
    if not url:
        return ""
    cleaned = url.strip().lower()
    cleaned = re.sub(r"^https?://", "", cleaned)
    cleaned = cleaned.split("#", 1)[0]
    cleaned = cleaned.rstrip("/")
    return cleaned


def _is_title_near_duplicate(a: str, b: str) -> bool:
    if not a or not b:
        return False
    a_clean = re.sub(r"\s+", "", a.lower())
    b_clean = re.sub(r"\s+", "", b.lower())
    if a_clean == b_clean:
        return True
    return SequenceMatcher(None, a_clean, b_clean).ratio() >= 0.88


def _source_tier(source: str, text: str) -> str:
    check = f"{source} {text}".lower()
    if any(k in check for k in ("cninfo", "sse.com", "szse", "交易所", "公告")):
        return "tier1"
    if any(k in check for k in ("证券", "财联社", "新浪财经", "东方财富", "上证报", "中证报")):
        return "tier2"
    return "tier3"


def _event_weight(text: str) -> int:
    lowered = (text or "").lower()
    key_weights = [
        ("公告", 6),
        ("财报", 6),
        ("业绩", 7),
        ("回购", 5),
        ("增持", 5),
        ("减持", 6),
        ("处罚", 7),
        ("监管", 6),
        ("政策", 5),
        ("订单", 5),
        ("earnings", 6),
        ("guidance", 5),
        ("forecast", 4),
    ]
    score = 0
    for key, weight in key_weights:
        if key in lowered:
            score += weight
    return score


def _infer_direction(text: str) -> str:
    lowered = (text or "").lower()
    pos = ("增长", "上调", "超预期", "positive", "beat", "回购", "增持")
    neg = ("下滑", "下调", "不及预期", "negative", "miss", "减持", "处罚")
    has_pos = any(k in lowered for k in pos)
    has_neg = any(k in lowered for k in neg)
    if has_pos and not has_neg:
        return "positive"
    if has_neg and not has_pos:
        return "negative"
    return "neutral"


def _event_type(text: str) -> str:
    lowered = (text or "").lower()
    if any(k in lowered for k in ("业绩", "财报", "earnings", "guidance")):
        return "earnings"
    if any(k in lowered for k in ("监管", "问询", "处罚", "政策", "policy")):
        return "regulation"
    if any(k in lowered for k in ("回购", "增持", "减持", "股份")):
        return "capital_action"
    if any(k in lowered for k in ("供应链", "产能", "订单", "交付")):
        return "operations"
    if any(k in lowered for k in ("舆情", "传闻", "微博", "网传")):
        return "public_opinion"
    return "general_news"


def _affected_dimension(text: str) -> str:
    lowered = (text or "").lower()
    if any(k in lowered for k in ("收入", "营收", "订单", "销量", "revenue")):
        return "revenue"
    if any(k in lowered for k in ("利润", "毛利", "净利", "margin", "eps")):
        return "profit"
    if any(k in lowered for k in ("估值", "pe", "pb", "valuation")):
        return "valuation"
    return "sentiment"


def _title_signature(text: str) -> str:
    if not text:
        return ""
    normalized = re.sub(r"https?://\S+", " ", text.lower())
    normalized = re.sub(r"[\W_]+", "", normalized, flags=re.UNICODE)
    return normalized[:80]


def _has_rumor_markers(text: str) -> bool:
    lowered = (text or "").lower()
    rumor_markers = (
        "传闻",
        "网传",
        "据传",
        "消息称",
        "未经证实",
        "未证实",
        "rumor",
        "unverified",
        "speculation",
    )
    return any(marker in lowered for marker in rumor_markers)


def _factcheck_status_from_score(score: int) -> str:
    if score >= 82:
        return "confirmed_true"
    if score >= 68:
        return "likely_true"
    if score >= 45:
        return "unverified"
    if score >= 28:
        return "likely_false"
    return "high_risk_false"


def _factcheck_label(status: str) -> str:
    labels = {
        "confirmed_true": "✅ confirmed_true",
        "likely_true": "⚠️ likely_true",
        "unverified": "❓ unverified",
        "likely_false": "⚠️ likely_false",
        "high_risk_false": "❌ high_risk_false",
    }
    return labels.get(status, "❓ unverified")


def _build_factcheck_basis(item: dict[str, str]) -> str:
    bits: list[str] = []
    tier = item.get("source_tier", "tier3")
    corr = int(item.get("corroboration_count", "1"))
    has_url = bool(item.get("url"))
    if tier == "tier1":
        bits.append("source=tier1")
    elif tier == "tier2":
        bits.append("source=tier2")
    else:
        bits.append("source=tier3")
    bits.append(f"cross_source_hits={corr}")
    bits.append("has_link=yes" if has_url else "has_link=no")
    if _has_rumor_markers(f"{item.get('title', '')} {item.get('summary', '')}"):
        bits.append("rumor_marker=present")
    return ", ".join(bits)


def _apply_factcheck(item: dict[str, str]) -> dict[str, str]:
    text = f"{item.get('title', '')} {item.get('summary', '')}"
    tier = item.get("source_tier", "tier3")
    corr = int(item.get("corroboration_count", "1"))
    has_url = bool(item.get("url"))
    channel = item.get("channel", "news")

    score = 50
    if tier == "tier1":
        score += 20
    elif tier == "tier2":
        score += 8
    else:
        score -= 10

    if has_url:
        score += 12
    else:
        score -= 5

    score += min(20, max(0, corr - 1) * 8)

    if channel == "announcement":
        score += 6

    if _has_rumor_markers(text):
        score -= 12

    if not item.get("summary") and not has_url:
        score -= 10

    score = max(0, min(100, score))

    status = _factcheck_status_from_score(score)
    if _has_rumor_markers(text) and score < 55:
        status = "likely_false" if score < 45 else "unverified"

    item["fact_check_score"] = str(score)
    item["fact_check_status"] = status
    item["fact_check_label"] = _factcheck_label(status)
    item["fact_check_basis"] = _build_factcheck_basis(item)
    return item


def _parse_kv_payload(text: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip().lower()
        if key:
            parsed[key] = v.strip()
    return parsed


def _safe_int(value: str, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except Exception:
        return default


async def _enrich_news_with_factcheck_tool(
    tools,
    items: list[dict[str, str]],
    company_name: str,
    stock_code: str,
    top_n: int = 8,
) -> list[dict[str, str]]:
    target_indexes: list[int] = []
    for idx, item in enumerate(items):
        if _is_placeholder_news_item(item):
            continue
        if not item.get("title"):
            continue
        target_indexes.append(idx)
        if len(target_indexes) >= top_n:
            break

    if not target_indexes:
        return items

    tasks = []
    for idx in target_indexes:
        item = items[idx]
        claim = f"{item.get('title', '')}. {item.get('summary', '')}".strip()[:260]
        tasks.append(
            _invoke_tool_by_name(
                tools,
                "fact_check_news_claim",
                {
                    "claim": claim,
                    "company_name": company_name or "",
                    "stock_code": stock_code or "",
                    "top_k": 6,
                },
            )
        )

    results = await asyncio.gather(*tasks)

    for idx, payload_text in zip(target_indexes, results):
        if not payload_text or "tool not found: fact_check_news_claim" in payload_text.lower():
            continue
        parsed = _parse_kv_payload(payload_text)
        if parsed.get("status") != "ok":
            continue

        status = parsed.get("fact_check_status", "").strip().lower()
        if status:
            items[idx]["fact_check_status"] = status
            items[idx]["fact_check_label"] = _factcheck_label(status)

        score = _safe_int(parsed.get("fact_check_score", "0"), default=-1)
        if score >= 0:
            items[idx]["fact_check_score"] = str(score)

        basis = parsed.get("basis", "").strip()
        if basis:
            support_count = _safe_int(parsed.get("support_count", "0"))
            refute_count = _safe_int(parsed.get("refute_count", "0"))
            items[idx]["fact_check_basis"] = (
                f"{basis}, support={support_count}, refute={refute_count}, verifier=web_fact_check"
            )
    return items


def _time_decay_score(date_text: str, baseline_date: str | None) -> int:
    base = _safe_parse_date(baseline_date or "")
    event = _safe_parse_date(date_text)
    if not base or not event:
        return -3
    delta_days = (base - event).days
    if delta_days < 0:
        return -1
    if delta_days <= 30:
        return 6
    if delta_days <= 90:
        return 2
    if delta_days <= 180:
        return -2
    return -6


def _impact_horizon(date_text: str, baseline_date: str | None) -> str:
    base = _safe_parse_date(baseline_date or "")
    event = _safe_parse_date(date_text)
    if not base or not event:
        return "unknown"
    delta_days = max(0, (base - event).days)
    if delta_days <= 14:
        return "short"
    if delta_days <= 90:
        return "mid"
    return "long"


def _is_stale_for_top(date_text: str, baseline_date: str | None) -> bool:
    base = _safe_parse_date(baseline_date or "")
    event = _safe_parse_date(date_text)
    if not base or not event:
        return False
    return (base - event).days > 365


def _query_channel(query: str) -> str:
    if any(k in query for k in ("公告", "财报", "业绩", "监管", "回购", "增持", "减持")):
        return "announcement"
    return "news"


def _extract_url_from_text(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"https?://\S+", text)
    return m.group(0).rstrip(".,;)]") if m else ""


def _is_placeholder_text(text: str) -> bool:
    lowered = (text or "").strip().lower()
    if not lowered:
        return True
    markers = (
        "no news found",
        "no relevant news",
        "未找到",
        "暂无相关新闻",
        "无相关新闻",
        "新闻爬取完成，返回结果长度",
        "tool not found",
        "error:",
    )
    return any(marker in lowered for marker in markers)


def _is_placeholder_news_item(item: dict[str, str]) -> bool:
    title = item.get("title", "")
    summary = item.get("summary", "")
    source = item.get("source", "")
    text = f"{title} {summary}".strip()
    if _is_placeholder_text(text):
        return True
    if source == "crawler_fallback" and _is_placeholder_text(title):
        return True
    return False


def _extract_field_value(line: str) -> str:
    parts = re.split(r"[:：]", line, maxsplit=1)
    if len(parts) == 2:
        return parts[1].strip()
    return ""


def _bootstrap_items_from_payload(payload: str, query: str) -> list[dict[str, str]]:
    lines = [ln.strip() for ln in (payload or "").splitlines() if ln.strip()]
    if not lines:
        return []

    skip_markers = (
        "error:",
        "tool not found",
        "no news",
        "新闻爬取完成",
        "返回结果长度",
    )
    items: list[dict[str, str]] = []
    for line in lines:
        lowered = line.lower()
        if any(marker in lowered for marker in skip_markers):
            continue
        if len(line) < 8:
            continue

        clean_line = re.sub(r"^\d+[.)、]\s*", "", line)
        item = {
            "title": clean_line[:80],
            "source": "crawler_fallback",
            "summary": clean_line[:220],
            "url": _extract_url_from_text(clean_line),
            "query": query,
            "channel": _query_channel(query),
        }
        items.append(item)
        if len(items) >= 5:
            break

    if not items and payload.strip():
        snippet = payload.strip().replace("\n", " ")[:220]
        items.append(
            {
                "title": snippet[:80],
                "source": "crawler_fallback",
                "summary": snippet,
                "url": _extract_url_from_text(snippet),
                "query": query,
                "channel": _query_channel(query),
            }
        )
    return items


def _parse_news_items(payload: str, query: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    current: dict[str, str] | None = None

    for raw in payload.splitlines():
        line = raw.strip()
        if not line:
            continue

        m_title = re.match(r"^\d+\.\s+(.*)$", line)
        if m_title:
            if current and current.get("title"):
                items.append(current)
            current = {
                "title": m_title.group(1).strip(),
                "source": "",
                "summary": "",
                "url": "",
                "query": query,
                "channel": _query_channel(query),
            }
            continue

        if current is None:
            continue

        lower = line.lower()
        if lower.startswith("source:") or lower.startswith("source：") or lower.startswith("来源:") or lower.startswith("来源："):
            current["source"] = _extract_field_value(line)
        elif lower.startswith("summary:") or lower.startswith("summary：") or lower.startswith("摘要:") or lower.startswith("摘要："):
            current["summary"] = _extract_field_value(line)
        elif lower.startswith("link:") or lower.startswith("link：") or lower.startswith("url:") or lower.startswith("url：") or lower.startswith("链接:") or lower.startswith("链接："):
            current["url"] = _extract_field_value(line)
        elif lower.startswith("risk:") or lower.startswith("sentiment:"):
            current["summary"] = (current.get("summary", "") + " " + line).strip()
        elif len(line) >= 12 and not current.get("summary"):
            # Graceful fallback for weak crawler format: keep first meaningful line as summary.
            current["summary"] = line[:220]
            current["url"] = current.get("url") or _extract_url_from_text(line)

    if current and current.get("title"):
        items.append(current)

    if not items:
        items = _bootstrap_items_from_payload(payload, query)
    return items


def _rank_news_items(items: list[dict[str, str]], baseline_date: str | None = None) -> list[dict[str, str]]:
    scored: list[dict[str, str]] = []
    seen_url: set[str] = set()
    seen_titles: list[str] = []
    valid_seed_items = [i for i in items if not _is_placeholder_news_item(i)]
    signatures = [_title_signature(f"{i.get('title', '')} {i.get('summary', '')}") for i in valid_seed_items]

    for item in items:
        if _is_placeholder_news_item(item):
            continue
        title = item.get("title", "")
        normalized_url = _normalize_url(item.get("url", ""))

        if normalized_url and normalized_url in seen_url:
            continue
        if any(_is_title_near_duplicate(title, old_title) for old_title in seen_titles):
            continue

        if normalized_url:
            seen_url.add(normalized_url)
        if title:
            seen_titles.append(title)

        text = f"{item.get('title', '')} {item.get('summary', '')}"
        score = _event_weight(text)

        if item.get("channel") == "announcement":
            score += 2

        event_date = _extract_date(text)
        score += _time_decay_score(event_date, baseline_date)
        sig = _title_signature(f"{item.get('title', '')} {item.get('summary', '')}")
        corroboration_count = sum(1 for candidate in signatures if candidate and sig and SequenceMatcher(None, sig, candidate).ratio() >= 0.86)
        corroboration_count = max(1, corroboration_count)

        tier = _source_tier(item.get("source", ""), text)
        if tier == "tier1":
            score += 2
        elif tier == "tier2":
            score += 1
        else:
            score -= 1

        item["event_score"] = str(score)
        item["event_date"] = event_date
        item["direction"] = _infer_direction(text)
        item["source_tier"] = tier
        item["event_type"] = _event_type(text)
        item["impact_horizon"] = _impact_horizon(event_date, baseline_date)
        item["affected_dimension"] = _affected_dimension(text)
        item["corroboration_count"] = str(corroboration_count)
        item = _apply_factcheck(item)
        scored.append(item)

    scored.sort(key=lambda x: int(x.get("event_score", "0")), reverse=True)
    return scored


def _format_ranked_news(ranked: list[dict[str, str]], baseline_date: str | None = None, fallback_note: str = "") -> str:
    if not ranked:
        note = "- No valid news items found from crawler output."
        if fallback_note:
            note += f"\n- {fallback_note}"
        return f"### News Top Items\n{note}\n"

    lines = ["### News Top Items"]
    filtered = []
    stale_filtered_count = 0
    for item in ranked:
        if _is_placeholder_news_item(item):
            continue
        has_minimum_fields = bool(item.get("title")) and (
            bool(item.get("summary")) or bool(item.get("url")) or bool(item.get("event_date"))
        )
        if not has_minimum_fields:
            continue
        if item.get("event_date") and _is_stale_for_top(item.get("event_date", ""), baseline_date):
            stale_filtered_count += 1
            continue
        filtered.append(item)

    raw_count = len(ranked)
    valid_count = len(filtered)
    high_tier_count = sum(1 for item in filtered if item.get("source_tier") == "tier1")
    high_tier_ratio = (high_tier_count / valid_count) if valid_count else 0.0
    lines.append(
        f"- Stats: raw={raw_count}, valid={valid_count}, high_credibility_ratio={high_tier_ratio:.2f}, stale_filtered={stale_filtered_count}"
    )

    top = (filtered or ranked)[:5]
    for idx, item in enumerate(top, start=1):
        lines.append(f"{idx}. {item.get('title', 'Unknown title')}")
        lines.append(f"   Date: {item.get('event_date', 'unknown')}")
        channel_label = "announcement" if item.get("channel") == "announcement" else "news"
        lines.append(f"   Channel: {channel_label}")
        lines.append(f"   Source: {item.get('source', 'unknown')}")
        lines.append(f"   SourceTier: {item.get('source_tier', 'tier3')}")
        lines.append(f"   Direction: {item.get('direction', 'neutral')}")
        lines.append(f"   EventScore: {item.get('event_score', '0')}")
        lines.append(
            f"   FactCheck: {item.get('fact_check_label', '❓ unverified')}, "
            f"score={item.get('fact_check_score', '0')}, corroboration={item.get('corroboration_count', '1')}"
        )
        lines.append(f"   FactBasis: {item.get('fact_check_basis', 'source=tier3, cross_source_hits=1, has_link=no')}")
        sentiment_score = item.get("sentiment_score")
        risk_score = item.get("risk_score")
        if sentiment_score is not None or risk_score is not None:
            lines.append(
                f"   ModelScore: sentiment={sentiment_score if sentiment_score is not None else 'NA'}, "
                f"risk={risk_score if risk_score is not None else 'NA'}"
            )
        lines.append(
            f"   Event: type={item.get('event_type', 'general_news')}, horizon={item.get('impact_horizon', 'unknown')}, affected={item.get('affected_dimension', 'sentiment')}"
        )
        summary = item.get("summary", "")
        if summary:
            lines.append(f"   Summary: {summary[:220]}")
        if item.get("url"):
            lines.append(f"   Link: {item['url']}")

    return "\n".join(lines)


def _annotate_news_with_lora_scores(items: list[dict[str, str]], stock_code: str) -> list[dict[str, str]]:
    scorer = get_local_lora_scorer()
    if not scorer:
        return items

    enriched: list[dict[str, str]] = []
    for item in items:
        if _is_placeholder_news_item(item):
            enriched.append(item)
            continue
        text = f"{item.get('title', '')}. {item.get('summary', '')}".strip()
        score = scorer.score_news(text=text, stock_symbol=stock_code or "STOCK")
        if score:
            item["sentiment_score"] = score.get("sentiment")
            item["risk_score"] = score.get("risk")
        enriched.append(item)
    return enriched


async def _invoke_tool_by_name(tools, name: str, params: dict[str, Any]) -> str:
    for t in tools:
        if getattr(t, "name", None) == name:
            try:
                result = await t.ainvoke(params)
                return str(result)
            except Exception as e:  # noqa: BLE001
                return f"Error calling {name}: {e}"
    return f"Tool not found: {name}"


async def _collect_ranked_news(tools, company_name: str, stock_code: str, baseline_date: str | None = None) -> tuple[list[dict[str, str]], str]:
    announcement_queries = [
        f"{company_name} {stock_code} 公告".strip(),
        f"{company_name} {stock_code} 财报".strip(),
        f"{company_name} {stock_code} 业绩".strip(),
        f"{company_name} {stock_code} 监管".strip(),
        f"{company_name} {stock_code} 回购".strip(),
    ]
    news_queries = [
        f"{company_name} {stock_code} 新闻".strip(),
        f"{company_name} 2026 新闻".strip(),
        f"{company_name} 行业 新闻".strip(),
    ]
    queries = announcement_queries + news_queries

    tasks = [_invoke_tool_by_name(tools, "crawl_news", {"query": query, "top_k": 8}) for query in queries]
    payloads = await asyncio.gather(*tasks)

    all_items: list[dict[str, str]] = []
    weak_payload_count = 0
    for query, payload in zip(queries, payloads):
        if _is_weak_news_payload(payload):
            weak_payload_count += 1
        # Always attempt parsing even for weak payloads so fallback bootstrap can extract
        # at least minimal candidate items for downstream scoring.
        all_items.extend(_parse_news_items(payload, query))

    ranked = _rank_news_items(all_items, baseline_date=baseline_date)
    ranked = await _enrich_news_with_factcheck_tool(
        tools,
        ranked,
        company_name=company_name,
        stock_code=stock_code,
        top_n=8,
    )
    ranked = _annotate_news_with_lora_scores(ranked, stock_code=stock_code)

    fallback_note = ""
    if weak_payload_count == len(queries):
        fallback_note = "All crawler queries were weak; result quality may be low."
    return ranked, fallback_note


async def _build_news_fallback(tools, company_name: str, stock_code: str, baseline_date: str | None = None) -> str:
    latest_trading_date = await _invoke_tool_by_name(tools, "get_latest_trading_date", {})
    timeframe = await _invoke_tool_by_name(tools, "get_market_analysis_timeframe", {})
    ranked, fallback_note = await _collect_ranked_news(
        tools,
        company_name=company_name,
        stock_code=stock_code,
        baseline_date=baseline_date,
    )

    news_section = _format_ranked_news(ranked, baseline_date=baseline_date, fallback_note=fallback_note)

    return (
        f"## News Fallback Snapshot ({stock_code})\n\n"
        "- Note: ReAct step budget was insufficient; this fallback uses direct tool pulls.\n\n"
        f"### Latest Trading Date\n{latest_trading_date}\n\n"
        f"### Market Timeframe\n{timeframe}\n\n"
        f"{news_section}\n"
    )


async def news_agent(state: AgentState) -> AgentState:
    logger.info(f"{WAIT_ICON} NewsAgent: Starting news analysis using ReAct framework.")
    execution_logger = get_execution_logger()
    agent_name = "news_agent"

    current_data: Dict[str, Any] = state.get("data", {})
    current_messages = state.get("messages", [])
    current_metadata = state.get("metadata", {})
    user_query = current_data.get("query")

    execution_logger.log_agent_start(agent_name, {"user_query": user_query, "stock_code": current_data.get("stock_code")})
    if not user_query:
        err = "User query is missing."
        current_data["news_analysis_error"] = err
        execution_logger.log_agent_complete(agent_name, current_data, 0, False, err)
        return {"data": current_data, "messages": current_messages, "metadata": current_metadata}

    start = time.time()
    try:
        api_key = os.getenv("OPENAI_COMPATIBLE_API_KEY")
        base_url = os.getenv("OPENAI_COMPATIBLE_BASE_URL")
        model_name = os.getenv("OPENAI_COMPATIBLE_MODEL")
        recursion_limit = int(os.getenv("NEWS_REACT_RECURSION_LIMIT", os.getenv("REACT_RECURSION_LIMIT", "6")))
        retry_increment = int(os.getenv("NEWS_REACT_RETRY_INCREMENT", "4"))

        if not all([api_key, base_url, model_name]):
            err = "Missing OpenAI environment variables."
            current_data["news_analysis_error"] = err
            execution_logger.log_agent_complete(agent_name, current_data, time.time() - start, False, err)
            return {"data": current_data, "messages": current_messages, "metadata": current_metadata}

        llm = ChatOpenAI(model=model_name, api_key=api_key, base_url=base_url, temperature=0.3, max_tokens=6000)
        mcp_tools = await get_mcp_tools([
            "crawl_news",
            "web_search",
            "fact_check_news_claim",
            "get_latest_trading_date",
            "get_market_analysis_timeframe",
        ])
        if not mcp_tools:
            err = "No MCP tools available."
            current_data["news_analysis_error"] = err
            execution_logger.log_agent_complete(agent_name, current_data, time.time() - start, False, err)
            return {"data": current_data, "messages": current_messages, "metadata": current_metadata}

        agent = create_react_agent(llm, mcp_tools)
        stock_code = current_data.get("stock_code", "Unknown")
        company_name = current_data.get("company_name", "Unknown")
        current_time_info = current_data.get("current_time_info", "Unknown")

        prompt = load_agent_prompt(
            "news",
            company_name=company_name,
            stock_code=stock_code,
            current_time_info=current_time_info,
            current_date=current_data.get("current_date", "Unknown"),
        )

        used_fallback = False
        result = await agent.ainvoke({"messages": [HumanMessage(content=prompt)]}, config={"recursion_limit": recursion_limit})
        final_output = _extract_final_output(result)

        if _looks_incomplete(final_output):
            retry_limit = recursion_limit + retry_increment
            logger.warning(
                "NewsAgent incomplete output at recursion_limit=%s, retrying once at %s.",
                recursion_limit,
                retry_limit,
            )
            try:
                retry_result = await agent.ainvoke(
                    {"messages": [HumanMessage(content=prompt)]},
                    config={"recursion_limit": retry_limit},
                )
                final_output = _extract_final_output(retry_result)
            except GraphRecursionError:
                logger.warning(
                    "NewsAgent retry also hit recursion limit %s, will use fallback.",
                    retry_limit,
                )

        if _looks_incomplete(final_output):
            logger.warning("NewsAgent fallback triggered due insufficient ReAct steps.")
            final_output = await _build_news_fallback(
                mcp_tools,
                company_name,
                stock_code,
                baseline_date=current_data.get("current_date"),
            )
            used_fallback = True

        if _is_weak_news_payload(final_output):
            logger.warning("NewsAgent output looks weak, forcing fallback enrichment.")
            final_output = await _build_news_fallback(
                mcp_tools,
                company_name,
                stock_code,
                baseline_date=current_data.get("current_date"),
            )
            used_fallback = True
        else:
            ranked, fallback_note = await _collect_ranked_news(
                mcp_tools,
                company_name=company_name,
                stock_code=stock_code,
                baseline_date=current_data.get("current_date"),
            )
            scored_news_panel = _format_ranked_news(
                ranked,
                baseline_date=current_data.get("current_date"),
                fallback_note=fallback_note,
            )
            final_output = (
                f"{final_output}\n\n"
                "## Structured News Scoring Panel\n"
                f"{scored_news_panel}"
            )

        elapsed = time.time() - start
        current_data["news_analysis"] = final_output
        upsert_structured_analysis(
            current_data,
            agent_name=agent_name,
            text=final_output,
            confidence="low" if used_fallback else "medium",
            data_gaps=(["Fallback enrichment used for news quality"] if used_fallback else []),
        )
        current_metadata["news_agent_executed"] = True
        current_metadata["news_agent_execution_time"] = f"{elapsed:.2f} seconds"
        updated_messages = current_messages + [{"role": "assistant", "content": "News analysis completed"}]

        execution_logger.log_llm_interaction(
            agent_name=agent_name,
            interaction_type="react_agent",
            input_messages=[{"role": "user", "content": prompt}],
            output_content=final_output,
            model_config={"model": model_name, "temperature": 0.3, "max_tokens": 6000, "api_base": base_url},
            execution_time=elapsed,
        )
        execution_logger.log_agent_complete(agent_name, {"news_analysis_length": len(final_output)}, elapsed, True)
        logger.info(f"{SUCCESS_ICON} NewsAgent: Completed.")
        return {"data": current_data, "messages": updated_messages, "metadata": current_metadata}
    except Exception as e:
        err = f"Error in MCP or agent execution: {e}"
        logger.error(f"{ERROR_ICON} NewsAgent: {err}", exc_info=True)
        current_data["news_analysis_error"] = err
        current_data["news_analysis"] = f"News analysis failed: {e}"
        current_metadata["news_agent_error"] = str(e)
        execution_logger.log_agent_complete(agent_name, current_data, time.time() - start, False, str(e))
        return {"data": current_data, "messages": current_messages, "metadata": current_metadata}
