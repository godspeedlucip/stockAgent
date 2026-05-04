from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field


app = FastAPI(title="Feishu Stock Assistant API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class StockQueryRequest(BaseModel):
    stockCode: str = Field(..., min_length=1, description="股票代码")


class StockQueryResponse(BaseModel):
    markdown: str


def run_stock_assistant(stock_code: str) -> str:
    # TODO: 在这里替换为你真实的 Feishu/大模型调用逻辑。
    return (
        f"# 股票分析结果\n\n"
        f"- 股票代码：`{stock_code}`\n"
        f"- 信号：`示例信号（请接入真实策略）`\n"
        f"- 说明：当前接口已打通，下一步只需替换 `run_stock_assistant`。\n"
    )


@app.post("/api/stock-assistant", response_model=StockQueryResponse)
async def stock_assistant(payload: StockQueryRequest) -> StockQueryResponse:
    stock_code = payload.stockCode.strip()
    if not stock_code:
        raise HTTPException(status_code=400, detail="stockCode 不能为空")

    markdown = run_stock_assistant(stock_code)
    return StockQueryResponse(markdown=markdown)

