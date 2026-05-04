"""Finance Advance — Web Frontend Server"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# Project root for importing Financial-MCP-Agent and app modules
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "Financial-MCP-Agent"))

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

# Load Feishu .env so app.config.settings can pick up FEISHU_* vars
_feishu_env = PROJECT_ROOT / "feishu" / ".env"
if _feishu_env.exists():
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=str(_feishu_env), override=True)
    logger.info("Loaded Feishu .env from %s", _feishu_env)

app = FastAPI(title="Finance Advance Web")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = Path(__file__).resolve().parent


# ── Pydantic models ──────────────────────────────────────────

class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, description="用户问题")
    feishu_open_id: Optional[str] = Field(None, description="飞书用户 open_id，用于个性化分析")


class ChatResponse(BaseModel):
    markdown: str
    status: str


class UserItem(BaseModel):
    feishu_open_id: str
    nickname: str


# ── Demo fallback ────────────────────────────────────────────

def _get_demo_report(question: str, reason: str = "") -> str:
    note = ""
    if reason:
        note = f"\n> 原因: _{reason}_\n"
    return f"""# 股票分析演示报告

> 查询: _{question}_
> 模式: 演示模式（未连接真实分析引擎）{note}
---

## 市场概览

当前市场整体呈现 **震荡上行** 格局，成交量温和放大。

## 技术面分析

| 指标 | 数值 | 信号 |
|------|------|------|
| MA5 | 1850.32 | 金叉 ↑ |
| MA20 | 1820.15 | 支撑 |
| MACD | 0.85 | 多头 |
| RSI(14) | 58.3 | 中性 |

## 基本面分析

- **盈利能力**: 净利润同比增长 12.5%，超出市场预期
- **估值水平**: 当前 PE 25.3x，处于历史 40% 分位
- **现金流**: 经营活动现金流充裕，自由现金流覆盖率达 1.8x

## 风险提示

1. 宏观经济不确定性可能影响下游需求
2. 行业竞争加剧，毛利率存在下行压力
3. 政策监管变化带来的合规成本上升

---

> ⚠️ 以上为演示数据，不构成投资建议。配置 `.env` 中的 API 密钥即可获得真实分析报告。
"""


# ── API routes ───────────────────────────────────────────────

@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.get("/api/users", response_model=list[UserItem])
async def list_users():
    """List all Feishu users available for personalized analysis."""
    try:
        from app.integrations.feishu_bitable import FeishuBitableClient
        client = FeishuBitableClient()
        profiles = client.list_user_profiles()
        return [UserItem(feishu_open_id=p.feishu_open_id, nickname=p.nickname) for p in profiles]
    except ImportError as e:
        logger.warning("Cannot load Feishu users — import error: %s", e)
        return []
    except Exception as e:
        logger.exception("Failed to list Feishu users: %s", e)
        return []


@app.post("/api/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest) -> ChatResponse:
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")

    feishu_open_id = (payload.feishu_open_id or "").strip() or None

    # ── Path A: Personalized analysis with Feishu user data ──
    if feishu_open_id:
        try:
            from dotenv import load_dotenv
            _load_agent_env()

            api_key = os.getenv("OPENAI_COMPATIBLE_API_KEY", "")
            if not api_key:
                return ChatResponse(
                    markdown=_get_demo_report(question, "API 密钥未配置"),
                    status="demo",
                )

            from app.integrations.feishu_bitable import FeishuBitableClient
            from app.schemas.user_context import build_user_investment_context
            from app.services.portfolio_constraints import evaluate_portfolio_constraints
            from app.services.analysis_bridge import analysis_bridge
            from app.strategy.market_data_provider import normalize_a_share_code

            # Extract stock info from the question (mirrors main.py logic)
            stock_code, stock_name = _extract_stock_info(question)

            bitable = FeishuBitableClient()

            # 1. Load user profile
            user_profile = bitable.get_user_profile_by_open_id(feishu_open_id)
            if not user_profile:
                return ChatResponse(
                    markdown=f"未找到用户 (open_id={feishu_open_id})，请检查飞书用户画像表。",
                    status="error",
                )

            # 2. Load latest account snapshot
            snapshot = bitable.get_latest_account_snapshot(user_profile.user_id)
            if not snapshot:
                snapshot = None  # proceed without snapshot

            # 3. Load holdings
            holdings = []
            if snapshot:
                holdings = bitable.get_holdings_by_snapshot(snapshot.snapshot_id)

            # 4. Build user context
            user_context = build_user_investment_context(
                profile=user_profile,
                snapshot=snapshot,
                holdings=holdings,
                target_stock_code=stock_code or "",
                target_stock_name=stock_name or "",
            )

            # 5. Evaluate constraints
            constraint_result = evaluate_portfolio_constraints(user_context, stock_code or "")

            # 6. Run personalized analysis
            logger.info("Personalized analysis for user=%s, query=%s, code=%s", feishu_open_id, question, stock_code)
            result = await analysis_bridge.analyze(
                stock_code=stock_code or "",
                stock_name=stock_name or "",
                user_query=question,
                intent_type="mixed",
                user_context=user_context,
                constraint_result=constraint_result,
                analysis_mode="hybrid",
            )

            return ChatResponse(markdown=result.full_report, status="personalized")

        except ImportError as e:
            logger.warning("Personalized analysis — import failed: %s", e)
            return ChatResponse(
                markdown=_get_demo_report(question, f"缺少依赖: {e}"),
                status="demo",
            )
        except Exception as e:
            logger.exception("Personalized analysis failed: %s", e)
            return ChatResponse(
                markdown=f"个性化分析出错: {e}",
                status="error",
            )

    # ── Path B: Generic analysis (no user context) ───────────
    try:
        _load_agent_env()

        api_key = os.getenv("OPENAI_COMPATIBLE_API_KEY", "")
        base_url = os.getenv("OPENAI_COMPATIBLE_BASE_URL", "")
        model = os.getenv("OPENAI_COMPATIBLE_MODEL", "")

        if api_key and base_url and model:
            logger.info("Real analysis mode for: %s", question)
            from src.main import run_analysis_workflow

            final_state = await run_analysis_workflow(user_query=question)
            data = final_state.get("data", {}) if final_state else {}
            report = data.get("final_report", "")
            if report:
                return ChatResponse(markdown=str(report), status="ok")
            else:
                return ChatResponse(
                    markdown="_分析流程完成，但未能生成报告。请检查日志。_",
                    status="warning",
                )
        else:
            logger.warning("Demo mode — API keys not configured")
            return ChatResponse(
                markdown=_get_demo_report(question, "API 密钥未配置，请在 Financial-MCP-Agent/.env 中设置"),
                status="demo",
            )
    except ImportError as e:
        logger.warning("Demo mode — import failed: %s", e)
        return ChatResponse(
            markdown=_get_demo_report(question, f"缺少依赖: {e}"),
            status="demo",
        )
    except Exception as e:
        logger.exception("Analysis workflow failed: %s", e)
        return ChatResponse(
            markdown=f"分析过程出错: {e}",
            status="error",
        )


# ── Helpers ──────────────────────────────────────────────────

def _extract_stock_info(query: str) -> tuple:
    """Extract stock code and company name from user query. Mirrors main.py logic."""
    import re
    stock_code = None
    company_name = None
    m_code = re.search(r"\b(\d{6})\b", query)
    if m_code:
        stock_code = m_code.group(1)
    patterns = [
        r"分析\s*([^\d\(\)\s]{2,})\s*\(?\d{6}\)?",
        r"([^\d\(\)\s]{2,})\s*\(?\d{6}\)?\s*(?:股票|个股)?",
        r"(?:股票|个股)\s*([^\d\(\)\s]{2,})",
    ]
    for p in patterns:
        m = re.search(p, query)
        if m:
            company_name = m.group(1).strip()
            break
    # Normalize code
    if stock_code:
        if not stock_code.startswith(("sh.", "sz.")):
            if stock_code.startswith("6"):
                stock_code = f"sh.{stock_code}"
            elif stock_code.startswith(("0", "3")):
                stock_code = f"sz.{stock_code}"
    return stock_code, company_name


def _load_agent_env():
    """Load Financial-MCP-Agent .env if not already loaded."""
    from dotenv import load_dotenv
    env_file = PROJECT_ROOT / "Financial-MCP-Agent" / ".env"
    if env_file.exists():
        load_dotenv(dotenv_path=str(env_file), override=True)
    else:
        load_dotenv()


# ── Static files ─────────────────────────────────────────────
app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="static")


def main():
    import uvicorn
    host = os.getenv("UVICORN_HOST", "127.0.0.1")
    port = int(os.getenv("UVICORN_PORT", "8001"))
    uvicorn.run("server:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
