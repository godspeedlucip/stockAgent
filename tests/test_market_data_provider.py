from __future__ import annotations

import statistics
from types import SimpleNamespace

import app.strategy.market_data_provider as market_data_provider
from app.strategy.market_data_provider import (
    StubMarketDataProvider,
    build_stock_signal_from_market_data,
    create_market_data_provider,
    normalize_a_share_code,
)


def _build_kline(days: int) -> list[dict]:
    return [
        {
            "date": f"2026-01-{(idx % 28) + 1:02d}",
            "open": float(idx),
            "high": float(idx + 1),
            "low": float(idx - 1),
            "close": float(idx),
            "volume": 100000 + idx,
        }
        for idx in range(1, days + 1)
    ]


def test_normalize_a_share_code_extended_formats():
    assert normalize_a_share_code("600519") == "sh.600519"
    assert normalize_a_share_code("SH600519") == "sh.600519"
    assert normalize_a_share_code("sh.600519") == "sh.600519"
    assert normalize_a_share_code("000001") == "sz.000001"
    assert normalize_a_share_code("SZ000001") == "sz.000001"
    assert normalize_a_share_code("sz.000001") == "sz.000001"


def test_build_stock_signal_from_kline_metrics():
    kline = _build_kline(60)
    quote = {"stock_code": "sh.600519", "current_price": 60.0, "price_change_pct_1d": 0.02}

    signal = build_stock_signal_from_market_data("600519", quote, kline)

    assert signal.data_complete is True
    assert signal.ma5 == 58.0
    assert signal.ma20 == 50.5
    assert signal.ma60 == 30.5
    assert signal.price_change_pct_5d == round(60.0 / 55.0 - 1.0, 6)
    assert signal.price_change_pct_20d == round(60.0 / 40.0 - 1.0, 6)
    expected_returns = [(float(x + 1) / float(x) - 1.0) for x in range(40, 60)]
    assert signal.volatility_20d == round(statistics.stdev(expected_returns), 6)
    assert signal.drawdown_60d_pct == 0.0


def test_build_stock_signal_with_insufficient_kline_should_degrade():
    kline = _build_kline(30)
    signal = build_stock_signal_from_market_data("000001", None, kline)

    assert signal.data_complete is False
    assert signal.timing_signal
    assert 0.0 <= signal.signal_confidence <= 1.0


def test_create_market_data_provider_stub_mode_does_not_init_real(monkeypatch):
    called = {"real_init": False}

    class FakeRealProvider:
        def __init__(self, **kwargs):
            del kwargs
            called["real_init"] = True

    monkeypatch.setattr(market_data_provider, "RealMarketDataProvider", FakeRealProvider)
    provider = create_market_data_provider(
        SimpleNamespace(
            market_data_provider="stub",
            market_data_timeout_sec=5,
            market_data_cache_quote_ttl_sec=30,
            market_data_cache_kline_ttl_sec=600,
        )
    )

    assert isinstance(provider, StubMarketDataProvider)
    assert called["real_init"] is False


def test_create_market_data_provider_real_init_failure_fallback_stub(monkeypatch):
    class BrokenRealProvider:
        def __init__(self, **kwargs):
            del kwargs
            raise RuntimeError("init failed")

    monkeypatch.setattr(market_data_provider, "RealMarketDataProvider", BrokenRealProvider)
    provider = create_market_data_provider(
        SimpleNamespace(
            market_data_provider="real",
            market_data_timeout_sec=5,
            market_data_cache_quote_ttl_sec=30,
            market_data_cache_kline_ttl_sec=600,
        )
    )

    assert isinstance(provider, StubMarketDataProvider)
