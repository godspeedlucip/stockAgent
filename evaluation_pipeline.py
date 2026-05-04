from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score


def parse_args():
    parser = argparse.ArgumentParser(description="Offline evaluation pipeline")
    parser.add_argument("--csv", required=True, help="input labeled csv")
    parser.add_argument("--date-col", default="Date")
    parser.add_argument("--group-col", default="Stock_symbol")
    parser.add_argument("--label-col", required=True)
    parser.add_argument("--pred-col", required=True)
    parser.add_argument("--out-dir", default="evaluation_reports")
    parser.add_argument("--time-split", default="0.8", help="float ratio or YYYY-MM-DD")
    parser.add_argument("--allowed-labels", default="1,2,3,4,5", help="comma-separated label whitelist")
    return parser.parse_args()


def split_by_time(df: pd.DataFrame, date_col: str, split: str):
    frame = df.copy()
    frame[date_col] = pd.to_datetime(frame[date_col], errors="coerce")
    frame = frame.sort_values(date_col)
    frame = frame[frame[date_col].notna()]

    try:
        ratio = float(split)
        idx = max(1, int(len(frame) * ratio))
        boundary = frame.iloc[idx - 1][date_col]
    except ValueError:
        boundary = pd.to_datetime(split)

    train = frame[frame[date_col] <= boundary]
    test = frame[frame[date_col] > boundary]
    return train, test, str(boundary.date())


def grouped_metrics(df: pd.DataFrame, group_col: str, y_true: str, y_pred: str):
    rows = []
    for group, gdf in df.groupby(group_col):
        if len(gdf) < 2:
            continue
        rows.append(
            {
                "group": group,
                "count": len(gdf),
                "accuracy": accuracy_score(gdf[y_true], gdf[y_pred]),
                "macro_f1": f1_score(gdf[y_true], gdf[y_pred], average="macro"),
            }
        )
    return pd.DataFrame(rows).sort_values(["macro_f1", "count"], ascending=[False, False]) if rows else pd.DataFrame()


def main():
    args = parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(args.csv)
    needed_cols = [args.date_col, args.group_col, args.label_col, args.pred_col]
    missing = [c for c in needed_cols if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns: {missing}")

    eval_df = df.dropna(subset=[args.label_col, args.pred_col]).copy()
    eval_df[args.label_col] = pd.to_numeric(eval_df[args.label_col], errors="coerce")
    eval_df[args.pred_col] = pd.to_numeric(eval_df[args.pred_col], errors="coerce")
    eval_df = eval_df.dropna(subset=[args.label_col, args.pred_col]).copy()
    eval_df[args.label_col] = eval_df[args.label_col].astype(int)
    eval_df[args.pred_col] = eval_df[args.pred_col].astype(int)

    allowed_labels = {int(x.strip()) for x in args.allowed_labels.split(",") if x.strip()}
    eval_df = eval_df[
        eval_df[args.label_col].isin(allowed_labels) & eval_df[args.pred_col].isin(allowed_labels)
    ].copy()
    if eval_df.empty:
        raise ValueError("No valid evaluation rows after schema cleaning/label filtering.")

    train, test, boundary = split_by_time(eval_df, args.date_col, args.time_split)

    y_true = test[args.label_col]
    y_pred = test[args.pred_col]

    metrics = {
        "time_boundary": boundary,
        "train_rows": int(len(train)),
        "test_rows": int(len(test)),
        "accuracy": float(accuracy_score(y_true, y_pred)) if len(test) else 0.0,
        "macro_f1": float(f1_score(y_true, y_pred, average="macro")) if len(test) else 0.0,
        "labels": sorted(allowed_labels),
        "confusion_matrix": confusion_matrix(y_true, y_pred, labels=sorted(allowed_labels)).tolist() if len(test) else [],
        "classification_report": classification_report(
            y_true,
            y_pred,
            labels=sorted(allowed_labels),
            output_dict=True,
            zero_division=0,
        )
        if len(test)
        else {},
    }

    group_df = grouped_metrics(test, args.group_col, args.label_col, args.pred_col)
    if not group_df.empty:
        group_df.to_csv(out_dir / "group_metrics.csv", index=False)

    with open(out_dir / "metrics.json", "w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2)

    label_list = metrics["labels"]
    n = len(label_list)
    cm = np.array(metrics["confusion_matrix"], dtype=int) if metrics["confusion_matrix"] else np.zeros((n, n), dtype=int)
    cm_md = "|true\\pred|" + "|".join(str(v) for v in label_list) + "|\n"
    cm_md += "|---|" + "|".join("---:" for _ in label_list) + "|\n"
    for idx, row in zip(label_list, cm):
        cm_md += f"|{idx}|" + "|".join(str(int(x)) for x in row) + "|\n"

    summary_md = [
        "# Offline Evaluation Report",
        "",
        f"- Time split boundary: `{boundary}`",
        f"- Train rows: `{metrics['train_rows']}`",
        f"- Test rows: `{metrics['test_rows']}`",
        f"- Accuracy: `{metrics['accuracy']:.4f}`",
        f"- Macro F1: `{metrics['macro_f1']:.4f}`",
        "",
        "## Confusion Matrix",
        cm_md,
    ]

    if not group_df.empty:
        summary_md += [
            "",
            "## Group Metrics (Top 20 by macro_f1)",
            group_df.head(20).to_markdown(index=False),
        ]

    (out_dir / "metrics.md").write_text("\n".join(summary_md), encoding="utf-8")


if __name__ == "__main__":
    main()
