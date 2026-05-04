from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.config import settings
from app.schemas.task_models import AnalysisTask, StrategyAdvice
from app.schemas.user_context import AccountSnapshot, Holding, UserProfile

logger = logging.getLogger(__name__)

BASE_URL = "https://open.feishu.cn/open-apis"

DEFAULT_TABLE_NAME_MAP = {
    "user_profile": "用户画像表",
    "account_snapshot": "账户快照表",
    "holdings": "持仓明细表",
    "analysis_tasks": "分析任务表",
    "strategy_advice": "策略建议表",
}


class FeishuAPIError(RuntimeError):
    pass


class FeishuAuthClient:
    def __init__(self, app_id: str, app_secret: str) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self._token: str = ""
        self._token_expire_at: float = 0.0

    def get_tenant_access_token(self) -> str:
        now = time.time()
        if self._token and now < self._token_expire_at - 60:
            return self._token

        payload = {"app_id": self.app_id, "app_secret": self.app_secret}
        data = self._request_json("POST", "/auth/v3/tenant_access_token/internal", payload=payload, with_auth=False)
        token = data.get("tenant_access_token")
        expire = data.get("expire", 7200)
        if not token:
            raise FeishuAPIError("Failed to acquire tenant access token")
        self._token = token
        self._token_expire_at = now + int(expire)
        return token

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        payload: Optional[Dict[str, Any]] = None,
        query: Optional[Dict[str, Any]] = None,
        with_auth: bool = True,
    ) -> Dict[str, Any]:
        query_str = ""
        if query:
            query_str = "?" + urllib.parse.urlencode(query)
        url = f"{BASE_URL}{path}{query_str}"

        body = None
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if with_auth:
            headers["Authorization"] = f"Bearer {self.get_tenant_access_token()}"

        request = urllib.request.Request(url, method=method.upper(), headers=headers, data=body)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read().decode("utf-8")
                result = json.loads(raw)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise FeishuAPIError(f"Feishu HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise FeishuAPIError(f"Feishu network error: {exc}") from exc

        if result.get("code", -1) != 0:
            raise FeishuAPIError(f"Feishu API error: code={result.get('code')} msg={result.get('msg')}")
        # Some API responses return data wrapped in a "data" key,
        # others (e.g. tenant_access_token) return it at the top level.
        return result.get("data", result)


class FeishuBitableClient:
    def __init__(self) -> None:
        if not settings.feishu_app_id or not settings.feishu_app_secret or not settings.feishu_bitable_app_token:
            raise FeishuAPIError("Missing FEISHU_APP_ID/FEISHU_APP_SECRET/FEISHU_BITABLE_APP_TOKEN")
        self.auth = FeishuAuthClient(settings.feishu_app_id, settings.feishu_app_secret)
        self.app_token = settings.feishu_bitable_app_token
        self._table_id_cache: Dict[str, str] = {}

    @staticmethod
    def _to_float(value: Any, default: float = 0.0) -> float:
        if value is None:
            return default
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _to_list(value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [str(v).strip() for v in value if str(v).strip()]
        text = str(value).strip()
        if not text:
            return []
        return [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]

    @staticmethod
    def _bool(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if value is None:
            return False
        return str(value).strip().lower() in {"1", "true", "yes", "on", "是"}

    @staticmethod
    def _to_ms(timestamp: datetime | None = None) -> int:
        dt = timestamp or datetime.utcnow()
        return int(dt.timestamp() * 1000)

    def _list_tables(self) -> List[Dict[str, Any]]:
        data = self.auth._request_json("GET", f"/bitable/v1/apps/{self.app_token}/tables", query={"page_size": 100})
        return data.get("items", [])

    def _resolve_table_id(self, table_key: str) -> str:
        if table_key in self._table_id_cache:
            return self._table_id_cache[table_key]

        env_map = {
            "user_profile": settings.feishu_table_user_profile,
            "account_snapshot": settings.feishu_table_account_snapshot,
            "holdings": settings.feishu_table_holdings,
            "analysis_tasks": settings.feishu_table_analysis_tasks,
            "strategy_advice": settings.feishu_table_strategy_advice,
        }
        if env_map.get(table_key):
            self._table_id_cache[table_key] = env_map[table_key]
            return env_map[table_key]

        name = DEFAULT_TABLE_NAME_MAP[table_key]
        for table in self._list_tables():
            if table.get("name") == name:
                table_id = table.get("table_id", "")
                if table_id:
                    self._table_id_cache[table_key] = table_id
                    return table_id
        raise FeishuAPIError(f"Cannot resolve table id for {table_key} ({name})")

    def _list_records_raw(self, table_key: str, page_size: int = 500) -> List[Dict[str, Any]]:
        table_id = self._resolve_table_id(table_key)
        items: List[Dict[str, Any]] = []
        page_token = ""
        while True:
            query: Dict[str, Any] = {"page_size": page_size}
            if page_token:
                query["page_token"] = page_token
            data = self.auth._request_json(
                "GET", f"/bitable/v1/apps/{self.app_token}/tables/{table_id}/records", query=query
            )
            current = data.get("items", [])
            items.extend(current)
            if not data.get("has_more"):
                break
            page_token = data.get("page_token", "")
            if not page_token:
                break
        return items

    def _create_record(self, table_key: str, fields: Dict[str, Any]) -> str:
        table_id = self._resolve_table_id(table_key)
        payload = {"fields": fields}
        data = self.auth._request_json(
            "POST", f"/bitable/v1/apps/{self.app_token}/tables/{table_id}/records", payload=payload
        )
        record = data.get("record", {})
        return record.get("record_id", "")

    def _update_record_by_record_id(self, table_key: str, record_id: str, fields: Dict[str, Any]) -> None:
        table_id = self._resolve_table_id(table_key)
        payload = {"fields": fields}
        self.auth._request_json(
            "PUT",
            f"/bitable/v1/apps/{self.app_token}/tables/{table_id}/records/{record_id}",
            payload=payload,
        )

    def _find_record_by_field(self, table_key: str, field_name: str, field_value: str) -> Optional[Dict[str, Any]]:
        for record in self._list_records_raw(table_key):
            fields = record.get("fields", {}) or {}
            if str(fields.get(field_name, "")).strip() == field_value:
                return record
        return None

    def get_user_profile_by_open_id(self, feishu_open_id: str) -> Optional[UserProfile]:
        records = self._list_records_raw("user_profile")
        for record in records:
            fields = record.get("fields", {}) or {}
            if str(fields.get("feishu_open_id", "")).strip() != feishu_open_id:
                continue
            return UserProfile(
                user_id=str(fields.get("user_id", "")).strip(),
                feishu_open_id=str(fields.get("feishu_open_id", "")).strip(),
                nickname=str(fields.get("nickname", "")).strip(),
                risk_profile=str(fields.get("risk_profile", "")).strip(),
                investment_horizon=str(fields.get("investment_horizon", "")).strip(),
                max_drawdown_pct=self._to_float(fields.get("max_drawdown_pct")),
                single_stock_position_limit_pct=self._to_float(fields.get("single_stock_position_limit_pct")),
                total_position_limit_pct=self._to_float(fields.get("total_position_limit_pct")),
                industry_concentration_limit_pct=self._to_float(fields.get("industry_concentration_limit_pct")),
                max_single_trade_amount=self._to_float(fields.get("max_single_trade_amount")),
                allow_chasing=self._bool(fields.get("allow_chasing")),
                allow_bottom_fishing=self._bool(fields.get("allow_bottom_fishing")),
                allow_high_volatility=self._bool(fields.get("allow_high_volatility")),
                forbidden_categories=self._to_list(fields.get("forbidden_categories")),
                blacklist_stocks=self._to_list(fields.get("blacklist_stocks")),
                whitelist_stocks=self._to_list(fields.get("whitelist_stocks")),
            )
        return None

    def list_user_profiles(self) -> List[UserProfile]:
        """List all user profiles from the Bitable."""
        records = self._list_records_raw("user_profile")
        result: List[UserProfile] = []
        for record in records:
            fields = record.get("fields", {}) or {}
            result.append(UserProfile(
                user_id=str(fields.get("user_id", "")).strip(),
                feishu_open_id=str(fields.get("feishu_open_id", "")).strip(),
                nickname=str(fields.get("nickname", "")).strip(),
                risk_profile=str(fields.get("risk_profile", "")).strip(),
                investment_horizon=str(fields.get("investment_horizon", "")).strip(),
                max_drawdown_pct=self._to_float(fields.get("max_drawdown_pct")),
                single_stock_position_limit_pct=self._to_float(fields.get("single_stock_position_limit_pct")),
                total_position_limit_pct=self._to_float(fields.get("total_position_limit_pct")),
                industry_concentration_limit_pct=self._to_float(fields.get("industry_concentration_limit_pct")),
                max_single_trade_amount=self._to_float(fields.get("max_single_trade_amount")),
                allow_chasing=self._bool(fields.get("allow_chasing")),
                allow_bottom_fishing=self._bool(fields.get("allow_bottom_fishing")),
                allow_high_volatility=self._bool(fields.get("allow_high_volatility")),
                forbidden_categories=self._to_list(fields.get("forbidden_categories")),
                blacklist_stocks=self._to_list(fields.get("blacklist_stocks")),
                whitelist_stocks=self._to_list(fields.get("whitelist_stocks")),
            ))
        return result

    def get_latest_account_snapshot(self, user_id: str) -> Optional[AccountSnapshot]:
        records = self._list_records_raw("account_snapshot")
        candidates = []
        for record in records:
            fields = record.get("fields", {}) or {}
            if str(fields.get("user_id", "")).strip() != user_id:
                continue
            candidates.append(fields)

        if not candidates:
            return None

        candidates.sort(key=lambda row: self._to_float(row.get("snapshot_date"), 0.0), reverse=True)
        latest = candidates[0]
        return AccountSnapshot(
            snapshot_id=str(latest.get("snapshot_id", "")).strip(),
            user_id=str(latest.get("user_id", "")).strip(),
            snapshot_date=str(latest.get("snapshot_date", "")).strip(),
            total_assets=self._to_float(latest.get("total_assets")),
            available_cash=self._to_float(latest.get("available_cash")),
            stock_market_value=self._to_float(latest.get("stock_market_value")),
            total_position_pct=self._to_float(latest.get("total_position_pct")),
            can_open_new_position=(None if latest.get("can_open_new_position") is None else self._bool(latest.get("can_open_new_position"))),
        )

    def get_holdings_by_snapshot(self, snapshot_id: str) -> List[Holding]:
        records = self._list_records_raw("holdings")
        result: List[Holding] = []
        for record in records:
            fields = record.get("fields", {}) or {}
            if str(fields.get("snapshot_id", "")).strip() != snapshot_id:
                continue
            result.append(
                Holding(
                    holding_id=str(fields.get("holding_id", "")).strip(),
                    user_id=str(fields.get("user_id", "")).strip(),
                    snapshot_id=str(fields.get("snapshot_id", "")).strip(),
                    stock_code=str(fields.get("stock_code", "")).strip(),
                    stock_name=str(fields.get("stock_name", "")).strip(),
                    quantity=self._to_float(fields.get("quantity")),
                    cost_price=self._to_float(fields.get("cost_price")),
                    market_value=self._to_float(fields.get("market_value")),
                    asset_position_pct=self._to_float(fields.get("asset_position_pct")),
                    industry=str(fields.get("industry", "")).strip(),
                )
            )
        return result

    def create_analysis_task(self, task: AnalysisTask) -> str:
        fields = {
            "task_id": task.task_id,
            "user_id": task.user_id,
            "request_time": self._to_ms(task.request_time),
            "stock_code": task.stock_code,
            "stock_name": task.stock_name,
            "user_query": task.user_query,
            "intent_type": task.intent_type,
            "related_snapshot_id": task.related_snapshot_id,
            "status": task.status,
            "analysis_mode": task.analysis_mode,
            "feishu_chat_id": task.feishu_chat_id,
            "feishu_message_id": task.feishu_message_id,
            "created_by": "用户触发",
        }
        return self._create_record("analysis_tasks", fields)

    def update_analysis_task_status(
        self,
        task_id: str,
        *,
        status: str,
        result_summary: str = "",
        error_message: str = "",
        execution_time_sec: Optional[float] = None,
    ) -> None:
        record = self._find_record_by_field("analysis_tasks", "task_id", task_id)
        if not record:
            logger.warning("analysis task not found when updating status: %s", task_id)
            return
        fields: Dict[str, Any] = {"status": status}
        if result_summary:
            fields["result_summary"] = result_summary[:5000]
        if error_message:
            fields["error_message"] = error_message[:5000]
        if execution_time_sec is not None:
            fields["execution_time_sec"] = execution_time_sec
        self._update_record_by_record_id("analysis_tasks", record.get("record_id", ""), fields)

    def save_strategy_advice(self, advice: StrategyAdvice) -> str:
        fields = {
            "advice_id": advice.advice_id,
            "task_id": advice.task_id,
            "user_id": advice.user_id,
            "stock_code": advice.stock_code,
            "stock_name": advice.stock_name,
            "advice_time": self._to_ms(advice.advice_time),
            "suitability": advice.suitability,
            "action": advice.action,
            "suggested_position_pct": advice.suggested_position_pct,
            "suggested_amount": advice.suggested_amount,
            "execution_style": advice.execution_style,
            "core_reason_1": advice.core_reasons[0] if len(advice.core_reasons) > 0 else "",
            "core_reason_2": advice.core_reasons[1] if len(advice.core_reasons) > 1 else "",
            "core_reason_3": advice.core_reasons[2] if len(advice.core_reasons) > 2 else "",
            "key_risk_1": advice.key_risks[0] if len(advice.key_risks) > 0 else "",
            "key_risk_2": advice.key_risks[1] if len(advice.key_risks) > 1 else "",
            "add_position_condition": advice.add_position_condition,
            "reduce_position_condition": advice.reduce_position_condition,
            "full_report": advice.full_report[:15000],
            "confidence_level": advice.confidence_level,
            "advice_status": advice.advice_status,
        }
        return self._create_record("strategy_advice", fields)
