from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
import torch
from datasets import Dataset
from sklearn.model_selection import train_test_split
from transformers import (
    AutoModelForCausalLM,
    AutoTokenizer,
    DataCollatorForLanguageModeling,
    Trainer,
    TrainingArguments,
)
from peft import LoraConfig, TaskType, get_peft_model, prepare_model_for_kbit_training


@dataclass
class TaskConfig:
    task_name: str
    csv_path: str
    text_col: str
    label_col: str
    stock_col: str
    output_dir: str
    prompt_template_path: str
    model_name: str
    max_rows: int = 1000
    max_length: int = 512
    allowed_labels: tuple[int, ...] | None = (1, 2, 3, 4, 5)
    min_text_length: int = 8


@dataclass
class RunConfig:
    num_train_epochs: int = 3
    per_device_train_batch_size: int = 4
    gradient_accumulation_steps: int = 4
    warmup_steps: int = 100
    learning_rate: float = 2e-5
    logging_steps: int = 50
    save_steps: int = 500
    eval_steps: int = 500


def load_prompt_template(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def load_task_dataframe(cfg: TaskConfig) -> pd.DataFrame:
    df = pd.read_csv(cfg.csv_path).head(cfg.max_rows)

    required_cols = [cfg.text_col, cfg.label_col, cfg.stock_col]
    missing_cols = [c for c in required_cols if c not in df.columns]
    if missing_cols:
        raise ValueError(
            f"CSV schema validation failed for {cfg.csv_path}. Missing required columns: {missing_cols}"
        )

    # Standardized cleaning so bad rows are filtered before tokenizer/trainer stage.
    df = df[df[cfg.text_col].notna() & df[cfg.label_col].notna()].copy()
    df[cfg.text_col] = df[cfg.text_col].astype(str).str.strip()
    df = df[df[cfg.text_col].str.len() >= cfg.min_text_length]

    numeric_labels = pd.to_numeric(df[cfg.label_col], errors="coerce")
    if numeric_labels.isna().any():
        bad_examples = df.loc[numeric_labels.isna(), cfg.label_col].head(5).tolist()
        raise ValueError(
            f"CSV schema validation failed for {cfg.csv_path}. "
            f"Non-numeric labels found in column '{cfg.label_col}', examples={bad_examples}"
        )
    df[cfg.label_col] = numeric_labels.astype(int)
    df = df[df[cfg.label_col] != 0]

    if cfg.allowed_labels is not None:
        allowed = set(cfg.allowed_labels)
        invalid_mask = ~df[cfg.label_col].isin(allowed)
        if invalid_mask.any():
            sample = sorted(df.loc[invalid_mask, cfg.label_col].unique().tolist())[:10]
            raise ValueError(
                f"CSV schema validation failed for {cfg.csv_path}. "
                f"Invalid label values in '{cfg.label_col}': {sample}. Allowed={sorted(allowed)}"
            )

    df[cfg.stock_col] = df[cfg.stock_col].fillna("STOCK").astype(str).str.strip().replace("", "STOCK")
    if df.empty:
        raise ValueError(f"CSV schema validation failed for {cfg.csv_path}. No valid rows after cleaning.")
    return df


def render_prompt(template: str, text: str, label: int, stock_symbol: str) -> str:
    return template.format(text=text, label=label, stock_symbol=stock_symbol)


def prepare_dataset(df: pd.DataFrame, cfg: TaskConfig, tokenizer, template: str):
    texts: list[str] = []
    labels: list[int] = []

    for _, row in df.iterrows():
        text = row[cfg.text_col]
        label = int(row[cfg.label_col])
        stock_symbol = row.get(cfg.stock_col, "STOCK")
        if pd.isna(text) or text == "":
            continue
        texts.append(render_prompt(template, text, label, stock_symbol))
        labels.append(label)

    train_texts, eval_texts, train_labels, eval_labels = train_test_split(
        texts, labels, test_size=0.2, random_state=42
    )

    train_dataset = Dataset.from_dict({"text": train_texts, "label": train_labels})
    eval_dataset = Dataset.from_dict({"text": eval_texts, "label": eval_labels})

    pad_token_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id

    def tokenize_function(examples):
        tokenized = tokenizer(
            examples["text"],
            truncation=True,
            padding="max_length",
            max_length=cfg.max_length,
            return_tensors="pt",
        )
        lm_labels = tokenized["input_ids"].clone()

        for i, text in enumerate(examples["text"]):
            marker = "Assistant: "
            marker_pos = text.rfind(marker)
            if marker_pos == -1:
                lm_labels[i, :] = -100
                continue

            answer_start_pos = marker_pos + len(marker)
            input_tokens = tokenizer.encode(text[:answer_start_pos], add_special_tokens=False)
            mask_length = len(input_tokens)
            actual_length = (lm_labels[i] != pad_token_id).sum().item()

            if mask_length <= actual_length:
                lm_labels[i, :mask_length] = -100
            if actual_length < len(lm_labels[i]):
                lm_labels[i, actual_length:] = -100

        tokenized["labels"] = lm_labels
        return tokenized

    train_tokenized = train_dataset.map(tokenize_function, batched=True, remove_columns=train_dataset.column_names)
    eval_tokenized = eval_dataset.map(tokenize_function, batched=True, remove_columns=eval_dataset.column_names)
    return train_tokenized, eval_tokenized


def create_model_and_tokenizer(model_name: str):
    tokenizer = AutoTokenizer.from_pretrained(model_name, trust_remote_code=True)
    tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "left"

    model = AutoModelForCausalLM.from_pretrained(
        model_name,
        torch_dtype=torch.float16,
        device_map="auto",
        trust_remote_code=True,
    )
    model = prepare_model_for_kbit_training(model)

    lora_config = LoraConfig(
        task_type=TaskType.CAUSAL_LM,
        r=16,
        lora_alpha=32,
        lora_dropout=0.1,
        target_modules=["q_proj", "v_proj", "k_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        bias="none",
    )
    model = get_peft_model(model, lora_config)
    model.print_trainable_parameters()
    return model, tokenizer


def train_task(task_cfg: TaskConfig, run_cfg: RunConfig):
    df = load_task_dataframe(task_cfg)
    template = load_prompt_template(task_cfg.prompt_template_path)
    model, tokenizer = create_model_and_tokenizer(task_cfg.model_name)
    train_dataset, eval_dataset = prepare_dataset(df, task_cfg, tokenizer, template)

    args = TrainingArguments(
        output_dir=task_cfg.output_dir,
        num_train_epochs=run_cfg.num_train_epochs,
        per_device_train_batch_size=run_cfg.per_device_train_batch_size,
        gradient_accumulation_steps=run_cfg.gradient_accumulation_steps,
        warmup_steps=run_cfg.warmup_steps,
        learning_rate=run_cfg.learning_rate,
        fp16=True,
        logging_steps=run_cfg.logging_steps,
        save_steps=run_cfg.save_steps,
        eval_steps=run_cfg.eval_steps,
        eval_strategy="steps",
        save_strategy="steps",
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        dataloader_pin_memory=False,
        remove_unused_columns=False,
    )

    trainer = Trainer(
        model=model,
        args=args,
        train_dataset=train_dataset,
        eval_dataset=eval_dataset,
        data_collator=DataCollatorForLanguageModeling(tokenizer=tokenizer, mlm=False),
        tokenizer=tokenizer,
    )

    trainer.train()
    trainer.save_model()
    tokenizer.save_pretrained(task_cfg.output_dir)
