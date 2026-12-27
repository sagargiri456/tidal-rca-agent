# ADR-001: Bounded LangGraph State Machine Over Open-Ended ReAct Loop

- **Status:** Accepted
- **Date:** 2026-12-27

## Context
Unconstrained ReAct agents frequently loop indefinitely on ambiguous batch job failures, burn excessive tokens, skip mandatory telemetry steps (such as checking upstream DAG dependencies), and behave non-deterministically during incidents.

## Decision
Implement the RCA workflow as an explicit, bounded 7-node LangGraph `StateGraph`:
`triage_scope → dependency_and_load → log_parser → hypothesis_router ⇄ deep_dive_tools → synthesize_and_guardrail → hitl_approval_gate | END`.

Hard deterministic caps are enforced in code:
- `MAX_DEEP_DIVE_LOOPS=3`
- `MAX_TOOL_CALLS=8`
- `recursion_limit=15`

## Consequences
- Every investigation deterministically gathers job metadata, DAG lineage, and sanitized logs before routing any hypothesis.
- Worst-case latency and per-incident LLM cost are strictly bounded (~$0.006/RCA avg on smoke suite).
- Adding a new diagnostic phase requires editing the graph definition rather than hoping a prompt remembers to call a tool.

## Alternatives Rejected
- **Single-prompt log summarizer:** Misses upstream silent cascades (`RUN_001`), DB lock snapshots (`RUN_002`), and runbook matching.
- **Unbounded ReAct agent:** Unacceptable cost variance, runaway loop risk, and weaker tool-selection guarantees for production SRE automation.
