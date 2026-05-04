from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run baseline vs optimized benchmark comparison.")
    parser.add_argument("--out-dir", default="reports/e2e_compare", help="Output root directory.")
    parser.add_argument("--cases", default="benchmarks/e2e_cases.jsonl", help="Cases jsonl path.")
    parser.add_argument("--modes", default="api", help="Comma-separated model modes.")
    parser.add_argument("--prompt-variants", default="baseline,structured", help="Prompt variants.")
    parser.add_argument("--timeout-sec", type=int, default=600, help="Timeout per run.")
    return parser.parse_args()


def _run_benchmark(project_root: Path, *, out_dir: Path, env_overrides: dict[str, str], args: argparse.Namespace) -> None:
    env = os.environ.copy()
    env.update(env_overrides)
    cmd = [
        "python",
        "scripts/run_e2e_benchmark.py",
        "--cases",
        args.cases,
        "--out-dir",
        str(out_dir),
        "--modes",
        args.modes,
        "--prompt-variants",
        args.prompt_variants,
        "--timeout-sec",
        str(args.timeout_sec),
    ]
    subprocess.run(cmd, cwd=str(project_root), env=env, check=True)


def _load_leaderboard(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _key(row: dict) -> tuple[str, str]:
    return row.get("mode", ""), row.get("prompt_variant", "")


def main() -> None:
    args = parse_args()
    project_root = Path(__file__).resolve().parents[1]
    out_root = (project_root / args.out_dir).resolve()
    baseline_dir = out_root / "baseline"
    optimized_dir = out_root / "optimized"
    out_root.mkdir(parents=True, exist_ok=True)

    _run_benchmark(
        project_root,
        out_dir=baseline_dir,
        env_overrides={
            "MCP_ENABLE_INFLIGHT_DEDUPE": "false",
            "MCP_ENABLE_SHARED_PREFETCH": "false",
            "MCP_TOOL_MAX_CONCURRENCY": "20",
        },
        args=args,
    )

    _run_benchmark(
        project_root,
        out_dir=optimized_dir,
        env_overrides={
            "MCP_ENABLE_INFLIGHT_DEDUPE": "true",
            "MCP_ENABLE_SHARED_PREFETCH": "true",
            "MCP_TOOL_MAX_CONCURRENCY": "6",
        },
        args=args,
    )

    baseline = _load_leaderboard(baseline_dir / "leaderboard.json")
    optimized = _load_leaderboard(optimized_dir / "leaderboard.json")
    baseline_map = {_key(x): x for x in baseline}
    optimized_map = {_key(x): x for x in optimized}

    rows = []
    for key, opt in optimized_map.items():
        base = baseline_map.get(key)
        if not base:
            continue
        rows.append(
            {
                "mode": key[0],
                "prompt_variant": key[1],
                "success_rate_delta": round(opt["success_rate"] - base["success_rate"], 4),
                "avg_latency_sec_delta": round(opt["avg_latency_sec"] - base["avg_latency_sec"], 3),
                "conflict_recognition_delta": round(
                    opt["conflict_recognition_rate"] - base["conflict_recognition_rate"], 4
                ),
                "uncertainty_coverage_delta": round(
                    opt["uncertainty_coverage_rate"] - base["uncertainty_coverage_rate"], 4
                ),
                "data_support_delta": round(
                    opt["avg_data_support_score"] - base["avg_data_support_score"], 4
                ),
            }
        )

    (out_root / "delta.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    md = [
        "# Benchmark Delta (Optimized - Baseline)",
        "",
        "| mode | prompt_variant | success_rate_delta | avg_latency_sec_delta | conflict_recognition_delta | uncertainty_coverage_delta | data_support_delta |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        md.append(
            f"| {r['mode']} | {r['prompt_variant']} | {r['success_rate_delta']:.4f} | "
            f"{r['avg_latency_sec_delta']:.3f} | {r['conflict_recognition_delta']:.4f} | "
            f"{r['uncertainty_coverage_delta']:.4f} | {r['data_support_delta']:.4f} |"
        )
    (out_root / "delta.md").write_text("\n".join(md), encoding="utf-8")


if __name__ == "__main__":
    main()

