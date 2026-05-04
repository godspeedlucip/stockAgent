from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    feishu_app_id: str
    feishu_app_secret: str
    feishu_bitable_app_token: str
    feishu_table_user_profile: str
    feishu_table_account_snapshot: str
    feishu_table_holdings: str
    feishu_table_analysis_tasks: str
    feishu_table_strategy_advice: str
    feishu_bot_receive_id_type: str
    feishu_bot_default_chat_id: str
    feishu_enable_signature_check: bool
    feishu_event_encrypt_key: str
    feishu_event_verify_token: str
    default_analysis_mode: str
    financial_agent_root: str
    enable_rule_engine: bool
    enable_market_signal: bool
    market_data_provider: str
    market_data_timeout_sec: int
    market_data_cache_quote_ttl_sec: int
    market_data_cache_kline_ttl_sec: int



def _env(name: str, default: str = "") -> str:
    value = os.getenv(name, default)
    return value.strip() if isinstance(value, str) else default



def _to_bool(raw: str, default: bool = False) -> bool:
    if not raw:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _to_int(raw: str, default: int) -> int:
    if raw is None:
        return default
    text = str(raw).strip()
    if not text:
        return default
    try:
        return int(text)
    except ValueError:
        return default



def load_settings() -> Settings:
    try:
        project_root = Path(__file__).resolve().parents[1]
        default_agent_root = str(project_root / "Financial-MCP-Agent")
    except Exception:
        default_agent_root = "/app/Financial-MCP-Agent"
    return Settings(
        feishu_app_id=_env("FEISHU_APP_ID"),
        feishu_app_secret=_env("FEISHU_APP_SECRET"),
        feishu_bitable_app_token=_env("FEISHU_BITABLE_APP_TOKEN"),
        feishu_table_user_profile=_env("FEISHU_TABLE_USER_PROFILE"),
        feishu_table_account_snapshot=_env("FEISHU_TABLE_ACCOUNT_SNAPSHOT"),
        feishu_table_holdings=_env("FEISHU_TABLE_HOLDINGS"),
        feishu_table_analysis_tasks=_env("FEISHU_TABLE_ANALYSIS_TASKS"),
        feishu_table_strategy_advice=_env("FEISHU_TABLE_STRATEGY_ADVICE"),
        feishu_bot_receive_id_type=_env("FEISHU_BOT_RECEIVE_ID_TYPE", "chat_id"),
        feishu_bot_default_chat_id=_env("FEISHU_BOT_DEFAULT_CHAT_ID"),
        feishu_enable_signature_check=_to_bool(_env("FEISHU_ENABLE_SIGNATURE_CHECK", "0"), False),
        feishu_event_encrypt_key=_env("FEISHU_EVENT_ENCRYPT_KEY"),
        feishu_event_verify_token=_env("FEISHU_EVENT_VERIFY_TOKEN"),
        default_analysis_mode=_env("DEFAULT_ANALYSIS_MODE", "hybrid"),
        financial_agent_root=_env("FINANCIAL_AGENT_ROOT", default_agent_root),
        enable_rule_engine=_to_bool(_env("ENABLE_RULE_ENGINE", "0"), False),
        enable_market_signal=_to_bool(_env("ENABLE_MARKET_SIGNAL", "0"), False),
        market_data_provider=_env("MARKET_DATA_PROVIDER", "stub").lower(),
        market_data_timeout_sec=_to_int(_env("MARKET_DATA_TIMEOUT_SEC", "5"), 5),
        market_data_cache_quote_ttl_sec=_to_int(_env("MARKET_DATA_CACHE_QUOTE_TTL_SEC", "30"), 30),
        market_data_cache_kline_ttl_sec=_to_int(_env("MARKET_DATA_CACHE_KLINE_TTL_SEC", "600"), 600),
    )


settings = load_settings()
