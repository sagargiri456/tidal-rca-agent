# ADR-005: Graceful L2 Escalation & Human-in-the-Loop (HITL) Approval Gate

- **Status:** Accepted
- **Date:** 2026-12-27

## Context
Automated remediation of production batch pipelines (rerunning GL posting jobs, overriding dependencies, rotating credentials) carries high blast radius. Equally dangerous is forcing an AI agent to guess when logs are truncated or conflicting (`RUN_005`, `RUN_015`).

## Decision
1. **Deterministic L2 Escalation Gate:** In `synthesize_and_guardrail`, force `requires_l2_escalation=True` and route directly to `END` (`ESCALATED_TO_L2`) whenever `confidence_score < 0.75`, `root_cause_category == "UNKNOWN_ESCALATE"`, or zero verified citations and no upstream/DB evidence exist.
2. **LangGraph Interrupt Gate:** Actionable remediations route to `hitl_approval_gate`, which calls `interrupt(...)` with zero side effects beforehand. State is durably persisted in PostgreSQL (`AsyncPostgresSaver`).
3. **Immutable Audit Trail:** Resuming via `Command(resume=HumanDecision)` records an immutable row in `remediation_audit_log` (using `CHECKPOINT_DB_URL`) before executing simulated remediation (keeping seeded failures intact).

## Consequences
- Zero autonomous mutations can occur without an explicit, audited operator decision.
- Ambiguous incidents fail safely to L2 engineers instead of fabricating confident wrong remedies.

## Alternatives Rejected
- **Auto-executing remediation on high confidence:** Unacceptable blast radius in financial batch systems.
- **In-memory approval state:** Lost across container restarts and horizontal scaling.
