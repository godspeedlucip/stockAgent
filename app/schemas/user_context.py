from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class UserProfile(BaseModel):
    user_id: str
    feishu_open_id: str
    nickname: str = ""
    risk_profile: str = ""
    investment_horizon: str = ""
    max_drawdown_pct: float = 0.0
    single_stock_position_limit_pct: float = 0.0
    total_position_limit_pct: float = 0.0
    industry_concentration_limit_pct: float = 0.0
    max_single_trade_amount: float = 0.0
    allow_chasing: bool = False
    allow_bottom_fishing: bool = False
    allow_high_volatility: bool = False
    forbidden_categories: List[str] = Field(default_factory=list)
    blacklist_stocks: List[str] = Field(default_factory=list)
    whitelist_stocks: List[str] = Field(default_factory=list)


class AccountSnapshot(BaseModel):
    snapshot_id: str
    user_id: str
    snapshot_date: str = ""
    total_assets: float = 0.0
    available_cash: float = 0.0
    stock_market_value: float = 0.0
    total_position_pct: float = 0.0
    can_open_new_position: Optional[bool] = None


class Holding(BaseModel):
    holding_id: str
    user_id: str
    snapshot_id: str
    stock_code: str
    stock_name: str = ""
    quantity: float = 0.0
    cost_price: float = 0.0
    market_value: float = 0.0
    asset_position_pct: float = 0.0
    industry: str = ""


class UserInvestmentContext(BaseModel):
    profile: UserProfile
    snapshot: AccountSnapshot
    holdings: List[Holding] = Field(default_factory=list)
    target_stock_code: str = ""
    target_stock_name: str = ""
    already_holding_target: bool = False
    target_holding_position_pct: float = 0.0
    industry_exposure_pct: Dict[str, float] = Field(default_factory=dict)
    cash_sufficient_for_min_trade: bool = False
    total_position_over_limit: bool = False

    def find_holding(self, stock_code: str) -> Optional[Holding]:
        normalized = stock_code.replace("sh.", "").replace("sz.", "")
        for item in self.holdings:
            current = item.stock_code.replace("sh.", "").replace("sz.", "")
            if current == normalized:
                return item
        return None



def build_user_investment_context(
    profile: UserProfile,
    snapshot: AccountSnapshot | None,
    holdings: List[Holding],
    target_stock_code: str,
    target_stock_name: str = "",
) -> UserInvestmentContext:
    if snapshot is None:
        snapshot = AccountSnapshot(
            snapshot_id="",
            user_id=profile.user_id,
            snapshot_date="",
            total_assets=0.0,
            available_cash=0.0,
            stock_market_value=0.0,
            total_position_pct=0.0,
            can_open_new_position=False,
        )
    exposure: Dict[str, float] = defaultdict(float)
    for holding in holdings:
        if holding.industry:
            exposure[holding.industry] += holding.asset_position_pct

    normalized = target_stock_code.replace("sh.", "").replace("sz.", "")
    target_holding = None
    for item in holdings:
        item_code = item.stock_code.replace("sh.", "").replace("sz.", "")
        if item_code == normalized:
            target_holding = item
            break

    total_limit = profile.total_position_limit_pct or 0.0
    return UserInvestmentContext(
        profile=profile,
        snapshot=snapshot,
        holdings=holdings,
        target_stock_code=target_stock_code,
        target_stock_name=target_stock_name,
        already_holding_target=target_holding is not None,
        target_holding_position_pct=(target_holding.asset_position_pct if target_holding else 0.0),
        industry_exposure_pct=dict(exposure),
        cash_sufficient_for_min_trade=snapshot.available_cash >= 1000,
        total_position_over_limit=bool(total_limit and snapshot.total_position_pct > total_limit),
    )
