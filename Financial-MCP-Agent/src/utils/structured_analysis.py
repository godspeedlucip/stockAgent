"""Utilities for structured intermediate analysis and conflict coordination."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List


AGENT_DIMENSIONS = {
    "fundamental_agent": "fundamental",
    "technical_agent": "technical",
    "value_agent": "valuation",
    "news_agent": "news",
}


def build_structured_entry(
    *,
    agent_name: str,
    text: str,
    confidence: str = "medium",
    data_gaps: List[str] | None = None,
) -> Dict[str, Any]:
    """
    Build a minimal structured payload from plain analysis text.

    This keeps rollout low-risk: existing text output remains source of truth,
    while structured fields are available for downstream summary logic.
    """
    dimension = AGENT_DIMENSIONS.get(agent_name, agent_name.replace("_agent", ""))
    compact = (text or "").strip()
    snippet = compact[:320]
    facts = []
    if snippet:
        facts.append(snippet)

    judgment = "neutral"
    lowered = compact.lower()
    if any(k in lowered for k in ("看多", "乐观", "positive", "bull", "增持", "买入")):
        judgment = "bullish"
    elif any(k in lowered for k in ("看空", "悲观", "negative", "bear", "减持", "卖出")):
        judgment = "bearish"

    return {
        "dimension": dimension,
        "conclusion": snippet or "No conclusion generated.",
        "facts": facts,
        "judgments": [judgment],
        "evidence": [],
        "confidence": confidence,
        "data_gaps": data_gaps or [],
        "time_horizon": "unknown",
        "signals": [],
    }


def upsert_structured_analysis(
    data: Dict[str, Any],
    *,
    agent_name: str,
    text: str,
    confidence: str = "medium",
    data_gaps: List[str] | None = None,
) -> Dict[str, Any]:
    structured = data.get("structured_analysis")
    if not isinstance(structured, dict):
        structured = {}
        data["structured_analysis"] = structured
    structured[agent_name] = build_structured_entry(
        agent_name=agent_name,
        text=text,
        confidence=confidence,
        data_gaps=data_gaps,
    )
    return structured[agent_name]


def _classify_bias(text: str) -> str:
    lowered = (text or "").lower()
    bull_words = ("看多", "乐观", "positive", "bull", "买入", "增持", "向上")
    bear_words = ("看空", "悲观", "negative", "bear", "卖出", "减持", "下行")
    bull = sum(1 for w in bull_words if w in lowered)
    bear = sum(1 for w in bear_words if w in lowered)
    if bull > bear:
        return "bullish"
    if bear > bull:
        return "bearish"
    return "neutral"


def build_conflict_coordination(structured_analysis: Dict[str, Any]) -> Dict[str, Any]:
    """
    Deterministic conflict coordinator for SummaryAgent.
    """
    if not isinstance(structured_analysis, dict):
        return {"conflicts": [], "uncertainties": [], "investor_fit": "观望"}

    by_agent = {}
    for agent_name, payload in structured_analysis.items():
        text = ""
        if isinstance(payload, dict):
            text = str(payload.get("conclusion", "") or "")
        by_agent[agent_name] = _classify_bias(text)

    conflicts: List[Dict[str, str]] = []
    uncertainties: List[str] = []

    f = by_agent.get("fundamental_agent")
    t = by_agent.get("technical_agent")
    v = by_agent.get("value_agent")
    n = by_agent.get("news_agent")

    if f and t and f != "neutral" and t != "neutral" and f != t:
        conflicts.append(
            {
                "title": "基本面与技术面方向不一致",
                "scope": "长期 vs 短期",
                "detail": f"fundamental={f}, technical={t}",
            }
        )
    if v and n and v != "neutral" and n != "neutral" and v != n:
        conflicts.append(
            {
                "title": "估值与新闻情绪不一致",
                "scope": "估值锚定 vs 情绪驱动",
                "detail": f"valuation={v}, news={n}",
            }
        )

    for agent_name, payload in structured_analysis.items():
        if not isinstance(payload, dict):
            continue
        gaps = payload.get("data_gaps") or []
        if isinstance(gaps, list):
            for gap in gaps:
                if gap and str(gap) not in uncertainties:
                    uncertainties.append(str(gap))
        conf = str(payload.get("confidence", "medium")).lower()
        if conf in {"low", "unknown"}:
            uncertainties.append(f"{agent_name} 置信度较低")

    if conflicts:
        investor_fit = "短线/长线分离决策"
    elif n == "bullish" and f == "bullish":
        investor_fit = "中长线关注"
    elif t == "bullish":
        investor_fit = "偏交易型"
    else:
        investor_fit = "观望"

    return {
        "conflicts": conflicts,
        "uncertainties": sorted(set(uncertainties)),
        "investor_fit": investor_fit,
    }


def to_json_block(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)

