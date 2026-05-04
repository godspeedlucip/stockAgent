from __future__ import annotations

import asyncio
from types import SimpleNamespace

import app.services.task_runner as task_runner_module
from app.schemas.user_context import AccountSnapshot, Holding, UserProfile
from app.strategy.models import EngineAdviceResult


class FakeBitable:
    def __init__(self, profile, snapshot, holdings):
        self.profile = profile
        self.snapshot = snapshot
        self.holdings = holdings
        self.saved_advice = None
        self.status_updates = []

    def get_user_profile_by_open_id(self, feishu_open_id: str):
        del feishu_open_id
        return self.profile

    def get_latest_account_snapshot(self, user_id: str):
        del user_id
        return self.snapshot

    def get_holdings_by_snapshot(self, snapshot_id: str):
        del snapshot_id
        return self.holdings

    def create_analysis_task(self, task):
        self.created_task = task
        return "record_x"

    def update_analysis_task_status(self, task_id: str, **kwargs):
        self.status_updates.append((task_id, kwargs))

    def save_strategy_advice(self, advice):
        self.saved_advice = advice
        return "adv_record"


class FakeMessenger:
    def __init__(self):
        self.messages = []

    def send_text(self, text: str, *, chat_id=None, open_id=None):
        self.messages.append({"text": text, "chat_id": chat_id, "open_id": open_id})


def make_context_data():
    profile = UserProfile(
        user_id="u1",
        feishu_open_id="o1",
        nickname="tester",
        risk_profile="平衡",
        investment_horizon="中期",
        max_drawdown_pct=0.2,
        single_stock_position_limit_pct=0.1,
        total_position_limit_pct=0.8,
        industry_concentration_limit_pct=0.3,
        max_single_trade_amount=50000,
        allow_chasing=True,
        allow_bottom_fishing=True,
        allow_high_volatility=True,
        forbidden_categories=[],
        blacklist_stocks=[],
        whitelist_stocks=[],
    )
    snapshot = AccountSnapshot(
        snapshot_id="s1",
        user_id="u1",
        snapshot_date="2026-04-27",
        total_assets=1_000_000,
        available_cash=200_000,
        stock_market_value=800_000,
        total_position_pct=0.6,
        can_open_new_position=True,
    )
    holdings = [
        Holding(
            holding_id="h1",
            user_id="u1",
            snapshot_id="s1",
            stock_code="600519",
            stock_name="贵州茅台",
            quantity=100,
            cost_price=1500,
            market_value=160000,
            asset_position_pct=0.16,
            industry="白酒",
        )
    ]
    return profile, snapshot, holdings


def make_analysis_result():
    return SimpleNamespace(
        stock_code="600519",
        stock_name="贵州茅台",
        suitability="重点关注",
        action="买入",
        suggested_position_pct=0.12,
        suggested_amount=120000.0,
        execution_style="分批执行",
        core_reasons=["旧逻辑理由1", "旧逻辑理由2", "旧逻辑理由3"],
        key_risks=["旧逻辑风险1", "旧逻辑风险2"],
        add_position_condition="旧加仓条件",
        reduce_position_condition="旧减仓条件",
        full_report="旧报告正文",
        confidence_level="中高",
        expected_return_pct=0.08,
        expected_profit_amount=9600.0,
        summary="旧逻辑摘要",
    )


def make_rule_advice(market_data_status: str = "unknown"):
    return EngineAdviceResult(
        suitability="小仓位试探",
        action="小幅加仓",
        suggested_position_pct=0.03,
        suggested_amount=30000.0,
        execution_style="先小仓位试探",
        core_reasons=["规则理由1", "规则理由2", "规则理由3"],
        key_risks=["规则风险1", "规则风险2"],
        add_position_condition="规则加仓条件",
        reduce_position_condition="规则减仓条件",
        confidence_level="中",
        reason_codes=["RULE_OK", "LIMIT_可用现金"],
        risk_codes=["VOL_RISK"],
        rule_engine_version="v1.0.0",
        capacity_detail={
            "max_allowed_amount": 50000.0,
            "max_allowed_position_pct": 0.05,
            "total_position_room": 0.2,
            "single_stock_room": 0.05,
            "industry_room": 0.1,
            "cash_room": 0.2,
            "risk_based_position_pct": 0.05,
            "limiting_factor": "可用现金",
        },
        signal_detail={
            "multiplier": 0.6,
            "timing_signal": "买入",
            "signal_confidence": 0.7,
            "data_complete": True,
            "current_price": 100.0,
            "price_change_pct_5d": 0.02,
            "price_change_pct_20d": 0.08,
            "volatility_20d": 0.02,
            "drawdown_60d_pct": -0.05,
            "reason_codes": ["SIGNAL_BASELINE_APPLIED"],
            "risk_codes": [],
        },
        risk_rule_detail={
            "blocked": False,
            "action": "观察",
            "suitability": "观察",
            "message": "pass",
            "reason_codes": ["PASS"],
            "risk_codes": [],
        },
        market_data_status=market_data_status,
    )


def make_runner(profile, snapshot, holdings):
    runner = object.__new__(task_runner_module.TaskRunner)
    runner.bitable = FakeBitable(profile, snapshot, holdings)
    runner.messenger = FakeMessenger()
    return runner


def run_task(runner):
    asyncio.run(
        runner.process_analysis_task(
            feishu_open_id="o1",
            chat_id="chat1",
            message_id="msg1",
            user_query="分析 600519",
        )
    )


def test_rule_engine_disabled_keeps_legacy(monkeypatch):
    profile, snapshot, holdings = make_context_data()
    runner = make_runner(profile, snapshot, holdings)
    provider_called = {"called": False}

    class Provider:
        def fetch_signals(self, codes):
            provider_called["called"] = True
            return {}

    async def fake_analyze(**kwargs):
        del kwargs
        return make_analysis_result()

    monkeypatch.setattr(task_runner_module, "settings", SimpleNamespace(default_analysis_mode="hybrid", enable_rule_engine=False, enable_market_signal=True))
    monkeypatch.setattr(task_runner_module, "analysis_bridge", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr(task_runner_module, "create_market_data_provider", lambda *_args, **_kwargs: Provider())

    run_task(runner)

    saved = runner.bitable.saved_advice
    assert saved is not None
    assert saved.action == "买入"
    assert saved.suggested_amount == 120000.0
    assert provider_called["called"] is False


def test_rule_engine_enabled_overrides_and_appends_summary(monkeypatch):
    profile, snapshot, holdings = make_context_data()
    runner = make_runner(profile, snapshot, holdings)

    async def fake_analyze(**kwargs):
        del kwargs
        return make_analysis_result()

    monkeypatch.setattr(task_runner_module, "settings", SimpleNamespace(default_analysis_mode="hybrid", enable_rule_engine=True, enable_market_signal=False))
    monkeypatch.setattr(task_runner_module, "analysis_bridge", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr(task_runner_module, "generate_personalized_advice", lambda **kwargs: make_rule_advice("disabled"))

    run_task(runner)

    saved = runner.bitable.saved_advice
    assert saved.action == "小幅加仓"
    assert saved.suitability == "小仓位试探"
    assert saved.suggested_amount == 30000.0
    assert saved.suggested_position_pct == 0.03
    assert "## 规则引擎摘要" in saved.full_report
    assert "### 仓位容量" in saved.full_report
    assert "### 行情与信号" in saved.full_report
    assert "- 限制因子：可用现金" in saved.full_report
    assert "- 建议金额：30000.00 元" in saved.full_report
    assert "- 建议仓位：0.0300" in saved.full_report
    assert "- 命中规则：RULE_OK, LIMIT_可用现金" in saved.full_report
    done_update = runner.bitable.status_updates[-1][1]
    assert done_update["result_summary"] == "小仓位试探：小幅加仓，建议金额 30000.00 元，建议仓位 0.0300，限制因子：可用现金，行情状态：disabled"


def test_rule_engine_exception_fallback_legacy(monkeypatch):
    profile, snapshot, holdings = make_context_data()
    runner = make_runner(profile, snapshot, holdings)

    async def fake_analyze(**kwargs):
        del kwargs
        return make_analysis_result()

    def broken_rule_engine(**kwargs):
        del kwargs
        raise RuntimeError("boom")

    monkeypatch.setattr(task_runner_module, "settings", SimpleNamespace(default_analysis_mode="hybrid", enable_rule_engine=True, enable_market_signal=False))
    monkeypatch.setattr(task_runner_module, "analysis_bridge", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr(task_runner_module, "generate_personalized_advice", broken_rule_engine)

    run_task(runner)

    saved = runner.bitable.saved_advice
    assert saved.action == "买入"
    assert saved.suggested_amount == 120000.0
    assert "规则引擎生成失败，已回退旧逻辑" in saved.full_report


def test_market_signal_disabled_no_provider_call(monkeypatch):
    profile, snapshot, holdings = make_context_data()
    runner = make_runner(profile, snapshot, holdings)
    provider_called = {"called": False}

    class Provider:
        def fetch_signals(self, codes):
            del codes
            provider_called["called"] = True
            return {}

    async def fake_analyze(**kwargs):
        del kwargs
        return make_analysis_result()

    captured = {"market_data_status": None}

    def fake_rule_engine(**kwargs):
        captured["market_data_status"] = kwargs.get("market_data_status")
        return make_rule_advice(captured["market_data_status"])

    monkeypatch.setattr(task_runner_module, "settings", SimpleNamespace(default_analysis_mode="hybrid", enable_rule_engine=True, enable_market_signal=False))
    monkeypatch.setattr(task_runner_module, "analysis_bridge", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr(task_runner_module, "create_market_data_provider", lambda *_args, **_kwargs: Provider())
    monkeypatch.setattr(task_runner_module, "generate_personalized_advice", fake_rule_engine)

    run_task(runner)
    assert provider_called["called"] is False
    assert captured["market_data_status"] == "disabled"


def test_market_signal_enabled_empty_provider_still_generates(monkeypatch):
    profile, snapshot, holdings = make_context_data()
    runner = make_runner(profile, snapshot, holdings)
    captured = {"target_signal": "unset", "called": False, "market_data_status": None}

    class Provider:
        def fetch_signals(self, codes):
            del codes
            return {}

    async def fake_analyze(**kwargs):
        del kwargs
        return make_analysis_result()

    def fake_rule_engine(**kwargs):
        captured["called"] = True
        captured["target_signal"] = kwargs.get("target_signal")
        captured["market_data_status"] = kwargs.get("market_data_status")
        return make_rule_advice(captured["market_data_status"])

    monkeypatch.setattr(task_runner_module, "settings", SimpleNamespace(default_analysis_mode="hybrid", enable_rule_engine=True, enable_market_signal=True))
    monkeypatch.setattr(task_runner_module, "analysis_bridge", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr(task_runner_module, "create_market_data_provider", lambda *_args, **_kwargs: Provider())
    monkeypatch.setattr(task_runner_module, "generate_personalized_advice", fake_rule_engine)

    run_task(runner)
    assert captured["called"] is True
    assert captured["target_signal"] is None
    assert captured["market_data_status"] == "empty"


def test_market_signal_provider_exception_does_not_break_task(monkeypatch):
    profile, snapshot, holdings = make_context_data()
    runner = make_runner(profile, snapshot, holdings)
    captured = {"called": False, "target_signal": "unset", "market_data_status": None}

    class BrokenProvider:
        def fetch_signals(self, codes):
            del codes
            raise RuntimeError("provider boom")

    async def fake_analyze(**kwargs):
        del kwargs
        return make_analysis_result()

    def fake_rule_engine(**kwargs):
        captured["called"] = True
        captured["target_signal"] = kwargs.get("target_signal")
        captured["market_data_status"] = kwargs.get("market_data_status")
        return make_rule_advice(captured["market_data_status"])

    monkeypatch.setattr(task_runner_module, "settings", SimpleNamespace(default_analysis_mode="hybrid", enable_rule_engine=True, enable_market_signal=True))
    monkeypatch.setattr(task_runner_module, "analysis_bridge", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr(task_runner_module, "create_market_data_provider", lambda *_args, **_kwargs: BrokenProvider())
    monkeypatch.setattr(task_runner_module, "generate_personalized_advice", fake_rule_engine)

    run_task(runner)

    saved = runner.bitable.saved_advice
    assert saved is not None
    assert captured["called"] is True
    assert captured["target_signal"] is None
    assert captured["market_data_status"] == "failed"


def test_market_signal_ok_and_incomplete_status(monkeypatch):
    profile, snapshot, holdings = make_context_data()

    class Provider:
        def __init__(self, data_complete: bool):
            self.data_complete = data_complete

        def fetch_signals(self, codes):
            del codes
            signal = SimpleNamespace(
                stock_code="sh.600519",
                data_complete=self.data_complete,
                timing_signal="买入",
                signal_confidence=0.7,
                current_price=100.0,
                price_change_pct_5d=0.01,
                price_change_pct_20d=0.02,
                volatility_20d=0.02,
                drawdown_60d_pct=-0.03,
            )
            return {"sh.600519": signal, "600519": signal}

    async def fake_analyze(**kwargs):
        del kwargs
        return make_analysis_result()

    captured_ok = {"market_data_status": None}
    captured_incomplete = {"market_data_status": None}

    def fake_rule_engine_ok(**kwargs):
        captured_ok["market_data_status"] = kwargs.get("market_data_status")
        return make_rule_advice(captured_ok["market_data_status"])

    def fake_rule_engine_incomplete(**kwargs):
        captured_incomplete["market_data_status"] = kwargs.get("market_data_status")
        return make_rule_advice(captured_incomplete["market_data_status"])

    runner_ok = make_runner(profile, snapshot, holdings)
    monkeypatch.setattr(task_runner_module, "settings", SimpleNamespace(default_analysis_mode="hybrid", enable_rule_engine=True, enable_market_signal=True))
    monkeypatch.setattr(task_runner_module, "analysis_bridge", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr(task_runner_module, "create_market_data_provider", lambda *_args, **_kwargs: Provider(True))
    monkeypatch.setattr(task_runner_module, "generate_personalized_advice", fake_rule_engine_ok)
    run_task(runner_ok)

    runner_incomplete = make_runner(profile, snapshot, holdings)
    monkeypatch.setattr(task_runner_module, "create_market_data_provider", lambda *_args, **_kwargs: Provider(False))
    monkeypatch.setattr(task_runner_module, "generate_personalized_advice", fake_rule_engine_incomplete)
    run_task(runner_incomplete)

    assert captured_ok["market_data_status"] == "ok"
    assert captured_incomplete["market_data_status"] == "incomplete"


def test_blocked_rule_advice_summary_contains_reason_codes(monkeypatch):
    profile, snapshot, holdings = make_context_data()
    runner = make_runner(profile, snapshot, holdings)

    async def fake_analyze(**kwargs):
        del kwargs
        return make_analysis_result()

    blocked_advice = make_rule_advice("disabled")
    blocked_advice.action = "不操作"
    blocked_advice.suitability = "不适合"
    blocked_advice.suggested_amount = 0.0
    blocked_advice.suggested_position_pct = 0.0
    blocked_advice.reason_codes = ["BLACKLISTED_STOCK", "RISK_RULE_BLOCKED"]
    blocked_advice.risk_rule_detail = {
        "blocked": True,
        "action": "不操作",
        "suitability": "不适合",
        "message": "命中黑名单",
        "reason_codes": ["BLACKLISTED_STOCK"],
        "risk_codes": ["RISK_RULE_BLOCKED"],
    }

    monkeypatch.setattr(task_runner_module, "settings", SimpleNamespace(default_analysis_mode="hybrid", enable_rule_engine=True, enable_market_signal=False))
    monkeypatch.setattr(task_runner_module, "analysis_bridge", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr(task_runner_module, "generate_personalized_advice", lambda **kwargs: blocked_advice)

    run_task(runner)

    saved = runner.bitable.saved_advice
    assert saved.suggested_amount == 0.0
    assert saved.suggested_position_pct == 0.0
    assert "- 命中规则：BLACKLISTED_STOCK, RISK_RULE_BLOCKED" in saved.full_report
