from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class AnalysisTask(BaseModel):
    task_id: str
    user_id: str
    request_time: datetime
    user_query: str
    status: str
    related_snapshot_id: str = ""
    stock_code: str = ""
    stock_name: str = ""
    intent_type: str = "诊股"
    feishu_chat_id: str = ""
    feishu_message_id: str = ""
    analysis_mode: str = ""


class StrategyAdvice(BaseModel):
    advice_id: str
    task_id: str
    user_id: str
    stock_code: str
    stock_name: str = ""
    advice_time: datetime
    suitability: str
    action: str
    suggested_position_pct: float = 0.0
    suggested_amount: float = 0.0
    execution_style: str = ""
    core_reasons: List[str] = Field(default_factory=list)
    key_risks: List[str] = Field(default_factory=list)
    add_position_condition: str = ""
    reduce_position_condition: str = ""
    full_report: str = ""
    confidence_level: str = "中"
    advice_status: str = "已生成"
    expected_return_pct: float = 0.0
    expected_profit_amount: float = 0.0


class StructuredAnalysisResult(BaseModel):
    summary: str
    action: str
    suitability: str
    suggested_position_pct: float = 0.0
    suggested_amount: float = 0.0
    execution_style: str = ""
    core_reasons: List[str] = Field(default_factory=list)
    key_risks: List[str] = Field(default_factory=list)
    add_position_condition: str = ""
    reduce_position_condition: str = ""
    full_report: str = ""
    confidence_level: str = "中"
    stock_code: str = ""
    stock_name: str = ""
    raw_report_path: Optional[str] = None
    raw_action: str = ""
    raw_suitability: str = ""
    raw_suggested_position_pct: float = 0.0
    raw_suggested_amount: float = 0.0
    expected_return_pct: float = 0.0
    expected_profit_amount: float = 0.0
