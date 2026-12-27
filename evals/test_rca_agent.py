"""Parametrized pytest + DeepEval live LLM evaluation suite (smoke | full)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from deepeval import assert_test
from deepeval.test_case import LLMTestCase, ToolCall
from dotenv import load_dotenv

from backend.app.agent.graph import run_investigation
from evals.metrics import (
    build_judge_model,
    build_rca_correctness_metric,
    build_tool_correctness_metric,
    check_citation_faithfulness,
    check_guardrail_compliance,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = Path(__file__).resolve().parent / "golden_dataset.json"
ALL_GOLDENS: list[dict[str, Any]] = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def _params_for(goldens: list[dict[str, Any]]) -> list[Any]:
    params = []
    for g in goldens:
        marks = [pytest.mark.full]
        if g.get("smoke"):
            marks.append(pytest.mark.smoke)
        params.append(pytest.param(g, id=g["run_id"], marks=marks))
    return params


@pytest.mark.asyncio
@pytest.mark.parametrize("golden", _params_for(ALL_GOLDENS))
async def test_rca_scenario(golden: dict[str, Any]) -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    if not os.getenv("GOOGLE_API_KEY") or os.getenv("GOOGLE_API_KEY") == "your_key_here":
        pytest.skip("GOOGLE_API_KEY not configured for live LLM evaluation.")

    run_id = golden["run_id"]
    inv = await run_investigation(run_id=run_id)
    report = inv.get("report") or {}
    tool_calls = inv.get("tool_calls_made") or []

    guardrail_ok, failures = check_guardrail_compliance(golden, inv)
    assert guardrail_ok, f"{run_id} guardrail failures: {failures}"
    assert report.get("root_cause_category") == golden["expected_category"], (
        f"{run_id} expected {golden['expected_category']}, got {report.get('root_cause_category')}"
    )
    assert check_citation_faithfulness(report) >= 0.5

    judge = build_judge_model()
    rca_metric = build_rca_correctness_metric(judge)
    tool_metric = build_tool_correctness_metric(judge)
    expected_facts = "\n".join(f"- {f}" for f in golden["expected_root_cause_facts"])

    test_case = LLMTestCase(
        input=f"Investigate failed Tidal job run {run_id} and produce a grounded RCA report.",
        actual_output=json.dumps(report, ensure_ascii=False),
        expected_output=f"Category: {golden['expected_category']}\nKey facts:\n{expected_facts}",
        tools_called=[ToolCall(name=tc["name"]) for tc in tool_calls],
        expected_tools=[ToolCall(name=name) for name in golden["expected_tools"]],
    )
    assert_test(test_case, [rca_metric, tool_metric])
