#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
读取飞书多维表格的 5 张业务表，并转换为 Python 项目易用的数据结构。

输出文件默认：./data/feishu_tables.normalized.json

运行：
  python .\\read_feishu_tables.py

可选环境变量：
  FEISHU_OUTPUT_PATH=./data/feishu_tables.normalized.json
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List

from create_feishu_tables import FeishuAPIError, FeishuClient, env_or_fail, load_dotenv, resolve_app_token

TABLE_NAMES = [
    "用户画像表",
    "账户快照表",
    "持仓明细表",
    "分析任务表",
    "策略建议表",
]

DATETIME_FIELDS = {
    "用户画像表": ["updated_at"],
    "账户快照表": ["snapshot_date"],
    "持仓明细表": ["first_buy_date", "last_buy_date"],
    "分析任务表": ["request_time"],
    "策略建议表": ["advice_time"],
}

UNIQUE_KEYS = {
    "用户画像表": "user_id",
    "账户快照表": "snapshot_id",
    "持仓明细表": "holding_id",
    "分析任务表": "task_id",
    "策略建议表": "advice_id",
}


def ms_to_iso_utc(ms: Any) -> Any:
    if not isinstance(ms, (int, float)):
        return ms
    # 飞书时间戳通常为毫秒
    if ms > 10_000_000_000:
        sec = ms / 1000.0
    else:
        sec = float(ms)
    dt = datetime.fromtimestamp(sec, tz=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def normalize_record(table_name: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(fields)
    for f in DATETIME_FIELDS.get(table_name, []):
        if f in out:
            out[f] = ms_to_iso_utc(out[f])
    return out


def index_by(records: List[Dict[str, Any]], key: str) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for item in records:
        k = str(item.get(key, "")).strip()
        if not k:
            continue
        result[k] = item
    return result


def group_by(records: List[Dict[str, Any]], key: str) -> Dict[str, List[Dict[str, Any]]]:
    result: Dict[str, List[Dict[str, Any]]] = {}
    for item in records:
        k = str(item.get(key, "")).strip()
        if not k:
            continue
        result.setdefault(k, []).append(item)
    return result


def fetch_table_map(client: FeishuClient, app_token: str) -> Dict[str, str]:
    tables = client.list_tables(app_token)
    name_to_id = {t.get("name"): t.get("table_id") for t in tables}
    missing = [name for name in TABLE_NAMES if name not in name_to_id]
    if missing:
        raise FeishuAPIError(f"缺少目标数据表: {missing}")
    return {name: name_to_id[name] for name in TABLE_NAMES}


def build_dataset(client: FeishuClient, app_token: str) -> Dict[str, Any]:
    table_map = fetch_table_map(client, app_token)

    raw: Dict[str, List[Dict[str, Any]]] = {}
    for table_name, table_id in table_map.items():
        items = client.list_records(app_token, table_id)
        normalized_items = [normalize_record(table_name, r.get("fields", {}) or {}) for r in items]
        raw[table_name] = normalized_items
        print(f"[读取] {table_name}: {len(normalized_items)} 条")

    users = raw["用户画像表"]
    snapshots = raw["账户快照表"]
    holdings = raw["持仓明细表"]
    tasks = raw["分析任务表"]
    advices = raw["策略建议表"]

    dataset: Dict[str, Any] = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "app_token": app_token,
            "table_names": TABLE_NAMES,
            "counts": {name: len(raw[name]) for name in TABLE_NAMES},
        },
        "tables": raw,
        "indexes": {
            "users_by_id": index_by(users, UNIQUE_KEYS["用户画像表"]),
            "snapshots_by_id": index_by(snapshots, UNIQUE_KEYS["账户快照表"]),
            "holdings_by_id": index_by(holdings, UNIQUE_KEYS["持仓明细表"]),
            "tasks_by_id": index_by(tasks, UNIQUE_KEYS["分析任务表"]),
            "advices_by_id": index_by(advices, UNIQUE_KEYS["策略建议表"]),
        },
        "relations": {
            "snapshots_by_user": group_by(snapshots, "user_id"),
            "holdings_by_user": group_by(holdings, "user_id"),
            "tasks_by_user": group_by(tasks, "user_id"),
            "advices_by_user": group_by(advices, "user_id"),
            "advices_by_task": group_by(advices, "task_id"),
            "holdings_by_snapshot": group_by(holdings, "snapshot_id"),
            "tasks_by_snapshot": group_by(tasks, "related_snapshot_id"),
        },
    }
    return dataset


def write_json(path: str, data: Dict[str, Any]) -> None:
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def main() -> None:
    load_dotenv(".env")
    app_id = env_or_fail("FEISHU_APP_ID")
    app_secret = env_or_fail("FEISHU_APP_SECRET")

    output_path = os.getenv("FEISHU_OUTPUT_PATH", "./data/feishu_tables.normalized.json").strip()
    if not output_path:
        output_path = "./data/feishu_tables.normalized.json"

    try:
        client = FeishuClient(app_id, app_secret)
        app_token = resolve_app_token(client)
        dataset = build_dataset(client, app_token)
        write_json(output_path, dataset)
        print(f"\n输出完成: {output_path}")
    except FeishuAPIError as e:
        print(f"执行失败: {e}")
        sys.exit(2)


if __name__ == "__main__":
    main()
