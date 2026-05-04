from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


@dataclass
class ScoreCalibration:
    task: str
    slope: float = 1.0
    intercept: float = 0.0

    def apply(self, raw_score: int) -> int:
        calibrated = self.slope * float(raw_score) + self.intercept
        return max(1, min(5, int(round(calibrated))))


def extract_json_object(text: str) -> dict[str, Any] | None:
    text = text.strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
        if isinstance(data, dict):
            return data
    except Exception:
        return None
    return None


def parse_score_payload(text: str) -> dict[str, Any] | None:
    payload = extract_json_object(text)
    if not payload:
        return None
    score = payload.get("score")
    if not isinstance(score, int):
        return None
    if score < 1 or score > 5:
        return None
    return payload


def fallback_parse_score(text: str) -> int | None:
    match = re.search(r"\b([1-5])\b", text)
    if not match:
        return None
    return int(match.group(1))
