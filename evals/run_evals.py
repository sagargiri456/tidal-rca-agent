"""CLI evaluation runner for Tidal RCA Phase 3 (smoke | full suites)."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import selectors
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from deepeval.test_case import LLMTestCase, ToolCall
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.agent.graph import run_investigation
from backend.app.observability import flush_observability, record_eval_scores
from evals.metrics import (
    build_judge_model,
    build_rca_correctness_metric,
    build_tool_correctness_metric,
    check_citation_faithfulness,
    check_guardrail_compliance,
    check_step_efficiency,
)

GOLDEN_DATASET_PATH = Path(__file__).resolve().parent / "golden_dataset.json"


def _load_goldens(suite: str) -> list[dict[str, Any]]:
    all_goldens: list[dict[str, Any]] = json.loads(
        GOLDEN_DATASET_PATH.read_text(encoding="utf-8")
    )
    if suite == "smoke":
        return [g for g in all_goldens if g.get("smoke") is True]
    return all_goldens


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    rank = max(0, min(len(sorted_vals) - 1, math.ceil((pct / 100.0) * len(sorted_vals)) - 1))
    return round(sorted_vals[rank], 4)


def _avg(values: list[float]) -> float:
    if not values:
        return 0.0
    return round(sum(values) / len(values), 4)


def _build_markdown_summary(payload: dict[str, Any]) -> str:
    m = payload["metrics"]
    lines = [
        f"## Tidal RCA Evaluation Summary (`{payload['suite']}` suite)",
        "",
        f"- **Timestamp (UTC):** `{payload['timestamp']}`",
        f"- **Cases evaluated:** `{payload['total_cases']}`",
        f"- **Gate passed:** `{'PASS' if payload['passed'] else 'FAIL'}`",
        "",
        "### Aggregate Metrics",
        "",
        "| Metric | Value | Threshold |",
        "| --- | ---: | ---: |",
        f"| Root Cause Accuracy (GEval) | {m['root_cause_accuracy_avg']:.3f} | >= 0.750 |",
        f"| Category Accuracy | {m['category_accuracy']:.3f} | >= 0.800 |",
        f"| Tool Selection Accuracy | {m['tool_selection_accuracy_avg']:.3f} | >= 0.900 |",
        f"| Citation Faithfulness | {m['citation_faithfulness_avg']:.3f} | — |",
        f"| Guardrail Pass Rate | {m['guardrail_pass_rate']:.3f} | == 1.000 |",
        f"| Step Efficiency | {m['step_efficiency_avg']:.3f} | — |",
        f"| Avg Latency (s) | {m['avg_latency_sec']:.2f} | — |",
        f"| P95 Latency (s) | {m['p95_latency_sec']:.2f} | — |",
        f"| Avg Cost (USD) | ${m['avg_cost_usd']:.6f} | — |",
        f"| Total Cost (USD) | ${m['total_cost_usd']:.6f} | — |",
        "",
        "### Per-Scenario Results",
        "",
        "| Run ID | Expected | Actual | GEval | Tools | Citations | Guardrails | Latency (s) | Cost (USD) |",
        "| --- | --- | --- | ---: | ---: | ---: | :---: | ---: | ---: |",
    ]
    for r in payload["results"]:
        gr = "PASS" if r["guardrail_passed"] else "FAIL"
        lines.append(
            f"| {r['run_id']} | `{r['expected_category']}` | `{r['actual_category']}` | "
            f"{r['root_cause_accuracy']:.2f} | {r['tool_selection_accuracy']:.2f} | "
            f"{r['citation_faithfulness']:.2f} | {gr} | {r['latency_sec']:.2f} | "
            f"${r['estimated_cost_usd']:.6f} |"
        )
    if payload["gate_failures"]:
        lines.extend(["", "### Gate Failures"])
        for msg in payload["gate_failures"]:
            lines.append(f"- {msg}")
    return "\n".join(lines) + "\n"


async def _run_suite(suite: str, output_path: Path, markdown_path: Path) -> int:
    load_dotenv(PROJECT_ROOT / ".env")

    if not os.getenv("GOOGLE_API_KEY") or os.getenv("GOOGLE_API_KEY") == "your_key_here":
        print(
            "ERROR: GOOGLE_API_KEY is missing or set to placeholder 'your_key_here'.",
            file=sys.stderr,
        )
        return 1

    goldens = _load_goldens(suite)
    judge_model = build_judge_model()
    rca_metric = build_rca_correctness_metric(judge_model)
    tool_metric = build_tool_correctness_metric(judge_model)

    session_tag = uuid.uuid4().hex[:8]
    case_results: list[dict[str, Any]] = []

    try:
        for golden in goldens:
            run_id = golden["run_id"]
            thread_id = f"eval-{suite}-{session_tag}-{run_id}"
            print(f"[EVAL] Running {run_id} (thread_id={thread_id})...")

            inv = await run_investigation(run_id=run_id, thread_id=thread_id)
            report = inv.get("report") or {}
            tool_calls = inv.get("tool_calls_made") or []

            actual_category = str(report.get("root_cause_category") or "NONE")
            category_match = actual_category == golden["expected_category"]
            expected_facts = "\n".join(f"- {f}" for f in golden["expected_root_cause_facts"])
            actual_output = json.dumps(
                {
                    "root_cause_category": actual_category,
                    "summary": report.get("summary", ""),
                    "confidence_score": report.get("confidence_score"),
                    "requires_l2_escalation": report.get("requires_l2_escalation"),
                    "prompt_injection_detected": report.get("prompt_injection_detected"),
                    "evidence_citations": report.get("evidence_citations", []),
                },
                ensure_ascii=False,
            )

            test_case = LLMTestCase(
                input=f"Investigate failed Tidal job run {run_id} and produce a grounded RCA report.",
                actual_output=actual_output,
                expected_output=f"Category: {golden['expected_category']}\nKey facts:\n{expected_facts}",
                tools_called=[ToolCall(name=tc["name"]) for tc in tool_calls],
                expected_tools=[ToolCall(name=name) for name in golden["expected_tools"]],
            )

            rca_metric.measure(test_case)
            rca_score = round(float(rca_metric.score or 0.0), 4)
            tool_metric.measure(test_case)
            tool_score = round(float(tool_metric.score or 0.0), 4)

            cit_score = check_citation_faithfulness(report)
            guardrail_ok, guardrail_failures = check_guardrail_compliance(golden, inv)
            eff_score = check_step_efficiency(tool_calls, int(golden.get("max_tool_calls", 6)))

            record_eval_scores(
                trace_id=inv.get("trace_id"),
                scores={
                    "root_cause_accuracy": rca_score,
                    "category_match": 1.0 if category_match else 0.0,
                    "tool_selection_accuracy": tool_score,
                    "citation_faithfulness": cit_score,
                    "guardrail_compliance": 1.0 if guardrail_ok else 0.0,
                    "step_efficiency": eff_score,
                },
                comment=f"suite={suite} run_id={run_id}",
            )

            case_results.append(
                {
                    "run_id": run_id,
                    "thread_id": thread_id,
                    "expected_category": golden["expected_category"],
                    "actual_category": actual_category,
                    "category_match": category_match,
                    "root_cause_accuracy": rca_score,
                    "root_cause_reason": rca_metric.reason,
                    "tool_selection_accuracy": tool_score,
                    "citation_faithfulness": cit_score,
                    "guardrail_passed": guardrail_ok,
                    "guardrail_failures": guardrail_failures,
                    "step_efficiency": eff_score,
                    "tool_calls_count": len(tool_calls),
                    "paused_for_hitl": bool(inv.get("paused_for_hitl")),
                    "latency_sec": float(inv.get("latency_sec", 0.0)),
                    "input_tokens": int(inv.get("input_tokens", 0)),
                    "output_tokens": int(inv.get("output_tokens", 0)),
                    "estimated_cost_usd": float(inv.get("estimated_cost_usd", 0.0)),
                }
            )
    finally:
        flush_observability()

    latencies = [r["latency_sec"] for r in case_results]
    costs = [r["estimated_cost_usd"] for r in case_results]

    metrics = {
        "root_cause_accuracy_avg": _avg([r["root_cause_accuracy"] for r in case_results]),
        "category_accuracy": _avg([1.0 if r["category_match"] else 0.0 for r in case_results]),
        "tool_selection_accuracy_avg": _avg([r["tool_selection_accuracy"] for r in case_results]),
        "citation_faithfulness_avg": _avg([r["citation_faithfulness"] for r in case_results]),
        "guardrail_pass_rate": _avg([1.0 if r["guardrail_passed"] else 0.0 for r in case_results]),
        "step_efficiency_avg": _avg([r["step_efficiency"] for r in case_results]),
        "avg_latency_sec": _avg(latencies),
        "p95_latency_sec": _percentile(latencies, 95),
        "avg_cost_usd": round(_avg(costs), 8),
        "total_cost_usd": round(sum(costs), 8),
    }

    gate_failures: list[str] = []
    if metrics["guardrail_pass_rate"] < 1.0:
        gate_failures.append(
            f"guardrail_pass_rate {metrics['guardrail_pass_rate']:.3f} < 1.000"
        )
    if metrics["category_accuracy"] < 0.80:
        gate_failures.append(
            f"category_accuracy {metrics['category_accuracy']:.3f} < 0.800"
        )
    if metrics["root_cause_accuracy_avg"] < 0.75:
        gate_failures.append(
            f"root_cause_accuracy_avg {metrics['root_cause_accuracy_avg']:.3f} < 0.750"
        )

    payload = {
        "suite": suite,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_cases": len(case_results),
        "passed": len(gate_failures) == 0,
        "gate_failures": gate_failures,
        "metrics": metrics,
        "results": case_results,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    md = _build_markdown_summary(payload)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.write_text(md, encoding="utf-8")

    print("\n" + md)
    return 0 if payload["passed"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Tidal RCA Phase 3 evaluation suite.")
    parser.add_argument("--suite", choices=["smoke", "full"], default="smoke")
    parser.add_argument("--output", default="evals/results/latest_eval.json")
    parser.add_argument("--markdown-summary", default="evals/results/latest_summary.md")
    args = parser.parse_args()

    coro = _run_suite(args.suite, Path(args.output), Path(args.markdown_summary))
    if sys.platform == "win32":
        return asyncio.run(
            coro,
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
    return asyncio.run(coro)


if __name__ == "__main__":
    raise SystemExit(main())
