# Data Contract

This project now validates CSV inputs at the training/evaluation entry points.

## Training (`multitask_trainer.py`)

Required columns per task:
- `text_col`
- `label_col`
- `stock_col`

Validation rules:
- Required columns must exist.
- `text_col` must be non-null, trimmed, and length >= `min_text_length`.
- `label_col` must be numeric and non-zero.
- If `allowed_labels` is configured, labels must be in that whitelist.
- `stock_col` is normalized to non-empty string (`"STOCK"` fallback).

## Evaluation (`evaluation_pipeline.py`)

Required columns:
- `date-col`
- `group-col`
- `label-col`
- `pred-col`

Validation rules:
- `label-col` / `pred-col` are coerced to numeric and invalid rows are dropped.
- Labels are filtered by `--allowed-labels` (default `1,2,3,4,5`).
- If no valid rows remain, evaluation fails fast.
