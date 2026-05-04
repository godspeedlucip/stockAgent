#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
在飞书多维表格（Bitable）中自动创建 5 张股票分析相关数据表。

用法：
1) 在当前目录创建 .env 文件
   - FEISHU_APP_ID
   - FEISHU_APP_SECRET
   - FEISHU_BITABLE_APP_TOKEN   (已有多维表格 App 的 app_token)

2) 执行
   python .\\create_feishu_tables.py

可选：
- FEISHU_CREATE_APP_IF_MISSING=1
- FEISHU_FOLDER_TOKEN=<云空间文件夹 token>
- FEISHU_NEW_APP_NAME=股票分析系统
  当未提供 FEISHU_BITABLE_APP_TOKEN 时，脚本会尝试在指定文件夹下创建一个新的 Bitable App。
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

BASE_URL = "https://open.feishu.cn/open-apis"


class FeishuAPIError(RuntimeError):
    pass


def load_dotenv(dotenv_path: str = ".env") -> None:
    if not os.path.exists(dotenv_path):
        return

    with open(dotenv_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue

            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()

            if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
                value = value[1:-1]

            # 保留已存在系统环境变量的优先级
            os.environ.setdefault(key, value)


class FeishuClient:
    def __init__(self, app_id: str, app_secret: str) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self.tenant_access_token = self._get_tenant_access_token()

    def _post_json(self, path: str, payload: Dict[str, Any], token_required: bool = True) -> Dict[str, Any]:
        url = f"{BASE_URL}{path}"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if token_required:
            headers["Authorization"] = f"Bearer {self.tenant_access_token}"
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        return self._send(req)

    def _get(self, path: str, query: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        q = ""
        if query:
            q = "?" + urllib.parse.urlencode(query)
        url = f"{BASE_URL}{path}{q}"
        headers = {"Authorization": f"Bearer {self.tenant_access_token}"}
        req = urllib.request.Request(url, headers=headers, method="GET")
        return self._send(req)

    def _send(self, req: urllib.request.Request) -> Dict[str, Any]:
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8")
                data = json.loads(body)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")
            raise FeishuAPIError(f"HTTP {e.code}: {detail}") from e
        except urllib.error.URLError as e:
            raise FeishuAPIError(f"网络错误: {e}") from e

        code = data.get("code", -1)
        if code != 0:
            raise FeishuAPIError(f"API错误 code={code}, msg={data.get('msg')}, raw={data}")
        return data

    def _get_tenant_access_token(self) -> str:
        resp = self._post_json(
            "/auth/v3/tenant_access_token/internal",
            {"app_id": self.app_id, "app_secret": self.app_secret},
            token_required=False,
        )
        token = resp.get("tenant_access_token")
        if not token:
            raise FeishuAPIError(f"tenant_access_token 获取失败: {resp}")
        return token

    def create_bitable_app(self, name: str, folder_token: str) -> str:
        resp = self._post_json(
            "/bitable/v1/apps",
            {"name": name, "folder_token": folder_token},
        )
        app = resp.get("data", {}).get("app", {})
        app_token = app.get("app_token")
        if not app_token:
            raise FeishuAPIError(f"创建多维表格 App 失败: {resp}")
        return app_token

    def list_tables(self, app_token: str) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        page_token = ""
        while True:
            q: Dict[str, Any] = {"page_size": 100}
            if page_token:
                q["page_token"] = page_token
            resp = self._get(f"/bitable/v1/apps/{app_token}/tables", q)
            data = resp.get("data", {})
            items.extend(data.get("items", []))
            if not data.get("has_more"):
                break
            page_token = data.get("page_token", "")
            if not page_token:
                break
        return items

    def create_table(self, app_token: str, name: str) -> str:
        resp = self._post_json(
            f"/bitable/v1/apps/{app_token}/tables",
            {"table": {"name": name}},
        )
        table_id = resp.get("data", {}).get("table_id")
        if not table_id:
            raise FeishuAPIError(f"创建数据表失败: {resp}")
        return table_id

    def list_fields(self, app_token: str, table_id: str) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        page_token = ""
        while True:
            q: Dict[str, Any] = {"page_size": 200}
            if page_token:
                q["page_token"] = page_token
            resp = self._get(f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields", q)
            data = resp.get("data", {})
            items.extend(data.get("items", []))
            if not data.get("has_more"):
                break
            page_token = data.get("page_token", "")
            if not page_token:
                break
        return items

    def create_field(self, app_token: str, table_id: str, field: Dict[str, Any]) -> Dict[str, Any]:
        payload = {
            "field_name": field["field_name"],
            "type": field["type"],
        }
        if "property" in field and field["property"]:
            payload["property"] = field["property"]

        resp = self._post_json(
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
            payload,
        )
        return resp.get("data", {}).get("field", {})

    def list_records(self, app_token: str, table_id: str) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        page_token = ""
        while True:
            q: Dict[str, Any] = {"page_size": 500}
            if page_token:
                q["page_token"] = page_token
            resp = self._get(f"/bitable/v1/apps/{app_token}/tables/{table_id}/records", q)
            data = resp.get("data", {})
            items.extend(data.get("items", []))
            if not data.get("has_more"):
                break
            page_token = data.get("page_token", "")
            if not page_token:
                break
        return items

    def create_record(self, app_token: str, table_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        resp = self._post_json(
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records",
            {"fields": fields},
        )
        return resp.get("data", {}).get("record", {})


# Feishu Bitable 常见字段类型：
# 1=文本, 2=数字, 3=单选, 4=多选, 5=日期时间, 7=复选框

SCHEMAS: List[Dict[str, Any]] = [
    {
        "table_name": "用户画像表",
        "fields": [
            {"field_name": "user_id", "type": 1},
            {"field_name": "feishu_open_id", "type": 1},
            {"field_name": "nickname", "type": 1},
            {"field_name": "risk_profile", "type": 3, "property": {"options": [{"name": "保守"}, {"name": "平衡"}, {"name": "激进"}]}},
            {"field_name": "investment_horizon", "type": 3, "property": {"options": [{"name": "短线"}, {"name": "波段"}, {"name": "中长线"}]}},
            {"field_name": "max_drawdown_pct", "type": 2},
            {"field_name": "single_stock_position_limit_pct", "type": 2},
            {"field_name": "total_position_limit_pct", "type": 2},
            {"field_name": "industry_concentration_limit_pct", "type": 2},
            {"field_name": "max_single_trade_amount", "type": 2},
            {"field_name": "allow_chasing", "type": 7},
            {"field_name": "allow_bottom_fishing", "type": 7},
            {"field_name": "allow_high_volatility", "type": 7},
            {"field_name": "prefer_dividend", "type": 7},
            {"field_name": "prefer_growth", "type": 7},
            {"field_name": "prefer_theme", "type": 7},
            {"field_name": "forbidden_categories", "type": 4, "property": {"options": [{"name": "ST"}, {"name": "次新"}, {"name": "高波动题材"}]}},
            {"field_name": "blacklist_stocks", "type": 1},
            {"field_name": "whitelist_stocks", "type": 1},
            {"field_name": "account_note", "type": 1},
            {"field_name": "profile_status", "type": 3, "property": {"options": [{"name": "启用"}, {"name": "停用"}]}},
            {"field_name": "updated_at", "type": 5},
        ],
    },
    {
        "table_name": "账户快照表",
        "fields": [
            {"field_name": "snapshot_id", "type": 1},
            {"field_name": "user_id", "type": 1},
            {"field_name": "snapshot_date", "type": 5},
            {"field_name": "total_assets", "type": 2},
            {"field_name": "available_cash", "type": 2},
            {"field_name": "stock_market_value", "type": 2},
            {"field_name": "etf_market_value", "type": 2},
            {"field_name": "total_position_pct", "type": 2},
            {"field_name": "floating_pnl_amount", "type": 2},
            {"field_name": "floating_pnl_pct", "type": 2},
            {"field_name": "daily_pnl_amount", "type": 2},
            {"field_name": "weekly_pnl_amount", "type": 2},
            {"field_name": "monthly_pnl_amount", "type": 2},
            {"field_name": "top5_position_pct", "type": 2},
            {"field_name": "max_single_stock_pct", "type": 2},
            {"field_name": "current_risk_level", "type": 3, "property": {"options": [{"name": "低"}, {"name": "中"}, {"name": "高"}]}},
            {"field_name": "can_open_new_position", "type": 7},
            {"field_name": "remark", "type": 1},
        ],
    },
    {
        "table_name": "持仓明细表",
        "fields": [
            {"field_name": "holding_id", "type": 1},
            {"field_name": "user_id", "type": 1},
            {"field_name": "snapshot_id", "type": 1},
            {"field_name": "stock_code", "type": 1},
            {"field_name": "stock_name", "type": 1},
            {"field_name": "market", "type": 3, "property": {"options": [{"name": "沪"}, {"name": "深"}, {"name": "创"}, {"name": "科"}, {"name": "ETF"}]}},
            {"field_name": "quantity", "type": 2},
            {"field_name": "available_quantity", "type": 2},
            {"field_name": "cost_price", "type": 2},
            {"field_name": "latest_price", "type": 2},
            {"field_name": "market_value", "type": 2},
            {"field_name": "pnl_amount", "type": 2},
            {"field_name": "pnl_pct", "type": 2},
            {"field_name": "asset_position_pct", "type": 2},
            {"field_name": "equity_position_pct", "type": 2},
            {"field_name": "industry", "type": 1},
            {"field_name": "style_tag", "type": 4, "property": {"options": [{"name": "价值"}, {"name": "成长"}, {"name": "红利"}, {"name": "周期"}, {"name": "题材"}]}},
            {"field_name": "position_role", "type": 3, "property": {"options": [{"name": "底仓"}, {"name": "主仓"}, {"name": "试错仓"}, {"name": "波段仓"}]}},
            {"field_name": "first_buy_date", "type": 5},
            {"field_name": "last_buy_date", "type": 5},
            {"field_name": "stop_loss_price", "type": 2},
            {"field_name": "take_profit_price", "type": 2},
            {"field_name": "holding_note", "type": 1},
        ],
    },
    {
        "table_name": "分析任务表",
        "fields": [
            {"field_name": "task_id", "type": 1},
            {"field_name": "user_id", "type": 1},
            {"field_name": "request_time", "type": 5},
            {"field_name": "stock_code", "type": 1},
            {"field_name": "stock_name", "type": 1},
            {"field_name": "user_query", "type": 1},
            {"field_name": "intent_type", "type": 3, "property": {"options": [{"name": "买入"}, {"name": "加仓"}, {"name": "减仓"}, {"name": "观察"}, {"name": "诊股"}]}},
            {"field_name": "related_snapshot_id", "type": 1},
            {"field_name": "status", "type": 3, "property": {"options": [{"name": "排队中"}, {"name": "执行中"}, {"name": "已完成"}, {"name": "失败"}]}},
            {"field_name": "analysis_mode", "type": 3, "property": {"options": [{"name": "parallel"}, {"name": "hybrid"}, {"name": "serial"}]}},
            {"field_name": "result_summary", "type": 1},
            {"field_name": "error_message", "type": 1},
            {"field_name": "execution_time_sec", "type": 2},
            {"field_name": "feishu_chat_id", "type": 1},
            {"field_name": "feishu_message_id", "type": 1},
            {"field_name": "created_by", "type": 3, "property": {"options": [{"name": "用户触发"}, {"name": "定时任务"}, {"name": "系统触发"}]}},
        ],
    },
    {
        "table_name": "策略建议表",
        "fields": [
            {"field_name": "advice_id", "type": 1},
            {"field_name": "task_id", "type": 1},
            {"field_name": "user_id", "type": 1},
            {"field_name": "stock_code", "type": 1},
            {"field_name": "stock_name", "type": 1},
            {"field_name": "advice_time", "type": 5},
            {"field_name": "suitability", "type": 3, "property": {"options": [{"name": "重点关注"}, {"name": "小仓位试探"}, {"name": "继续观察"}, {"name": "暂不参与"}, {"name": "减仓"}]}},
            {"field_name": "action", "type": 3, "property": {"options": [{"name": "买入"}, {"name": "加仓"}, {"name": "减仓"}, {"name": "持有"}, {"name": "观察"}]}},
            {"field_name": "suggested_position_pct", "type": 2},
            {"field_name": "suggested_amount", "type": 2},
            {"field_name": "execution_style", "type": 3, "property": {"options": [{"name": "一次性"}, {"name": "分批"}, {"name": "等回调"}, {"name": "等突破确认"}]}},
            {"field_name": "core_reason_1", "type": 1},
            {"field_name": "core_reason_2", "type": 1},
            {"field_name": "core_reason_3", "type": 1},
            {"field_name": "key_risk_1", "type": 1},
            {"field_name": "key_risk_2", "type": 1},
            {"field_name": "add_position_condition", "type": 1},
            {"field_name": "reduce_position_condition", "type": 1},
            {"field_name": "full_report", "type": 1},
            {"field_name": "confidence_level", "type": 3, "property": {"options": [{"name": "低"}, {"name": "中"}, {"name": "高"}]}},
            {"field_name": "user_feedback", "type": 3, "property": {"options": [{"name": "有用"}, {"name": "一般"}, {"name": "无用"}]}},
            {"field_name": "advice_status", "type": 3, "property": {"options": [{"name": "已生成"}, {"name": "已发送"}, {"name": "已确认"}, {"name": "已忽略"}]}},
        ],
    },
]


def env_or_fail(key: str) -> str:
    val = os.getenv(key, "").strip()
    if not val:
        print(f"缺少环境变量: {key}")
        sys.exit(1)
    return val


def resolve_app_token(client: FeishuClient) -> str:
    app_token = os.getenv("FEISHU_BITABLE_APP_TOKEN", "").strip()
    if app_token:
        return app_token

    create_if_missing = os.getenv("FEISHU_CREATE_APP_IF_MISSING", "0").strip() == "1"
    if not create_if_missing:
        print("缺少 FEISHU_BITABLE_APP_TOKEN。")
        print("如需自动创建多维表格 App，请设置 FEISHU_CREATE_APP_IF_MISSING=1 和 FEISHU_FOLDER_TOKEN。")
        sys.exit(1)

    folder_token = env_or_fail("FEISHU_FOLDER_TOKEN")
    app_name = os.getenv("FEISHU_NEW_APP_NAME", "股票分析系统").strip() or "股票分析系统"
    print(f"未提供 app_token，尝试创建新的 Bitable App: {app_name}")
    new_app_token = client.create_bitable_app(app_name, folder_token)
    print(f"创建成功，app_token={new_app_token}")
    return new_app_token


def ensure_tables_and_fields(client: FeishuClient, app_token: str) -> Dict[str, str]:
    existing_tables = client.list_tables(app_token)
    table_name_to_id = {t.get("name"): t.get("table_id") for t in existing_tables}

    for schema in SCHEMAS:
        table_name = schema["table_name"]
        table_id = table_name_to_id.get(table_name)

        if table_id:
            print(f"[表已存在] {table_name} ({table_id})")
        else:
            table_id = client.create_table(app_token, table_name)
            table_name_to_id[table_name] = table_id
            print(f"[新建表] {table_name} ({table_id})")

        existing_fields = client.list_fields(app_token, table_id)
        existing_field_names = {f.get("field_name") for f in existing_fields}

        for field in schema["fields"]:
            name = field["field_name"]
            if name in existing_field_names:
                print(f"  - 跳过字段(已存在): {name}")
                continue

            created = client.create_field(app_token, table_id, field)
            field_id = created.get("field_id", "")
            print(f"  - 新建字段: {name} ({field_id})")
            time.sleep(0.05)

    return table_name_to_id


def current_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def build_initial_records(record_count: int = 10) -> Dict[str, List[Dict[str, Any]]]:
    now_ms = current_ms()
    base_user_id = "user_demo_001"
    stock_pool = [
        ("600519", "贵州茅台", "白酒", "沪"),
        ("000858", "五粮液", "白酒", "深"),
        ("300750", "宁德时代", "电池", "创"),
        ("600036", "招商银行", "银行", "沪"),
        ("601318", "中国平安", "保险", "沪"),
        ("000333", "美的集团", "家电", "深"),
        ("002594", "比亚迪", "汽车", "深"),
        ("600900", "长江电力", "电力", "沪"),
        ("688981", "中芯国际", "半导体", "科"),
        ("510300", "沪深300ETF", "ETF", "ETF"),
    ]
    if record_count > len(stock_pool):
        record_count = len(stock_pool)

    user_profiles: List[Dict[str, Any]] = []
    snapshots: List[Dict[str, Any]] = []
    holdings: List[Dict[str, Any]] = []
    tasks: List[Dict[str, Any]] = []
    advices: List[Dict[str, Any]] = []

    for i in range(1, record_count + 1):
        user_profiles.append(
            {
                "user_id": f"user_demo_{i:03d}",
                "feishu_open_id": f"ou_demo_{i:03d}",
                "nickname": f"演示用户{i:02d}",
                "risk_profile": "平衡" if i % 3 else "激进",
                "investment_horizon": "波段",
                "max_drawdown_pct": 0.10 + i * 0.002,
                "single_stock_position_limit_pct": 0.15 + i * 0.003,
                "total_position_limit_pct": 0.70 + i * 0.01,
                "industry_concentration_limit_pct": 0.35,
                "max_single_trade_amount": 20000 + i * 1000,
                "allow_chasing": i % 2 == 0,
                "allow_bottom_fishing": True,
                "allow_high_volatility": i % 3 == 0,
                "prefer_dividend": i % 2 == 1,
                "prefer_growth": True,
                "prefer_theme": i % 4 == 0,
                "forbidden_categories": ["ST", "高波动题材"],
                "blacklist_stocks": "",
                "whitelist_stocks": "600519,510300",
                "account_note": "初始化样例数据",
                "profile_status": "启用",
                "updated_at": now_ms,
            }
        )

    for i in range(1, record_count + 1):
        stock_code, stock_name, industry, market = stock_pool[i - 1]
        snapshot_id = f"snap_demo_{i:03d}"
        task_id = f"task_demo_{i:03d}"
        advice_id = f"adv_demo_{i:03d}"

        snapshots.append(
            {
                "snapshot_id": snapshot_id,
                "user_id": base_user_id,
                "snapshot_date": now_ms - i * 86400000,
                "total_assets": 1000000 + i * 5000,
                "available_cash": 250000 - i * 2000,
                "stock_market_value": 700000 + i * 4000,
                "etf_market_value": 50000 + i * 500,
                "total_position_pct": 0.70 + i * 0.01,
                "floating_pnl_amount": 12000 + i * 1000,
                "floating_pnl_pct": 0.012 + i * 0.001,
                "daily_pnl_amount": 1000 + i * 120,
                "weekly_pnl_amount": 5000 + i * 300,
                "monthly_pnl_amount": 10000 + i * 800,
                "top5_position_pct": 0.45 + i * 0.01,
                "max_single_stock_pct": 0.12 + i * 0.005,
                "current_risk_level": "中",
                "can_open_new_position": True,
                "remark": "初始化账户快照",
            }
        )

        holdings.append(
            {
                "holding_id": f"hold_demo_{i:03d}",
                "user_id": base_user_id,
                "snapshot_id": snapshot_id,
                "stock_code": stock_code,
                "stock_name": stock_name,
                "market": market,
                "quantity": 100 * i,
                "available_quantity": 100 * i,
                "cost_price": 10.0 * i,
                "latest_price": 10.5 * i,
                "market_value": 1050.0 * i * i,
                "pnl_amount": 50.0 * i,
                "pnl_pct": 0.05,
                "asset_position_pct": 0.05 + i * 0.01,
                "equity_position_pct": 0.08 + i * 0.01,
                "industry": industry,
                "style_tag": ["成长"] if i % 2 == 0 else ["价值"],
                "position_role": "主仓" if i <= 3 else "波段仓",
                "first_buy_date": now_ms - i * 86400000 * 30,
                "last_buy_date": now_ms - i * 86400000,
                "stop_loss_price": 9.0 * i,
                "take_profit_price": 12.0 * i,
                "holding_note": "同一用户多股票初始化样例",
            }
        )

        tasks.append(
            {
                "task_id": task_id,
                "user_id": base_user_id,
                "request_time": now_ms - i * 3600000,
                "stock_code": stock_code,
                "stock_name": stock_name,
                "user_query": f"{stock_name}现在适合怎么操作？",
                "intent_type": "观察",
                "related_snapshot_id": snapshot_id,
                "status": "已完成",
                "analysis_mode": "hybrid",
                "result_summary": f"{stock_name}维持跟踪，等待确认信号。",
                "error_message": "",
                "execution_time_sec": 2.0 + i * 0.2,
                "feishu_chat_id": "",
                "feishu_message_id": "",
                "created_by": "用户触发",
            }
        )

        advices.append(
            {
                "advice_id": advice_id,
                "task_id": task_id,
                "user_id": base_user_id,
                "stock_code": stock_code,
                "stock_name": stock_name,
                "advice_time": now_ms - i * 1800000,
                "suitability": "重点关注" if i <= 3 else "继续观察",
                "action": "持有" if i <= 6 else "观察",
                "suggested_position_pct": 0.05 + i * 0.01,
                "suggested_amount": 5000 * i,
                "execution_style": "分批",
                "core_reason_1": "趋势结构尚可。",
                "core_reason_2": "量价关系未明显破坏。",
                "core_reason_3": "板块逻辑仍在。",
                "key_risk_1": "市场波动加剧。",
                "key_risk_2": "行业预期下修。",
                "add_position_condition": "放量突破关键压力位。",
                "reduce_position_condition": "跌破关键支撑位并放量。",
                "full_report": "初始化样例建议，可由策略引擎覆盖。",
                "confidence_level": "中",
                "user_feedback": "一般",
                "advice_status": "已生成",
            }
        )

    return {
        "用户画像表": user_profiles,
        "账户快照表": snapshots,
        "持仓明细表": holdings,
        "分析任务表": tasks,
        "策略建议表": advices,
    }


def seed_initial_data(client: FeishuClient, app_token: str, table_name_to_id: Dict[str, str]) -> None:
    unique_key_map = {
        "用户画像表": "user_id",
        "账户快照表": "snapshot_id",
        "持仓明细表": "holding_id",
        "分析任务表": "task_id",
        "策略建议表": "advice_id",
    }
    initial_data = build_initial_records()
    for table_name, records in initial_data.items():
        table_id = table_name_to_id.get(table_name)
        if not table_id:
            print(f"[跳过初始化] 未找到数据表: {table_name}")
            continue
        unique_key = unique_key_map[table_name]
        existing = client.list_records(app_token, table_id)
        existing_ids = {
            str((r.get("fields", {}) or {}).get(unique_key, "")).strip()
            for r in existing
            if (r.get("fields", {}) or {}).get(unique_key) is not None
        }
        for fields in records:
            business_id = str(fields.get(unique_key, "")).strip()
            if not business_id:
                print(f"  - [跳过] {table_name} 存在空唯一键: {unique_key}")
                continue
            if business_id in existing_ids:
                print(f"[初始化跳过] {table_name}.{unique_key}={business_id} 已存在")
                continue
            record = client.create_record(app_token, table_id, fields)
            record_id = record.get("record_id", "")
            print(f"[初始化写入] {table_name}.{unique_key}={business_id} ({record_id})")


def main() -> None:
    load_dotenv(".env")
    app_id = env_or_fail("FEISHU_APP_ID")
    app_secret = env_or_fail("FEISHU_APP_SECRET")

    try:
        client = FeishuClient(app_id, app_secret)
        app_token = resolve_app_token(client)
        table_name_to_id = ensure_tables_and_fields(client, app_token)
        init_data_enabled = os.getenv("FEISHU_INIT_DATA", "1").strip() == "1"
        if init_data_enabled:
            seed_initial_data(client, app_token, table_name_to_id)
            print("\n全部完成：5 张表、字段、初始化数据已检查/创建。")
        else:
            print("\n全部完成：5 张表及字段已检查/创建（已跳过初始化数据写入）。")
    except FeishuAPIError as e:
        print(f"执行失败: {e}")
        sys.exit(2)


if __name__ == "__main__":
    main()
