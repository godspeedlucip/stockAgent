from __future__ import annotations

import argparse
from dataclasses import asdict
from pathlib import Path

from multitask_trainer import RunConfig, TaskConfig, load_task_dataframe, train_task


def parse_args():
    parser = argparse.ArgumentParser(description="Unified multi-task trainer with fail-fast data validation")
    parser.add_argument("--model-name", required=True, help="Base model path/name, e.g. /root/code/Finance/Qwen")
    parser.add_argument("--max-rows", type=int, default=1000)
    parser.add_argument("--max-length", type=int, default=512)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--grad-acc", type=int, default=4)
    parser.add_argument("--lr", type=float, default=2e-5)
    return parser.parse_args()


def build_tasks(args) -> list[TaskConfig]:
    return [
        TaskConfig(
            task_name="sentiment",
            csv_path="nasdaq_news_sentiment/sentiment_deepseek_new_cleaned_nasdaq_news_full.csv",
            text_col="Lsa_summary",
            label_col="sentiment_deepseek",
            stock_col="Stock_symbol",
            output_dir="./qwen_sentiment_model",
            prompt_template_path="prompts/training/sentiment_template.txt",
            model_name=args.model_name,
            max_rows=args.max_rows,
            max_length=args.max_length,
            allowed_labels=(1, 2, 3, 4, 5),
        ),
        TaskConfig(
            task_name="risk",
            csv_path="risk_nasdaq/risk_deepseek_cleaned_nasdaq_news_full.csv",
            text_col="Lsa_summary",
            label_col="risk_deepseek",
            stock_col="Stock_symbol",
            output_dir="./qwen_risk_model",
            prompt_template_path="prompts/training/risk_template.txt",
            model_name=args.model_name,
            max_rows=args.max_rows,
            max_length=args.max_length,
            allowed_labels=(1, 2, 3, 4, 5),
        ),
    ]


def preflight_validate(tasks: list[TaskConfig]) -> None:
    """
    Fail-fast: validate every task schema and cleaning constraints before any training starts.
    """
    errors: list[str] = []
    for task in tasks:
        try:
            df = load_task_dataframe(task)
            print(f"[OK] {task.task_name}: rows={len(df)} config={asdict(task)}")
        except Exception as exc:
            errors.append(f"[FAILED] {task.task_name}: {exc}")

    if errors:
        detail = "\n".join(errors)
        raise RuntimeError(f"Preflight validation failed. Fix data contract violations first:\n{detail}")


def build_run_config(args) -> RunConfig:
    return RunConfig(
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_acc,
        learning_rate=args.lr,
    )


def main():
    args = parse_args()
    Path("training_runs").mkdir(parents=True, exist_ok=True)

    tasks = build_tasks(args)
    run_cfg = build_run_config(args)

    preflight_validate(tasks)

    for task in tasks:
        print(f"\n===== Training task: {task.task_name} =====")
        train_task(task, run_cfg)

    print("\nAll tasks finished.")
    print("Use evaluation_pipeline.py to generate metrics.json and group_metrics.csv per task.")


if __name__ == "__main__":
    main()
