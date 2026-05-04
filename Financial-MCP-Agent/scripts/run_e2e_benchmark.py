from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run end-to-end benchmark for Financial-MCP-Agent.")
    parser.add_argument("--cases", default="benchmarks/e2e_cases.jsonl", help="Case set in JSONL format.")
    parser.add_argument("--out-dir", default="reports/e2e_benchmark", help="Output directory.")
    parser.add_argument("--main", default="src/main.py", help="Main entry script path.")
    parser.add_argument("--timeout-sec", type=int, default=600, help="Per-run timeout in seconds.")
    parser.add_argument(
        "--modes",
        default="api,local",
        help="Comma-separated model modes. Supported: api, local.",
    )
    parser.add_argument(
        "--prompt-variants",
        default="baseline,structured",
        help="Comma-separated prompt variants. Supported: baseline, structured.",
    )
    return parser.parse_args()


def load_cases(path: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            cases.append(json.loads(line))
    return cases


def build_query(base_query: str, prompt_variant: str) -> str:
    if prompt_variant == "structured":
        return (
            f"{base_query}\n"
            "请明确区分 Facts 和 Judgments，并补充 Data Gaps。"
            "若不同维度结论冲突，请单独列出冲突点与适用人群。"
        )
    return base_query


def scan_latest_report(reports_dir: Path, start_ts: float) -> Path | None:
    newest: Path | None = None
    newest_mtime = 0.0
    for p in reports_dir.glob("*.md"):
        try:
            mtime = p.stat().st_mtime
        except FileNotFoundError:
            continue
        if mtime >= start_ts and mtime >= newest_mtime:
            newest = p
            newest_mtime = mtime
    return newest


def evaluate_report_text(text: str) -> dict[str, float | int]:
    lower = text.lower()
    has_conflict_section = 1 if ("conflict coordination" in lower or "冲突" in text) else 0
    has_uncertainty = 1 if ("unknown" in lower or "不确定" in text or "局限" in text) else 0
    has_recommendation = 1 if ("recommendation" in lower or "建议" in text) else 0
    number_mentions = len(re.findall(r"\\d+(?:\\.\\d+)?", text))
    data_support_score = min(1.0, number_mentions / 30.0)
    return {
        "has_conflict_section": has_conflict_section,
        "has_uncertainty": has_uncertainty,
        "has_recommendation": has_recommendation,
        "data_support_score": round(data_support_score, 4),
    }


def run_single(
    *,
    case: dict[str, Any],
    mode: str,
    prompt_variant: str,
    args: argparse.Namespace,
    project_root: Path,
) -> dict[str, Any]:
    reports_dir = project_root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    query = build_query(case["query"], prompt_variant)
    cmd = ["python", args.main, "--command", query]
    env = os.environ.copy()
    env["USE_LOCAL_MODEL"] = mode

    start = time.time()
    ok = True
    error = ""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(project_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=args.timeout_sec,
            check=False,
        )
        if proc.returncode != 0:
            ok = False
            error = (proc.stderr or proc.stdout or "").strip()[:300]
    except subprocess.TimeoutExpired:
        ok = False
        error = f"timeout>{args.timeout_sec}s"
    latency = time.time() - start

    report_path = scan_latest_report(reports_dir, start)
    report_text = ""
    if report_path and report_path.exists():
        report_text = report_path.read_text(encoding="utf-8", errors="replace")
    else:
        ok = False
        if not error:
            error = "report_not_found"

    report_metrics = evaluate_report_text(report_text) if report_text else {
        "has_conflict_section": 0,
        "has_uncertainty": 0,
        "has_recommendation": 0,
        "data_support_score": 0.0,
    }

    return {
        "case_id": case.get("case_id", ""),
        "bucket": case.get("bucket", ""),
        "mode": mode,
        "prompt_variant": prompt_variant,
        "success": 1 if ok else 0,
        "latency_sec": round(latency, 3),
        "error": error,
        "report_path": str(report_path) if report_path else "",
        **report_metrics,
    }


def aggregate(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        key = (row["mode"], row["prompt_variant"])
        grouped.setdefault(key, []).append(row)

    leaderboard: list[dict[str, Any]] = []
    for (mode, prompt_variant), items in grouped.items():
        n = len(items)
        success_rate = sum(x["success"] for x in items) / n if n else 0.0
        avg_latency = sum(x["latency_sec"] for x in items) / n if n else 0.0
        conflict_rate = sum(x["has_conflict_section"] for x in items) / n if n else 0.0
        uncertainty_rate = sum(x["has_uncertainty"] for x in items) / n if n else 0.0
        recommendation_rate = sum(x["has_recommendation"] for x in items) / n if n else 0.0
        support_score = sum(float(x["data_support_score"]) for x in items) / n if n else 0.0
        leaderboard.append(
            {
                "mode": mode,
                "prompt_variant": prompt_variant,
                "runs": n,
                "success_rate": round(success_rate, 4),
                "avg_latency_sec": round(avg_latency, 3),
                "conflict_recognition_rate": round(conflict_rate, 4),
                "uncertainty_coverage_rate": round(uncertainty_rate, 4),
                "recommendation_coverage_rate": round(recommendation_rate, 4),
                "avg_data_support_score": round(support_score, 4),
            }
        )
    leaderboard.sort(key=lambda x: (x["success_rate"], x["avg_data_support_score"]), reverse=True)
    return leaderboard


def write_outputs(out_dir: Path, rows: list[dict[str, Any]], leaderboard: list[dict[str, Any]]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    detail_csv = out_dir / "run_details.csv"
    if rows:
        with detail_csv.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

    (out_dir / "leaderboard.json").write_text(json.dumps(leaderboard, ensure_ascii=False, indent=2), encoding="utf-8")

    md_lines = [
        "# E2E Benchmark Leaderboard",
        "",
        "| mode | prompt_variant | runs | success_rate | avg_latency_sec | conflict_recognition_rate | uncertainty_coverage_rate | recommendation_coverage_rate | avg_data_support_score |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in leaderboard:
        md_lines.append(
            f"| {row['mode']} | {row['prompt_variant']} | {row['runs']} | {row['success_rate']:.4f} | "
            f"{row['avg_latency_sec']:.3f} | {row['conflict_recognition_rate']:.4f} | "
            f"{row['uncertainty_coverage_rate']:.4f} | {row['recommendation_coverage_rate']:.4f} | "
            f"{row['avg_data_support_score']:.4f} |"
        )
    (out_dir / "leaderboard.md").write_text("\\n".join(md_lines), encoding="utf-8")


def main() -> None:
    args = parse_args()
    project_root = Path(__file__).resolve().parents[1]
    cases = load_cases((project_root / args.cases).resolve())
    modes = [x.strip() for x in args.modes.split(",") if x.strip()]
    prompt_variants = [x.strip() for x in args.prompt_variants.split(",") if x.strip()]

    rows: list[dict[str, Any]] = []
    for mode in modes:
        for prompt_variant in prompt_variants:
            for case in cases:
                rows.append(
                    run_single(
                        case=case,
                        mode=mode,
                        prompt_variant=prompt_variant,
                        args=args,
                        project_root=project_root,
                    )
                )

    leaderboard = aggregate(rows)
    write_outputs((project_root / args.out_dir).resolve(), rows, leaderboard)


if __name__ == "__main__":
    main()
