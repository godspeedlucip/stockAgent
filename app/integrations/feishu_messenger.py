from __future__ import annotations

import json
import logging
from typing import Optional

from app.config import settings
from app.integrations.feishu_bitable import FeishuAPIError, FeishuAuthClient

logger = logging.getLogger(__name__)


class FeishuMessenger:
    def __init__(self) -> None:
        if not settings.feishu_app_id or not settings.feishu_app_secret:
            raise FeishuAPIError("Missing FEISHU_APP_ID/FEISHU_APP_SECRET")
        self.auth = FeishuAuthClient(settings.feishu_app_id, settings.feishu_app_secret)

    def send_text(self, text: str, *, chat_id: Optional[str] = None, open_id: Optional[str] = None) -> None:
        receive_id_type = settings.feishu_bot_receive_id_type
        receive_id = ""

        if chat_id:
            receive_id_type = "chat_id"
            receive_id = chat_id
        elif open_id:
            receive_id_type = "open_id"
            receive_id = open_id
        elif settings.feishu_bot_default_chat_id:
            receive_id_type = "chat_id"
            receive_id = settings.feishu_bot_default_chat_id

        if not receive_id:
            raise FeishuAPIError("No chat_id/open_id/default chat configured for sending message")

        payload = {
            "receive_id": receive_id,
            "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False),
        }
        self.auth._request_json(
            "POST",
            "/im/v1/messages",
            query={"receive_id_type": receive_id_type},
            payload=payload,
        )
        logger.info("Feishu message sent: receive_id_type=%s", receive_id_type)
