from __future__ import annotations

from types import SimpleNamespace

from app.strategy.market_data_provider import normalize_a_share_code
from app.strategy.signal_model import calculate_signal_multiplier
from app.strategy.strategy_engine import generate_personalized_advice


def make_profile(**kwargs):
    base = {
        "risk_profile": "平衡",
        "single_stock_position_limit_pct": 0.1,
        "total_position_limit_pct": 0.8,
        "industry_concentration_limit_pct": 0.3,
        "max_single_trade_amount": 50000,
        "allow_chasing": True,
        "allow_bottom_fishing": True,
        "allow_high_volatility": True,
        "blacklist_stocks": [],
        "forbidden_categories": [],
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def make_snapshot(**kwargs):
    base = {
        "total_assets": 1_000_000,
        "available_cash": 200_000,
        "total_position_pct": 0.6,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def make_task(**kwargs):
    base = {
        "stock_code": "600519",
        "intent_type": "买入",
        "stock_name": "贵州茅台",
        "user_query": "分析并考虑买入600519",
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def make_holding(code: str, pct: float, industry: str = "白酒"):
    return SimpleNamespace(stock_code=code, asset_position_pct=pct, industry=industry)


def test_blacklist_stock_blocked():
    profile = make_profile(blacklist_stocks=["600519"])
    snapshot = make_snapshot()
    task = make_task(intent_type="买入")
    holdings = [make_holding("600519", 0.02)]

    result = generate_personalized_advice(profile, snapshot, holdings, task)

    assert result.action == "不操作"
    assert result.suitability == "不适合"
    assert result.suggested_amount == 0
    assert result.suggested_position_pct == 0
    assert result.risk_rule_detail is not None
    assert result.risk_rule_detail["blocked"] is True


def test_total_position_limit_buy_should_observe():
    profile = make_profile(total_position_limit_pct=0.8)
    snapshot = make_snapshot(total_position_pct=0.8)
    task = make_task(intent_type="买入")

    result = generate_personalized_advice(profile, snapshot, [], task)

    assert result.action == "观察"
    assert result.suggested_amount == 0
    assert result.suggested_position_pct == 0


def test_single_stock_exceeded_for_add_position():
    profile = make_profile(single_stock_position_limit_pct=0.1)
    snapshot = make_snapshot()
    task = make_task(intent_type="加仓")
    holdings = [make_holding("600519", 0.13)]

    result = generate_personalized_advice(profile, snapshot, holdings, task)

    assert result.action in {"观察", "分批减仓"}
    assert result.suggested_amount == 0


def test_industry_concentration_limit_block_new_add():
    profile = make_profile(industry_concentration_limit_pct=0.3, single_stock_position_limit_pct=0.4)
    snapshot = make_snapshot()
    task = make_task(intent_type="加仓")
    holdings = [
        make_holding("600519", 0.20, "白酒"),
        make_holding("000858", 0.15, "白酒"),
    ]

    result = generate_personalized_advice(profile, snapshot, holdings, task)

    assert result.action == "观察"
    assert result.suggested_amount == 0


def test_no_market_signal_still_allows_small_position():
    profile = make_profile()
    snapshot = make_snapshot(available_cash=100000)
    task = make_task(intent_type="买入")
    holdings = []

    result = generate_personalized_advice(profile, snapshot, holdings, task, target_signal=None)

    assert result.suggested_amount > 0
    assert result.suggested_position_pct > 0
    assert result.action in {"买入", "小仓位试探"}


def test_balanced_profile_normal_amount():
    profile = make_profile(risk_profile="平衡", max_single_trade_amount=80_000)
    snapshot = make_snapshot(available_cash=120_000)
    task = make_task(intent_type="买入")

    result = generate_personalized_advice(profile, snapshot, [], task)

    assert result.suggested_amount > 0
    assert result.suggested_amount <= 80_000


def test_high_volatility_penalty_applied():
    profile = make_profile(allow_high_volatility=False)
    signal = SimpleNamespace(
        stock_code="sh.600519",
        timing_signal="买入",
        signal_confidence=0.8,
        data_complete=True,
        price_change_pct_5d=0.01,
        price_change_pct_20d=0.01,
        volatility_20d=0.05,
    )

    result = calculate_signal_multiplier(profile, signal)

    assert result.multiplier < 0.7
    assert "HIGH_VOLATILITY_PENALTY" in result.reason_codes


def test_normalize_a_share_code():
    assert normalize_a_share_code("600519") == "sh.600519"
    assert normalize_a_share_code("000001") == "sz.000001"
    assert normalize_a_share_code("sh.600519") == "sh.600519"
    assert normalize_a_share_code("sz.000001") == "sz.000001"


def test_robust_with_mixed_field_types():
    profile = {
        "risk_profile": None,
        "single_stock_position_limit_pct": "0.1",
        "total_position_limit_pct": "0.8",
        "industry_concentration_limit_pct": "0.3",
        "max_single_trade_amount": None,
        "allow_chasing": "false",
        "allow_bottom_fishing": "false",
        "allow_high_volatility": "false",
        "blacklist_stocks": " ",
        "forbidden_categories": ["st", None, "次新"],
    }
    snapshot = {"total_assets": "1000000", "available_cash": "50000", "total_position_pct": "0.2"}
    task = {"stock_code": "600519", "intent_type": "买入", "user_query": None, "stock_name": None}
    holdings = [{"stock_code": "600519", "asset_position_pct": "0.01", "industry": "白酒"}]

    result = generate_personalized_advice(profile, snapshot, holdings, task)

    assert result is not None
    assert isinstance(result.suggested_amount, float)


def test_engine_advice_contains_audit_details():
    profile = make_profile()
    snapshot = make_snapshot()
    task = make_task(intent_type="买入")

    signal = SimpleNamespace(
        stock_code="sh.600519",
        timing_signal="买入",
        signal_confidence=0.7,
        data_complete=True,
        current_price=100.0,
        price_change_pct_5d=0.02,
        price_change_pct_20d=0.1,
        volatility_20d=0.02,
        drawdown_60d_pct=-0.03,
    )

    result = generate_personalized_advice(
        profile,
        snapshot,
        [],
        task,
        target_signal=signal,
        market_data_status="ok",
    )

    assert isinstance(result.capacity_detail, dict)
    assert isinstance(result.signal_detail, dict)
    assert isinstance(result.risk_rule_detail, dict)
    assert result.market_data_status == "ok"
    assert result.capacity_detail.get("limiting_factor")
    assert result.signal_detail.get("multiplier") is not None


def test_buy_amount_equals_capacity_times_multiplier():
    profile = make_profile(max_single_trade_amount=40_000)
    snapshot = make_snapshot(available_cash=120_000)
    task = make_task(intent_type="买入")
    signal = SimpleNamespace(
        stock_code="sh.600519",
        timing_signal="买入",
        signal_confidence=0.8,
        data_complete=True,
        current_price=100.0,
        price_change_pct_5d=0.01,
        price_change_pct_20d=0.05,
        volatility_20d=0.02,
        drawdown_60d_pct=-0.01,
    )

    result = generate_personalized_advice(profile, snapshot, [], task, target_signal=signal)

    expected = round(result.capacity_detail["max_allowed_amount"] * result.signal_detail["multiplier"], 2)
    assert result.suggested_amount == expected
