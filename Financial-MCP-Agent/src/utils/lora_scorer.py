"""Local LoRA scorer for news sentiment/risk enrichment."""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from typing import Any

from src.utils.logging_config import setup_logger

logger = setup_logger(__name__)


def _is_truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class LocalLoraConfig:
    enabled: bool
    base_model_path: str
    sentiment_adapter_path: str
    risk_adapter_path: str
    max_new_tokens: int = 8
    load_in_8bit: bool = False


class LocalLoraScorer:
    def __init__(self, cfg: LocalLoraConfig):
        self.cfg = cfg
        self._initialized = False
        self._available = False
        self._lock = threading.Lock()
        self._backends: dict[str, Any] = {}
        self._models: dict[str, Any] = {}
        self._tokenizers: dict[str, Any] = {}

    def _import_backends(self) -> bool:
        try:
            import torch  # noqa: PLC0415
            from peft import PeftModel  # noqa: PLC0415
            from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: PLC0415
        except Exception as e:  # noqa: BLE001
            logger.warning("Local LoRA scorer disabled because dependencies are missing: %s", e)
            return False

        self._backends = {
            "torch": torch,
            "AutoTokenizer": AutoTokenizer,
            "AutoModelForCausalLM": AutoModelForCausalLM,
            "PeftModel": PeftModel,
        }
        return True

    def _build_prompt(self, task: str, text: str, stock_symbol: str) -> str:
        if task == "sentiment":
            return f"""System: You are a financial sentiment expert. Score 1-5 where 1 is negative and 5 is positive.

User: News to Stock Symbol -- AAPL: Apple (AAPL) increase 22%
Assistant: 5

User: News to Stock Symbol -- AAPL: Apple (AAPL) price decreased 30%
Assistant: 1

User: News to Stock Symbol -- AAPL: Apple (AAPL) announced iPhone 15
Assistant: 4

User: News to Stock Symbol -- {stock_symbol}: {text}
Assistant:"""

        return f"""System: You are a financial risk expert. Score risk 1-5 where 1 is very low risk and 5 is very high risk.

User: News to Stock Symbol -- AAPL: Apple (AAPL) increases 22%
Assistant: 3

User: News to Stock Symbol -- AAPL: Apple (AAPL) price decreased 30%
Assistant: 4

User: News to Stock Symbol -- AAPL: Apple (AAPL) announced iPhone 15
Assistant: 3

User: News to Stock Symbol -- {stock_symbol}: {text}
Assistant:"""

    def _extract_score(self, output_text: str) -> int | None:
        candidate = output_text.split("Assistant:")[-1].strip()
        m = re.search(r"\b([1-5])\b", candidate)
        if m:
            return int(m.group(1))
        m = re.search(r"\b([1-5])\b", output_text)
        if m:
            return int(m.group(1))
        return None

    def _load_one(self, task: str, adapter_path: str) -> bool:
        torch = self._backends["torch"]
        AutoTokenizer = self._backends["AutoTokenizer"]
        AutoModelForCausalLM = self._backends["AutoModelForCausalLM"]
        PeftModel = self._backends["PeftModel"]

        try:
            try:
                tokenizer = AutoTokenizer.from_pretrained(adapter_path)
            except Exception:
                tokenizer = AutoTokenizer.from_pretrained(self.cfg.base_model_path)
            if tokenizer.pad_token is None:
                tokenizer.pad_token = tokenizer.eos_token

            model_kwargs: dict[str, Any] = {"device_map": "auto", "trust_remote_code": True}
            if self.cfg.load_in_8bit:
                model_kwargs["load_in_8bit"] = True
            else:
                model_kwargs["torch_dtype"] = torch.float16 if torch.cuda.is_available() else torch.float32

            base_model = AutoModelForCausalLM.from_pretrained(self.cfg.base_model_path, **model_kwargs)
            model = PeftModel.from_pretrained(base_model, adapter_path)
            model.eval()
            self._models[task] = model
            self._tokenizers[task] = tokenizer
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed loading LoRA task=%s adapter=%s: %s", task, adapter_path, e)
            return False

    def _ensure_initialized(self) -> bool:
        if self._initialized:
            return self._available

        with self._lock:
            if self._initialized:
                return self._available

            if not self.cfg.enabled:
                self._available = False
                self._initialized = True
                return False

            required_paths = [self.cfg.base_model_path, self.cfg.sentiment_adapter_path, self.cfg.risk_adapter_path]
            if not all(required_paths):
                logger.warning("Local LoRA scorer disabled because required paths are missing in .env.")
                self._available = False
                self._initialized = True
                return False

            if not self._import_backends():
                self._available = False
                self._initialized = True
                return False

            sent_ok = self._load_one("sentiment", self.cfg.sentiment_adapter_path)
            risk_ok = self._load_one("risk", self.cfg.risk_adapter_path)

            self._available = bool(sent_ok and risk_ok)
            self._initialized = True
            if self._available:
                logger.info("Local LoRA scorer initialized successfully.")
            else:
                logger.warning("Local LoRA scorer initialization failed, fallback to no-score mode.")
            return self._available

    def _predict(self, task: str, text: str, stock_symbol: str) -> int | None:
        if not self._ensure_initialized():
            return None

        tokenizer = self._tokenizers.get(task)
        model = self._models.get(task)
        if tokenizer is None or model is None:
            return None

        prompt = self._build_prompt(task=task, text=text, stock_symbol=stock_symbol)
        inputs = tokenizer(prompt, return_tensors="pt", truncation=True, max_length=512)
        inputs = {k: v.to(model.device) for k, v in inputs.items()}

        torch = self._backends["torch"]
        with torch.no_grad():
            outputs = model.generate(
                **inputs,
                do_sample=False,
                max_new_tokens=self.cfg.max_new_tokens,
                temperature=0.1,
                pad_token_id=tokenizer.eos_token_id,
            )
        decoded = tokenizer.decode(outputs[0], skip_special_tokens=True)
        return self._extract_score(decoded)

    def score_news(self, text: str, stock_symbol: str = "STOCK") -> dict[str, int | None]:
        if not text or not text.strip():
            return {"sentiment": None, "risk": None}
        sentiment = self._predict("sentiment", text, stock_symbol)
        risk = self._predict("risk", text, stock_symbol)
        return {"sentiment": sentiment, "risk": risk}


_SCORER: LocalLoraScorer | None = None
_SCORER_LOCK = threading.Lock()


def get_local_lora_scorer() -> LocalLoraScorer | None:
    global _SCORER
    if _SCORER is not None:
        return _SCORER

    with _SCORER_LOCK:
        if _SCORER is not None:
            return _SCORER

        cfg = LocalLoraConfig(
            enabled=_is_truthy(os.getenv("USE_LOCAL_LORA_SCORER", "false")),
            base_model_path=os.getenv("QWEN_BASE_MODEL_PATH", "").strip(),
            sentiment_adapter_path=os.getenv("QWEN_SENTIMENT_ADAPTER_PATH", "").strip(),
            risk_adapter_path=os.getenv("QWEN_RISK_ADAPTER_PATH", "").strip(),
            max_new_tokens=int(os.getenv("QWEN_LORA_MAX_NEW_TOKENS", "8")),
            load_in_8bit=_is_truthy(os.getenv("QWEN_LORA_LOAD_IN_8BIT", "false")),
        )
        _SCORER = LocalLoraScorer(cfg)
        return _SCORER
