from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class StockSignal(BaseModel):
    stock_code: str
    current_price: Optional[float] = None
    price_change_pct_1d: Optional[float] = None
    price_change_pct_5d: Optional[float] = None
    price_change_pct_20d: Optional[float] = None
    ma5: Optional[float] = None
    ma20: Optional[float] = None
    ma60: Optional[float] = None
    distance_to_ma20_pct: Optional[float] = None
    volatility_20d: Optional[float] = None
    drawdown_60d_pct: Optional[float] = None
    timing_signal: str = "观察"
    signal_confidence: float = 0.5
    data_complete: bool = False


class RiskRuleResult(BaseModel):
    blocked: bool
    action: str
    suitability: str
    reason_codes: list[str] = Field(default_factory=list)
    risk_codes: list[str] = Field(default_factory=list)
    confidence_level: str = "中"
    message: str = ""


class PositionCapacity(BaseModel):
    max_allowed_amount: float
    max_allowed_position_pct: float
    total_position_room: float
    single_stock_room: float
    industry_room: float
    cash_room: float
    risk_based_position_pct: float
    limiting_factor: str


class SignalResult(BaseModel):
    multiplier: float
    reason_codes: list[str] = Field(default_factory=list)
    risk_codes: list[str] = Field(default_factory=list)
    confidence_level: str = "中"
    message: str = ""


class HoldingScore(BaseModel):
    stock_code: str
    stock_name: str = ""
    score: float = 0.0
    signal_multiplier: float = 0.5
    position_health: float = 0.0
    current_position_pct: float = 0.0
    single_stock_limit: float = 0.10
    suggested_reduce_pct: float = 0.0
    suggested_reduce_amount: float = 0.0
    reason: str = ""


class SwapSuggestion(BaseModel):
    stock_code: str
    stock_name: str
    score: float
    current_position_pct: float
    suggested_reduce_pct: float
    suggested_reduce_amount: float
    reason: str


class EngineAdviceResult(BaseModel):
    suitability: str
    action: str
    suggested_position_pct: float
    suggested_amount: float
    execution_style: str
    core_reasons: list[str] = Field(default_factory=list)
    key_risks: list[str] = Field(default_factory=list)
    add_position_condition: str
    reduce_position_condition: str
    confidence_level: str
    reason_codes: list[str] = Field(default_factory=list)
    risk_codes: list[str] = Field(default_factory=list)
    rule_engine_version: str = "v1.0.0"
    capacity_detail: dict | None = None
    signal_detail: dict | None = None
    risk_rule_detail: dict | None = None
    market_data_status: str = "unknown"
    fallback_reason: str | None = None
    swap_suggestions: list[SwapSuggestion] = Field(default_factory=list)
    swap_freed_cash: float = 0.0
