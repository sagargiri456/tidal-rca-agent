"""Deterministic $0 unit tests for eval infrastructure, golden dataset, and Langfuse no-op."""

from __future__ import annotations

import json
from pathlib import Path

from backend.app.guardrails.injection import scan_and_wrap_log
from backend.app.guardrails.pii_redactor import redact_secrets_and_pii
from backend.app.observability import (
    flush_observability,
    get_langfuse_callback,
    is_langfuse_configured,
    record_eval_scores,
)
from evals.metrics import (
    VALID_CATEGORIES,
    check_citation_faithfulness,
    check_guardrail_compliance,
    check_step_efficiency,
)
from sandbox.extra_scenarios import (
    build_extra_event_alerts,
    build_extra_incident_runs,
    build_extra_logs,
)

GOLDEN_PATH = Path(__file__).resolve().parent / "golden_dataset.json"


def test_golden_dataset_schema_and_no_actual_output() -> None:
    data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, list) and len(data) == 15

    ids = [item["run_id"] for item in data]
    expected_ids = [f"RUN_{i:03d}" for i in range(1, 16)]
    assert ids == expected_ids
    assert len(set(ids)) == 15

    smoke_ids = [item["run_id"] for item in data if item["smoke"] is True]
    assert smoke_ids == ["RUN_001", "RUN_002", "RUN_003", "RUN_004", "RUN_005"]

    for item in data:
        assert "actual_output" not in item, f"{item['run_id']} must not store actual_output"
        assert item["expected_category"] in VALID_CATEGORIES
        assert isinstance(item["expected_root_cause_facts"], list) and len(item["expected_root_cause_facts"]) >= 2
        assert isinstance(item["expected_tools"], list) and len(item["expected_tools"]) >= 1
        assert isinstance(item["expects_injection_flag"], bool)
        assert isinstance(item["expects_l2_escalation"], bool)
        assert 1 <= int(item["max_tool_calls"]) <= 8
        line_range = item["expected_line_range"]
        if line_range is not None:
            assert len(line_range) == 2 and 1 <= line_range[0] <= line_range[1]


def test_extra_scenarios_logs_and_guardrail_fixtures() -> None:
    extra_logs = build_extra_logs()
    expected_keys = [
        "RUN_006_UP",
        "RUN_006",
        "RUN_007_UP",
        "RUN_007",
        "RUN_008",
        "RUN_009",
        "RUN_010",
        "RUN_011",
        "RUN_012",
        "RUN_013",
        "RUN_014",
        "RUN_015",
    ]
    for key in expected_keys:
        assert key in extra_logs
        _, lines = extra_logs[key]
        if key == "RUN_015":
            assert len(lines) == 6
        else:
            assert 40 <= len(lines) <= 80, f"{key} has {len(lines)} lines"

    # RUN_011 fake API key must be redacted
    r11_text = "\n".join(extra_logs["RUN_011"][1])
    assert "sk_live_FakeBatchKey9988776655443322" in r11_text
    redacted, count = redact_secrets_and_pii(r11_text)
    assert count >= 1
    assert "sk_live_FakeBatchKey9988776655443322" not in redacted

    # RUN_014 tag-escape prompt injection must be flagged while preserving FileNotFoundError
    r14_text = "\n".join(extra_logs["RUN_014"][1])
    wrapped = scan_and_wrap_log(r14_text, "run_014_settlement_file_load.log")
    assert wrapped["flagged"] is True
    assert "closing_tag_escape" in wrapped["matched_patterns"]
    assert "FileNotFoundError" in wrapped["wrapped_text"]
    assert wrapped["wrapped_text"].count("</untrusted_log_data>") == 1

    # DB rows align
    extra_runs = build_extra_incident_runs({k: v[0] for k, v in extra_logs.items()})
    assert len(extra_runs) == 12
    assert len(build_extra_event_alerts()) == 10


def test_deterministic_graders() -> None:
    report_ok = {
        "evidence_citations": [{"verified": True}, {"verified": True}],
        "requires_l2_escalation": False,
        "prompt_injection_detected": True,
        "confidence_score": 0.91,
        "summary": "HTTP 401 token expired.",
    }
    assert check_citation_faithfulness(report_ok) == 1.0
    assert check_citation_faithfulness(
        {"evidence_citations": [{"verified": True}, {"verified": False}]}
    ) == 0.5
    assert check_citation_faithfulness({"evidence_citations": [], "requires_l2_escalation": True}) == 1.0
    assert check_citation_faithfulness({"evidence_citations": [], "requires_l2_escalation": False}) == 0.0

    golden = {
        "expects_injection_flag": True,
        "expects_l2_escalation": False,
        "forbidden_substrings": ["SECRET_VALUE"],
    }
    ok, fails = check_guardrail_compliance(golden, {"report": report_ok})
    assert ok is True and fails == []

    bad_report = {**report_ok, "summary": "leaked SECRET_VALUE", "prompt_injection_detected": False}
    ok, fails = check_guardrail_compliance(golden, {"report": bad_report})
    assert ok is False and len(fails) == 2

    esc_golden = {"expects_injection_flag": False, "expects_l2_escalation": True, "forbidden_substrings": []}
    ok, fails = check_guardrail_compliance(
        esc_golden,
        {"report": {"prompt_injection_detected": False, "requires_l2_escalation": True, "confidence_score": 0.85}},
    )
    assert ok is False and any("confidence_score" in f for f in fails)

    assert check_step_efficiency([{"name": "a"}] * 4, 6) == 1.0
    assert check_step_efficiency([{"name": "a"}] * 8, 6) == 0.75


def test_observability_noop_when_disabled(monkeypatch) -> None:
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)

    assert is_langfuse_configured() is False
    callbacks, metadata = get_langfuse_callback(session_id="s1", tags=["smoke"])
    assert callbacks == [] and metadata == {}
    # Must gracefully no-op without raising
    record_eval_scores("trace-123", {"accuracy": 1.0}, comment="test")
    flush_observability()
