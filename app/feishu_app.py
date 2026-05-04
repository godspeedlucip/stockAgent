from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, Optional

from fastapi import BackgroundTasks, FastAPI
from pydantic import BaseModel

from app.integrations.feishu_bitable import FeishuAPIError
from app.integrations.feishu_messenger import FeishuMessenger
from app.services.task_runner import get_task_runner

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

app = FastAPI(title="Feishu Stock Assistant MVP")

_EVENT_CACHE: Dict[str, float] = {}
_EVENT_TTL_SECONDS = 600


class FeishuEventEnvelope(BaseModel):
    schema: Optional[str] = None
    challenge: Optional[str] = None
    header: Optional[Dict[str, Any]] = None
    event: Optional[Dict[str, Any]] = None
    type: Optional[str] = None



def _cleanup_event_cache() -> None:
    now = time.time()
    stale_keys = [event_id for event_id, ts in _EVENT_CACHE.items() if now - ts > _EVENT_TTL_SECONDS]
    for event_id in stale_keys:
        _EVENT_CACHE.pop(event_id, None)



def _is_duplicate_event(event_id: str) -> bool:
    if not event_id:
        return False
    _cleanup_event_cache()
    if event_id in _EVENT_CACHE:
        return True
    _EVENT_CACHE[event_id] = time.time()
    return False



def _extract_message_text(event_payload: Dict[str, Any]) -> str:
    message = event_payload.get("message", {}) if isinstance(event_payload, dict) else {}
    content = message.get("content", "")
    if not content:
        return ""
    try:
        parsed = json.loads(content)
        if isinstance(parsed, dict):
            return str(parsed.get("text", "")).strip()
    except json.JSONDecodeError:
        pass
    return str(content).strip()



def _extract_sender_open_id(event_payload: Dict[str, Any]) -> str:
    sender = event_payload.get("sender", {})
    sender_id = sender.get("sender_id", {})
    return str(sender_id.get("open_id", "")).strip()



def _extract_chat_id(event_payload: Dict[str, Any]) -> str:
    message = event_payload.get("message", {}) if isinstance(event_payload, dict) else {}
    return str(message.get("chat_id", "")).strip()



def _extract_message_id(event_payload: Dict[str, Any]) -> str:
    message = event_payload.get("message", {}) if isinstance(event_payload, dict) else {}
    return str(message.get("message_id", "")).strip()


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/feishu/events")
async def feishu_events(envelope: FeishuEventEnvelope, background_tasks: BackgroundTasks) -> Dict[str, Any]:
    # TODO: Enable Feishu signature/timestamp/nonces verification before production rollout.
    if envelope.type == "url_verification" and envelope.challenge:
        return {"challenge": envelope.challenge}
    if envelope.challenge and not envelope.event:
        return {"challenge": envelope.challenge}

    header = envelope.header or {}
    event_id = str(header.get("event_id", "")).strip()
    if event_id and _is_duplicate_event(event_id):
        logger.info("duplicate feishu event ignored: %s", event_id)
        return {"code": 0}

    event = envelope.event or {}
    event_type = header.get("event_type")
    if event_type and event_type != "im.message.receive_v1":
        return {"code": 0}

    open_id = _extract_sender_open_id(event)
    chat_id = _extract_chat_id(event)
    message_id = _extract_message_id(event)
    user_query = _extract_message_text(event)

    if not open_id or not user_query:
        return {"code": 0}

    try:
        messenger = FeishuMessenger()
        messenger.send_text("已接收，正在分析（通常需要30-90秒）", chat_id=chat_id, open_id=open_id)
    except FeishuAPIError:
        logger.exception("failed to send ack message")

    try:
        runner = get_task_runner()
    except Exception as exc:  # noqa: BLE001
        logger.exception("task runner init failed: %s", exc)
        try:
            messenger = FeishuMessenger()
            messenger.send_text(f"系统配置异常，任务未启动：{exc}", chat_id=chat_id, open_id=open_id)
        except FeishuAPIError:
            logger.exception("failed to send init-failure message")
        return {"code": 0}

    background_tasks.add_task(
        runner.process_analysis_task,
        feishu_open_id=open_id,
        chat_id=chat_id,
        message_id=message_id,
        user_query=user_query,
    )
    return {"code": 0}
