"""Execution logging with quality and cost metrics for agent workflows."""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


class ExecutionLogger:
    """Per-run structured logger."""

    def __init__(self, base_log_dir: str = "logs"):
        self.base_log_dir = Path(base_log_dir)
        self.execution_id = self._generate_execution_id()
        self.execution_dir = self._create_execution_dir()
        self.start_time = time.time()
        self._log_execution_start()

    def _generate_execution_id(self) -> str:
        return f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{str(uuid.uuid4())[:8]}"

    def _create_execution_dir(self) -> Path:
        execution_dir = self.base_log_dir / self.execution_id
        execution_dir.mkdir(parents=True, exist_ok=True)
        for sub in ["agents", "llm_interactions", "tools", "reports", "quality"]:
            (execution_dir / sub).mkdir(exist_ok=True)
        return execution_dir

    def _log_execution_start(self):
        start_info = {
            "execution_id": self.execution_id,
            "start_time": datetime.now().isoformat(),
            "start_timestamp": self.start_time,
            "environment": {
                "python_version": os.sys.version,
                "working_directory": os.getcwd(),
                "environment_variables": {
                    "OPENAI_COMPATIBLE_MODEL": os.getenv("OPENAI_COMPATIBLE_MODEL", "Not Set"),
                    "OPENAI_COMPATIBLE_BASE_URL": os.getenv("OPENAI_COMPATIBLE_BASE_URL", "Not Set"),
                    "OPENAI_COMPATIBLE_API_KEY": "***" if os.getenv("OPENAI_COMPATIBLE_API_KEY") else "Not Set",
                },
            },
        }
        self._save_json(start_info, "execution_info.json")

    def log_agent_start(self, agent_name: str, input_data: Dict[str, Any]):
        payload = {
            "agent_name": agent_name,
            "start_time": datetime.now().isoformat(),
            "start_timestamp": time.time(),
            "input_data": input_data,
            "status": "started",
        }
        self._save_json(payload, f"agents/{agent_name}_execution.json")
        return payload

    def log_agent_complete(
        self,
        agent_name: str,
        output_data: Dict[str, Any],
        execution_time: float,
        success: bool = True,
        error: str | None = None,
    ):
        agent_file = f"agents/{agent_name}_execution.json"
        payload = self._load_json(agent_file) or {}
        payload.update(
            {
                "end_time": datetime.now().isoformat(),
                "end_timestamp": time.time(),
                "execution_time_seconds": execution_time,
                "output_data": output_data,
                "success": success,
                "error": error,
                "status": "completed" if success else "failed",
            }
        )
        self._save_json(payload, agent_file)
        return payload

    def log_llm_interaction(
        self,
        agent_name: str,
        interaction_type: str,
        input_messages: List[Dict],
        output_content: str,
        model_config: Dict[str, Any],
        execution_time: float,
        token_usage: Optional[Dict] = None,
    ):
        interaction_id = str(uuid.uuid4())[:8]
        estimated_input_tokens = sum(len(str(msg.get("content", ""))) for msg in input_messages) // 4
        estimated_output_tokens = len(output_content) // 4

        payload = {
            "interaction_id": interaction_id,
            "agent_name": agent_name,
            "interaction_type": interaction_type,
            "timestamp": datetime.now().isoformat(),
            "model_config": model_config,
            "input": {
                "messages": input_messages,
                "message_count": len(input_messages),
                "total_input_length": sum(len(str(msg.get("content", ""))) for msg in input_messages),
            },
            "output": {
                "content": output_content,
                "content_length": len(output_content),
            },
            "performance": {
                "execution_time_seconds": execution_time,
                "token_usage": token_usage,
                "estimated_input_tokens": estimated_input_tokens,
                "estimated_output_tokens": estimated_output_tokens,
                "estimated_total_tokens": estimated_input_tokens + estimated_output_tokens,
            },
        }

        self._save_json(payload, f"llm_interactions/{agent_name}_{interaction_type}_{interaction_id}.json")
        self._save_text(
            "=== INPUT MESSAGES ===\n"
            + json.dumps(input_messages, ensure_ascii=False, indent=2)
            + "\n\n=== OUTPUT CONTENT ===\n"
            + output_content,
            f"llm_interactions/{agent_name}_{interaction_type}_{interaction_id}.txt",
        )
        return payload

    def log_tool_usage(
        self,
        agent_name: str,
        tool_name: str,
        tool_input: Dict,
        tool_output: Any,
        execution_time: float,
        success: bool = True,
        error: str | None = None,
    ):
        payload = {
            "timestamp": datetime.now().isoformat(),
            "agent_name": agent_name,
            "tool_name": tool_name,
            "input": tool_input,
            "output": str(tool_output)[:1000] + "..." if len(str(tool_output)) > 1000 else str(tool_output),
            "execution_time_seconds": execution_time,
            "success": success,
            "error": error,
        }
        self._append_jsonl(payload, f"tools/{agent_name}_tools.jsonl")
        return payload

    def log_model_output_validation(
        self,
        model_name: str,
        task: str,
        raw_output: str,
        parsed_output: Any,
        valid: bool,
        reason: str | None = None,
    ):
        payload = {
            "timestamp": datetime.now().isoformat(),
            "model_name": model_name,
            "task": task,
            "valid": valid,
            "reason": reason,
            "raw_output": raw_output,
            "parsed_output": parsed_output,
        }
        self._append_jsonl(payload, "quality/model_output_validation.jsonl")
        return payload

    def log_quality_metric(self, name: str, value: float, context: Optional[Dict[str, Any]] = None):
        payload = {
            "timestamp": datetime.now().isoformat(),
            "name": name,
            "value": value,
            "context": context or {},
        }
        self._append_jsonl(payload, "quality/metrics.jsonl")
        return payload

    def log_final_report(self, report_content: str, report_path: str):
        sections = [line for line in report_content.splitlines() if line.strip().startswith("##")]
        empty_section_count = 0
        for section in sections:
            section_index = report_content.find(section)
            next_index = report_content.find("##", section_index + len(section))
            body = report_content[section_index: next_index if next_index != -1 else len(report_content)]
            if len(body.strip().splitlines()) <= 1:
                empty_section_count += 1

        payload = {
            "timestamp": datetime.now().isoformat(),
            "report_path": report_path,
            "report_length": len(report_content),
            "report_preview": report_content,
            "section_count": len(sections),
            "empty_section_count": empty_section_count,
            "empty_section_rate": (empty_section_count / len(sections)) if sections else 0.0,
        }
        self._save_json(payload, "reports/final_report_info.json")
        self._save_text(report_content, "reports/final_report.md")
        self.log_quality_metric("report_empty_section_rate", payload["empty_section_rate"], {"path": report_path})
        return payload

    def finalize_execution(self, success: bool = True, error: str | None = None):
        end_time = time.time()
        total_execution_time = end_time - self.start_time
        execution_info = self._load_json("execution_info.json") or {}
        execution_info.update(
            {
                "end_time": datetime.now().isoformat(),
                "end_timestamp": end_time,
                "total_execution_time_seconds": total_execution_time,
                "success": success,
                "error": error,
                "status": "completed" if success else "failed",
            }
        )

        summary = self._generate_execution_summary()
        quality = self._generate_quality_summary()
        execution_info["summary"] = summary
        execution_info["quality"] = quality

        self._save_json(execution_info, "execution_info.json")
        self._save_json(quality, "quality/quality_summary.json")
        self._generate_readable_summary(execution_info)
        return execution_info

    def _generate_execution_summary(self) -> Dict[str, Any]:
        summary = {
            "agents_executed": [],
            "llm_interactions_count": 0,
            "tools_used_count": 0,
            "total_files_created": 0,
        }

        agents_dir = self.execution_dir / "agents"
        if agents_dir.exists():
            for agent_file in agents_dir.glob("*_execution.json"):
                agent_data = self._load_json(f"agents/{agent_file.name}")
                if agent_data:
                    summary["agents_executed"].append(
                        {
                            "name": agent_data.get("agent_name"),
                            "success": agent_data.get("success", False),
                            "execution_time": agent_data.get("execution_time_seconds", 0),
                        }
                    )

        llm_dir = self.execution_dir / "llm_interactions"
        if llm_dir.exists():
            summary["llm_interactions_count"] = len(list(llm_dir.glob("*.json")))

        tools_dir = self.execution_dir / "tools"
        if tools_dir.exists():
            for tool_file in tools_dir.glob("*.jsonl"):
                with open(tool_file, "r", encoding="utf-8") as f:
                    summary["tools_used_count"] += len(f.readlines())

        summary["total_files_created"] = len(list(self.execution_dir.rglob("*")))
        return summary

    def _generate_quality_summary(self) -> Dict[str, Any]:
        output_validations = self._read_jsonl("quality/model_output_validation.jsonl")
        metrics = self._read_jsonl("quality/metrics.jsonl")

        total_outputs = len(output_validations)
        invalid_outputs = sum(1 for item in output_validations if not item.get("valid", False))

        tool_events = []
        for tool_file in (self.execution_dir / "tools").glob("*.jsonl"):
            tool_events.extend(self._read_jsonl(f"tools/{tool_file.name}"))
        total_tool_calls = len(tool_events)
        failed_tool_calls = sum(1 for item in tool_events if not item.get("success", False))

        llm_events = []
        for llm_file in (self.execution_dir / "llm_interactions").glob("*.json"):
            data = self._load_json(f"llm_interactions/{llm_file.name}") or {}
            llm_events.append(data)

        avg_latency = 0.0
        avg_tokens = 0.0
        if llm_events:
            avg_latency = sum(event.get("performance", {}).get("execution_time_seconds", 0.0) for event in llm_events) / len(llm_events)
            avg_tokens = sum(event.get("performance", {}).get("estimated_total_tokens", 0.0) for event in llm_events) / len(llm_events)

        report_empty_rates = [m["value"] for m in metrics if m.get("name") == "report_empty_section_rate"]

        return {
            "invalid_output_rate": (invalid_outputs / total_outputs) if total_outputs else 0.0,
            "tool_failure_rate": (failed_tool_calls / total_tool_calls) if total_tool_calls else 0.0,
            "avg_llm_latency_seconds": avg_latency,
            "avg_estimated_tokens_per_llm_call": avg_tokens,
            "report_empty_section_rate": report_empty_rates[-1] if report_empty_rates else 0.0,
            "totals": {
                "model_outputs": total_outputs,
                "tool_calls": total_tool_calls,
                "llm_calls": len(llm_events),
            },
        }

    def _generate_readable_summary(self, execution_info: Dict[str, Any]):
        quality = execution_info.get("quality", {})
        summary_text = f"""
# Execution Summary

## Run Metadata
- Execution ID: {execution_info['execution_id']}
- Start Time: {execution_info['start_time']}
- End Time: {execution_info.get('end_time', 'N/A')}
- Total Duration (s): {execution_info.get('total_execution_time_seconds', 0):.2f}
- Status: {'Success' if execution_info.get('success', False) else 'Failed'}

## Runtime Summary
- Agents Executed: {len(execution_info.get('summary', {}).get('agents_executed', []))}
- LLM Interactions: {execution_info.get('summary', {}).get('llm_interactions_count', 0)}
- Tool Calls: {execution_info.get('summary', {}).get('tools_used_count', 0)}

## Quality Metrics
- Tool Failure Rate: {quality.get('tool_failure_rate', 0):.4f}
- Invalid Output Rate: {quality.get('invalid_output_rate', 0):.4f}
- Avg LLM Latency (s): {quality.get('avg_llm_latency_seconds', 0):.2f}
- Avg Estimated Tokens / LLM Call: {quality.get('avg_estimated_tokens_per_llm_call', 0):.1f}
- Report Empty Section Rate: {quality.get('report_empty_section_rate', 0):.4f}

## Log Directory
{self.execution_dir}
"""
        self._save_text(summary_text.strip() + "\n", "EXECUTION_SUMMARY.md")

    def _save_json(self, data: Dict[str, Any], filename: str):
        file_path = self.execution_dir / filename
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _load_json(self, filename: str) -> Optional[Dict[str, Any]]:
        file_path = self.execution_dir / filename
        if not file_path.exists():
            return None
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _append_jsonl(self, data: Dict[str, Any], filename: str):
        file_path = self.execution_dir / filename
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False) + "\n")

    def _read_jsonl(self, filename: str) -> List[Dict[str, Any]]:
        file_path = self.execution_dir / filename
        if not file_path.exists():
            return []
        rows: List[Dict[str, Any]] = []
        with open(file_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return rows

    def _save_text(self, content: str, filename: str):
        file_path = self.execution_dir / filename
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(content)


_execution_logger: Optional[ExecutionLogger] = None


def get_execution_logger() -> ExecutionLogger:
    global _execution_logger
    if _execution_logger is None:
        _execution_logger = ExecutionLogger()
    return _execution_logger


def initialize_execution_logger(base_log_dir: str = "logs") -> ExecutionLogger:
    global _execution_logger
    _execution_logger = ExecutionLogger(base_log_dir)
    return _execution_logger


def finalize_execution_logger(success: bool = True, error: str | None = None):
    global _execution_logger
    if _execution_logger:
        _execution_logger.finalize_execution(success, error)
        _execution_logger = None
