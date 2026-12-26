"""LangGraph state definition for the bounded Tidal RCA workflow."""

from __future__ import annotations

import operator
from typing import Annotated, Optional, TypedDict


class AgentState(TypedDict):
    run_id: str
    job_id: Optional[str]
    trigger_type: Optional[str]
    job_run: Optional[dict]
    dag_info: Optional[dict]
    log_path: Optional[str]
    raw_log_lines: list[dict]
    sanitized_log_context: str
    db_evidence: list[dict]
    runbook_matches: list[dict]
    deep_dive_count: int
    tool_calls_count: int
    injection_detected: bool
    guardrail_events: Annotated[list[dict], operator.add]
    rca_report: Optional[dict]
    proposed_remediation: Optional[dict]
    remediation_status: Optional[str]
    human_feedback: Optional[str]
    next_action: Optional[str]
    trace_steps: Annotated[list[dict], operator.add]
