from __future__ import annotations

import re
from typing import Dict, Optional

from pydantic import BaseModel


class ParsedCommand(BaseModel):
    stock_code: Optional[str] = None
    stock_name: Optional[str] = None
    intent_type: str = "诊股"


DEFAULT_STOCK_NAME_MAP: Dict[str, str] = {
    "贵州茅台": "600519",
    "宁德时代": "300750",
    "中国平安": "601318",
    "招商银行": "600036",
    "五粮液": "000858",
    "比亚迪": "002594",
}



def normalize_stock_code(stock_code: str | None) -> str | None:
    if not stock_code:
        return None
    code = stock_code.replace("sh.", "").replace("sz.", "").strip()
    if re.fullmatch(r"\d{6}", code):
        return code
    return None



def _guess_intent(text: str) -> str:
    if any(k in text for k in ("加仓", "补仓")):
        return "加仓"
    if any(k in text for k in ("减仓", "止盈", "卖出")):
        return "减仓"
    if any(k in text for k in ("买", "建仓", "买入")):
        return "买入"
    if any(k in text for k in ("观察", "看看", "跟踪")):
        return "观察"
    return "诊股"



def parse_command(text: str, stock_name_map: Optional[Dict[str, str]] = None) -> ParsedCommand:
    content = (text or "").strip()
    if not content:
        return ParsedCommand()

    name_map = dict(DEFAULT_STOCK_NAME_MAP)
    if stock_name_map:
        name_map.update({k: v for k, v in stock_name_map.items() if k and v})

    code_match = re.search(r"(?<!\d)(\d{6})(?!\d)", content)
    stock_code = code_match.group(1) if code_match else None

    stock_name = None
    for name in sorted(name_map.keys(), key=len, reverse=True):
        if name and name in content:
            stock_name = name
            stock_code = stock_code or normalize_stock_code(name_map[name])
            break

    if not stock_name and code_match:
        prefix_name = re.search(r"(?:分析|看看|加仓|买入|诊股|观察)\s*([\u4e00-\u9fa5]{2,8})", content)
        if prefix_name:
            stock_name = prefix_name.group(1)

    return ParsedCommand(stock_code=normalize_stock_code(stock_code), stock_name=stock_name, intent_type=_guess_intent(content))
