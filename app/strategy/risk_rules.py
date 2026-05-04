from __future__ import annotations

from typing import Any, Iterable

from app.strategy.models import RiskRuleResult


def _to_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()


def _get_attr(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _normalize_stock_code(code: Any) -> str:
    text = _to_str(code).lower()
    if not text:
        return ""
    if text.startswith("sh.") or text.startswith("sz."):
        text = text[3:]
    return text


def _parse_code_set(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, (list, tuple, set)):
        items: Iterable[Any] = value
    else:
        raw = _to_str(value)
        if not raw:
            return set()
        items = raw.replace(";", ",").split(",")
    result: set[str] = set()
    for item in items:
        normalized = _normalize_stock_code(item)
        if normalized:
            result.add(normalized)
    return result


def _parse_text_set(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, (list, tuple, set)):
        items: Iterable[Any] = value
    else:
        raw = _to_str(value)
        if not raw:
            return set()
        items = raw.replace(";", ",").split(",")
    result: set[str] = set()
    for item in items:
        text = _to_str(item).lower()
        if text:
            result.add(text)
    return result


def _get_intent(task: Any) -> str:
    intent = _to_str(_get_attr(task, "intent_type", "诊股"))
    if "加仓" in intent:
        return "加仓"
    if "减仓" in intent or "卖" in intent:
        return "减仓"
    if "买" in intent or "建仓" in intent:
        return "买入"
    if "观察" in intent:
        return "观察"
    if "诊股" in intent:
        return "诊股"
    return intent or "诊股"


def _get_current_stock_position(holdings: list[Any], stock_code: str) -> float:
    target = _normalize_stock_code(stock_code)
    if not target:
        return 0.0
    total = 0.0
    for holding in holdings or []:
        code = _normalize_stock_code(_get_attr(holding, "stock_code", ""))
        if code != target:
            continue
        total += _to_float(_get_attr(holding, "asset_position_pct", 0.0), 0.0)
    return max(0.0, total)


def _get_industry_position(holdings: list[Any], industry: str) -> float:
    target = _to_str(industry).lower()
    if not target:
        return 0.0
    total = 0.0
    for holding in holdings or []:
        current = _to_str(_get_attr(holding, "industry", "")).lower()
        if current != target:
            continue
        total += _to_float(_get_attr(holding, "asset_position_pct", 0.0), 0.0)
    return max(0.0, total)


def _task_hit_forbidden(task: Any, target_stock_code: str, target_industry: str | None, forbidden: set[str]) -> bool:
    if not forbidden:
        return False
    query = _to_str(_get_attr(task, "user_query", "")).lower()
    stock_name = _to_str(_get_attr(task, "stock_name", "")).lower()
    target_code = _normalize_stock_code(target_stock_code)
    industry = _to_str(target_industry).lower()
    combined = " ".join([query, stock_name, target_code, industry]).strip()
    if not combined:
        return False
    for keyword in forbidden:
        if keyword and keyword in combined:
            return True
    return False


def check_hard_risk_rules(
    profile: Any,
    snapshot: Any,
    holdings: list[Any],
    task: Any,
    target_stock_code: str,
    target_industry: str | None = None,
) -> RiskRuleResult:
    intent = _get_intent(task)
    buy_like = intent in {"买入", "加仓"}

    blacklist = _parse_code_set(_get_attr(profile, "blacklist_stocks", []))
    forbidden = _parse_text_set(_get_attr(profile, "forbidden_categories", []))

    total_position_pct = max(0.0, _to_float(_get_attr(snapshot, "total_position_pct", 0.0), 0.0))
    total_limit = _to_float(_get_attr(profile, "total_position_limit_pct", 0.80), 0.80)
    if total_limit <= 0:
        total_limit = 0.80

    single_limit = _to_float(_get_attr(profile, "single_stock_position_limit_pct", 0.10), 0.10)
    if single_limit <= 0:
        single_limit = 0.10

    industry_limit = _to_float(_get_attr(profile, "industry_concentration_limit_pct", 0.30), 0.30)
    if industry_limit <= 0:
        industry_limit = 0.30

    normalized_code = _normalize_stock_code(target_stock_code)
    current_stock_position_pct = _get_current_stock_position(holdings, normalized_code)

    if normalized_code and normalized_code in blacklist:
        return RiskRuleResult(
            blocked=True,
            action="不操作",
            suitability="不适合",
            reason_codes=["BLACKLISTED_STOCK"],
            risk_codes=["HIGH_COMPLIANCE_RISK"],
            confidence_level="高",
            message="目标股票命中黑名单，禁止参与。",
        )

    if _task_hit_forbidden(task, normalized_code, target_industry, forbidden):
        return RiskRuleResult(
            blocked=True,
            action="不操作",
            suitability="不适合",
            reason_codes=["FORBIDDEN_CATEGORY_HIT"],
            risk_codes=["COMPLIANCE_RESTRICTION"],
            confidence_level="高",
            message="目标股票或任务信息命中禁止品类。",
        )

    if buy_like and total_position_pct >= total_limit:
        return RiskRuleResult(
            blocked=True,
            action="观察",
            suitability="仓位受限",
            reason_codes=["TOTAL_POSITION_LIMIT_REACHED"],
            risk_codes=["PORTFOLIO_LIMIT_RISK"],
            confidence_level="高",
            message="当前总仓位已达上限，禁止新增买入/加仓。",
        )

    if buy_like and current_stock_position_pct >= single_limit:
        if current_stock_position_pct > single_limit * 1.2:
            return RiskRuleResult(
                blocked=True,
                action="分批减仓",
                suitability="仓位偏高",
                reason_codes=["SINGLE_STOCK_POSITION_SEVERELY_EXCEEDED"],
                risk_codes=["CONCENTRATION_RISK"],
                confidence_level="高",
                message="单股仓位严重超限，优先建议分批减仓。",
            )
        return RiskRuleResult(
            blocked=True,
            action="观察",
            suitability="仓位受限",
            reason_codes=["SINGLE_STOCK_POSITION_LIMIT_REACHED"],
            risk_codes=["CONCENTRATION_RISK"],
            confidence_level="高",
            message="单股仓位已达上限，暂不建议继续加仓。",
        )

    current_industry_position_pct = _get_industry_position(holdings, target_industry or "")
    if buy_like and target_industry and current_industry_position_pct >= industry_limit:
        return RiskRuleResult(
            blocked=True,
            action="观察",
            suitability="仓位受限",
            reason_codes=["INDUSTRY_CONCENTRATION_LIMIT_REACHED"],
            risk_codes=["INDUSTRY_CONCENTRATION_RISK"],
            confidence_level="高",
            message="目标行业仓位已达上限，暂不建议新增同行业仓位。",
        )

    return RiskRuleResult(
        blocked=False,
        action="观察",
        suitability="可评估",
        reason_codes=["RISK_RULES_PASSED"],
        risk_codes=[],
        confidence_level="中",
        message="未命中硬风控阻断规则。",
    )
