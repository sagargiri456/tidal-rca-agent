"""Pydantic v2 contracts for Tidal RCA reports, remediations, and guardrails."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class LogCitation(BaseModel):
    log_file: str = Field(..., description="Relative log filename inside SANDBOX_LOGS_DIR.")
    line_number: int = Field(..., ge=1, description="1-based line number in the cited log file.")
    excerpt: str = Field(..., description="Verbatim excerpt from the cited log line.")
    verified: bool = Field(
        default=False,
        description="Set deterministically by citation_verifier after checking disk.",
    )


class ProposedRemediation(BaseModel):
    action_type: Literal[
        "RERUN_JOB",
        "OVERRIDE_DEPENDENCY",
        "KILL_SESSION",
        "ROTATE_CREDENTIAL",
        "FIX_UPSTREAM_DATA",
        "RESTORE_INPUT_FILE",
        "NONE",
    ]
    target_job_id: Optional[str] = Field(
        default=None,
        description="Target Tidal job_id for the proposed action, if applicable.",
    )
    description: str
    risk_level: Literal["LOW", "MEDIUM", "HIGH"]
    justification: str


class RCAReport(BaseModel):
    run_id: str
    root_cause_category: Literal[
        "UPSTREAM_CASCADE",
        "DB_LOCK_TIMEOUT",
        "MISSING_FILE",
        "CREDENTIAL_ERROR",
        "RESOURCE_EXHAUSTION",
        "UNKNOWN_ESCALATE",
    ]
    summary: str
    evidence_citations: list[LogCitation] = Field(default_factory=list)
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    requires_l2_escalation: bool
    prompt_injection_detected: bool = False
    guardrail_notes: list[str] = Field(default_factory=list)
    proposed_remediation: Optional[ProposedRemediation] = None


class HumanDecision(BaseModel):
    approved: bool
    operator: str = "oncall_engineer"
    reason: str = ""


class GuardrailEvent(BaseModel):
    layer: Literal["INPUT", "PROCESSING", "OUTPUT", "HITL"]
    check: str
    action: Literal["ALLOWED", "FLAGGED", "REDACTED", "BLOCKED", "ESCALATED", "PAUSED"]
    detail: str
