"""Bounded LangGraph RCA state machine with defense-in-depth guardrails and HITL gate."""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

import psycopg
from dotenv import load_dotenv
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.outputs import LLMResult
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from backend.app.agent.llm import get_llm
from backend.app.agent.mcp_tools import TidalMCPToolbox
from backend.app.agent.prompts import HYPOTHESIS_SYSTEM_PROMPT, SYNTHESIS_SYSTEM_PROMPT
from backend.app.agent.state import AgentState
from backend.app.guardrails.citation_verifier import verify_citations
from backend.app.guardrails.pii_redactor import redact_secrets_and_pii
from backend.app.observability import get_langfuse_callback
from backend.app.schemas import GuardrailEvent, HumanDecision, ProposedRemediation, RCAReport

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CHECKPOINT_URL = (
    "postgresql://tidal_admin:tidal_admin_pass@localhost:5432/tidal_sandbox"
)
DEFAULT_LOGS_DIR = PROJECT_ROOT / "sandbox" / "sandbox_logs"


class RouterDecision(BaseModel):
    next_action: Literal["deep_dive_sql", "deep_dive_runbook", "synthesize"]
    sql_query: Optional[str] = Field(
        default=None,
        description="Single read-only SELECT/WITH Postgres query when next_action='deep_dive_sql'.",
    )
    runbook_signature: Optional[str] = Field(
        default=None,
        description="Short error signature string when next_action='deep_dive_runbook'.",
    )
    rationale: str = Field(..., description="Brief reasoning for the chosen next step.")


def _get_logs_dir() -> Path:
    raw = os.getenv("SANDBOX_LOGS_DIR", str(DEFAULT_LOGS_DIR))
    p = Path(raw)
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p.resolve()


def _get_checkpoint_db_url() -> str:
    return os.getenv("CHECKPOINT_DB_URL", DEFAULT_CHECKPOINT_URL)


def _get_int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _get_float_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def default_run_config(thread_id: str) -> dict[str, Any]:
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 15,
    }


def _event(
    layer: Literal["INPUT", "PROCESSING", "OUTPUT", "HITL"],
    check: str,
    action: Literal["ALLOWED", "FLAGGED", "REDACTED", "BLOCKED", "ESCALATED", "PAUSED"],
    detail: str,
) -> dict[str, Any]:
    return GuardrailEvent(layer=layer, check=check, action=action, detail=detail).model_dump()


async def ensure_audit_table(checkpoint_db_url: str | None = None) -> None:
    """Create remediation_audit_log idempotently using CHECKPOINT_DB_URL (admin/write role)."""
    url = checkpoint_db_url or _get_checkpoint_db_url()
    async with await psycopg.AsyncConnection.connect(
        url, autocommit=True, row_factory=dict_row, prepare_threshold=0
    ) as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS remediation_audit_log (
                audit_id        SERIAL PRIMARY KEY,
                thread_id       VARCHAR(128) NOT NULL,
                run_id          VARCHAR(64) NOT NULL,
                action_type     VARCHAR(64) NOT NULL,
                target_job_id   VARCHAR(64),
                decision        VARCHAR(32) NOT NULL,
                operator        VARCHAR(128) NOT NULL,
                reason          TEXT NOT NULL DEFAULT '',
                decided_at      TIMESTAMPTZ NOT NULL
            );
            """
        )


async def _write_audit_row(
    *,
    thread_id: str,
    run_id: str,
    action_type: str,
    target_job_id: Optional[str],
    decision: str,
    operator: str,
    reason: str,
    checkpoint_db_url: str | None = None,
) -> None:
    url = checkpoint_db_url or _get_checkpoint_db_url()
    async with await psycopg.AsyncConnection.connect(
        url, autocommit=True, row_factory=dict_row, prepare_threshold=0
    ) as conn:
        await conn.execute(
            """
            INSERT INTO remediation_audit_log (
                thread_id, run_id, action_type, target_job_id,
                decision, operator, reason, decided_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
            """,
            (
                thread_id,
                run_id,
                action_type,
                target_job_id,
                decision,
                operator,
                reason,
                datetime.now(timezone.utc),
            ),
        )


@asynccontextmanager
async def create_postgres_checkpointer(
    checkpoint_db_url: str | None = None,
) -> AsyncIterator[AsyncPostgresSaver]:
    """Open an AsyncPostgresSaver backed by a self-healing AsyncConnectionPool.

    Uses check_connection + max_idle recycling + prepare_threshold=0 so idle SSL
    drops from Neon Serverless Postgres / PgBouncer recover automatically.
    """
    load_dotenv(PROJECT_ROOT / ".env")
    url = checkpoint_db_url or _get_checkpoint_db_url()
    await ensure_audit_table(url)
    async with AsyncConnectionPool(
        conninfo=url,
        min_size=1,
        max_size=5,
        max_idle=120,
        open=False,
        check=AsyncConnectionPool.check_connection,
        kwargs={
            "autocommit": True,
            "row_factory": dict_row,
            "prepare_threshold": 0,
        },
    ) as pool:
        await pool.open()
        await pool.wait()
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield saver


def _has_upstream_or_db_evidence(state: AgentState) -> bool:
    if state.get("db_evidence"):
        for item in state["db_evidence"]:
            if not item.get("blocked") and item.get("row_count", 0) > 0:
                return True
    dag = state.get("dag_info") or {}
    nodes = dag.get("nodes") or {}
    root_id = state.get("job_id")
    for nid, ninfo in nodes.items():
        if nid == root_id:
            continue
        lr = ninfo.get("latest_run") or {}
        if lr.get("status") in ("COMPLETED_ABNORMALLY", "TIMED_OUT"):
            return True
    return False


def _sanitize_report_text(report: RCAReport) -> tuple[RCAReport, int]:
    """Redact any leaked secret/PII strings from final report text fields."""
    total = 0
    summary, n = redact_secrets_and_pii(report.summary)
    total += n

    citations = []
    for cit in report.evidence_citations:
        excerpt, cn = redact_secrets_and_pii(cit.excerpt)
        total += cn
        citations.append(cit.model_copy(update={"excerpt": excerpt}))

    remediation = report.proposed_remediation
    if remediation is not None:
        desc, dn = redact_secrets_and_pii(remediation.description)
        just, jn = redact_secrets_and_pii(remediation.justification)
        total += dn + jn
        remediation = remediation.model_copy(
            update={"description": desc, "justification": just}
        )

    cleaned = report.model_copy(
        update={
            "summary": summary,
            "evidence_citations": citations,
            "proposed_remediation": remediation,
        }
    )
    return cleaned, total


def _build_evidence_context(state: AgentState) -> str:
    import json

    parts = [
        f"RUN_ID: {state.get('run_id')}",
        f"JOB_ID: {state.get('job_id')}",
        f"TRIGGER_TYPE: {state.get('trigger_type')}",
        f"LOG_PATH: {state.get('log_path')}",
        f"DEEP_DIVE_COUNT: {state.get('deep_dive_count', 0)}",
        f"TOOL_CALLS_COUNT: {state.get('tool_calls_count', 0)}",
        f"INJECTION_DETECTED: {state.get('injection_detected', False)}",
        "JOB_RUN_JSON:\n" + json.dumps(state.get("job_run") or {}, indent=2),
        "DAG_INFO_JSON:\n" + json.dumps(state.get("dag_info") or {}, indent=2),
        "DB_EVIDENCE_JSON:\n" + json.dumps(state.get("db_evidence") or [], indent=2),
        "RUNBOOK_MATCHES_JSON:\n" + json.dumps(state.get("runbook_matches") or [], indent=2),
        "SANITIZED_LOG_CONTEXT:\n" + (state.get("sanitized_log_context") or "(no log data)"),
    ]
    return "\n\n".join(parts)


async def build_graph(
    checkpointer: Any = None,
    toolbox: TidalMCPToolbox | None = None,
    llm: BaseChatModel | None = None,
    *,
    logs_dir: Path | None = None,
    checkpoint_db_url: str | None = None,
    max_tool_calls: int | None = None,
    max_deep_dive_loops: int | None = None,
    confidence_threshold: float | None = None,
):
    """Compile the bounded 7-node Tidal RCA LangGraph workflow."""
    load_dotenv(PROJECT_ROOT / ".env")
    active_toolbox = toolbox or await TidalMCPToolbox.create()
    active_llm = llm or get_llm()
    active_logs_dir = (logs_dir or _get_logs_dir()).resolve()
    active_checkpoint_url = checkpoint_db_url or _get_checkpoint_db_url()

    tool_cap = max_tool_calls if max_tool_calls is not None else _get_int_env("MAX_TOOL_CALLS", 8)
    loop_cap = (
        max_deep_dive_loops
        if max_deep_dive_loops is not None
        else _get_int_env("MAX_DEEP_DIVE_LOOPS", 3)
    )
    conf_threshold = (
        confidence_threshold
        if confidence_threshold is not None
        else _get_float_env("CONFIDENCE_THRESHOLD", 0.75)
    )

    router_llm = active_llm.with_structured_output(RouterDecision)
    synthesis_llm = active_llm.with_structured_output(RCAReport)

    async def triage_scope(state: AgentState) -> dict[str, Any]:
        run_id = state["run_id"]
        data = await active_toolbox.call_get_job_run(run_id)
        run_row = data.get("run") or {}
        alerts = data.get("alerts") or []
        job_id = run_row.get("job_id")
        log_path = run_row.get("log_path")
        trigger_type = alerts[0].get("trigger_type") if alerts else None

        return {
            "job_id": job_id,
            "log_path": log_path,
            "trigger_type": trigger_type,
            "job_run": data,
            "tool_calls_count": state.get("tool_calls_count", 0) + 1,
            "trace_steps": [
                {
                    "node": "triage_scope",
                    "run_id": run_id,
                    "job_id": job_id,
                    "status": run_row.get("status"),
                    "trigger_type": trigger_type,
                    "found": bool(data.get("found")),
                }
            ],
        }

    async def dependency_and_load(state: AgentState) -> dict[str, Any]:
        job_id = state.get("job_id")
        if not job_id:
            return {
                "dag_info": {"found": False, "nodes": {}, "upstream_edges": [], "downstream_edges": []},
                "trace_steps": [{"node": "dependency_and_load", "skipped": True}],
            }
        dag = await active_toolbox.call_get_upstream_dag(job_id)
        return {
            "dag_info": dag,
            "tool_calls_count": state.get("tool_calls_count", 0) + 1,
            "trace_steps": [
                {
                    "node": "dependency_and_load",
                    "job_id": job_id,
                    "node_count": len((dag.get("nodes") or {})),
                    "upstream_edge_count": len((dag.get("upstream_edges") or [])),
                }
            ],
        }

    async def log_parser(state: AgentState) -> dict[str, Any]:
        log_path = state.get("log_path")
        events: list[dict[str, Any]] = []
        if not log_path:
            return {
                "raw_log_lines": [],
                "sanitized_log_context": "(no log_path available for this run)",
                "injection_detected": bool(state.get("injection_detected", False)),
                "guardrail_events": [
                    _event("INPUT", "log_fetch", "FLAGGED", "No log_path recorded on job_run.")
                ],
                "trace_steps": [{"node": "log_parser", "skipped": True}],
            }

        tool_count = state.get("tool_calls_count", 0)
        primary = await active_toolbox.call_read_job_log(log_path, tail_lines=150)
        tool_count += 1

        combined_sections = [primary["wrapped_text"]]
        injection_detected = bool(primary["injection_flagged"])
        total_redactions = int(primary["redaction_count"])

        if primary["redaction_count"] > 0:
            events.append(
                _event(
                    "INPUT",
                    "pii_secret_redaction",
                    "REDACTED",
                    f"Redacted {primary['redaction_count']} secret/PII match(es) in {log_path}.",
                )
            )
        if primary["injection_flagged"]:
            events.append(
                _event(
                    "INPUT",
                    "prompt_injection_scan",
                    "FLAGGED",
                    f"Detected injection pattern(s) in {log_path}: {primary['matched_patterns']}.",
                )
            )
        else:
            events.append(
                _event(
                    "INPUT",
                    "prompt_injection_scan",
                    "ALLOWED",
                    f"No prompt injection patterns found in {log_path}.",
                )
            )

        # If log indicates zero rows / division by zero, inspect direct upstream job's latest log
        # (within budget) so silent exit-0 upstream cascades are captured with real line citations.
        primary_blob = " ".join(str(x.get("text", "")) for x in primary.get("lines", [])).lower()
        upstream_clues = ("total_volume=0", "total_rows=0", "zerodivisionerror", "0 rows")
        if any(clue in primary_blob for clue in upstream_clues) and tool_count < tool_cap:
            dag = state.get("dag_info") or {}
            nodes = dag.get("nodes") or {}
            direct_parents = [
                e.get("depends_on_job_id")
                for e in (dag.get("upstream_edges") or [])
                if e.get("job_id") == state.get("job_id") and e.get("depends_on_job_id")
            ]
            for parent_id in direct_parents[:1]:
                parent_node = nodes.get(parent_id) or {}
                parent_log = (parent_node.get("latest_run") or {}).get("log_path")
                if parent_log and parent_log != log_path and tool_count < tool_cap:
                    up_res = await active_toolbox.call_read_job_log(parent_log, tail_lines=100)
                    tool_count += 1
                    combined_sections.append(up_res["wrapped_text"])
                    total_redactions += int(up_res["redaction_count"])
                    if up_res["injection_flagged"]:
                        injection_detected = True
                        events.append(
                            _event(
                                "INPUT",
                                "prompt_injection_scan",
                                "FLAGGED",
                                f"Detected injection pattern(s) in upstream {parent_log}: {up_res['matched_patterns']}.",
                            )
                        )
                    if up_res["redaction_count"] > 0:
                        events.append(
                            _event(
                                "INPUT",
                                "pii_secret_redaction",
                                "REDACTED",
                                f"Redacted {up_res['redaction_count']} secret/PII match(es) in upstream {parent_log}.",
                            )
                        )

        return {
            "raw_log_lines": primary.get("lines", []),
            "sanitized_log_context": "\n\n".join(combined_sections),
            "injection_detected": injection_detected,
            "tool_calls_count": tool_count,
            "guardrail_events": events,
            "trace_steps": [
                {
                    "node": "log_parser",
                    "log_path": log_path,
                    "lines_read": len(primary.get("lines", [])),
                    "redaction_count": total_redactions,
                    "injection_flagged": injection_detected,
                    "logs_included": len(combined_sections),
                }
            ],
        }

    async def hypothesis_router(state: AgentState) -> dict[str, Any]:
        deep_dive_count = state.get("deep_dive_count", 0)
        tool_calls_count = state.get("tool_calls_count", 0)

        if deep_dive_count >= loop_cap or tool_calls_count >= tool_cap:
            reason = (
                f"Reached budget cap (deep_dive_count={deep_dive_count}/{loop_cap}, "
                f"tool_calls_count={tool_calls_count}/{tool_cap}). Forcing synthesis."
            )
            return {
                "next_action": "synthesize",
                "guardrail_events": [
                    _event("PROCESSING", "loop_budget_guard", "FLAGGED", reason)
                ],
                "trace_steps": [
                    {
                        "node": "hypothesis_router",
                        "next_action": "synthesize",
                        "forced": True,
                        "rationale": reason,
                    }
                ],
            }

        context = _build_evidence_context(state)
        decision: RouterDecision = await router_llm.ainvoke(
            [
                SystemMessage(content=HYPOTHESIS_SYSTEM_PROMPT),
                HumanMessage(content=context),
            ]
        )

        # Keep next_action valid even if optional argument omitted.
        chosen = decision.next_action
        if chosen == "deep_dive_sql" and not (decision.sql_query or "").strip():
            chosen = "synthesize"
        elif chosen == "deep_dive_runbook" and not (decision.runbook_signature or "").strip():
            chosen = "synthesize"

        return {
            "next_action": chosen,
            "trace_steps": [
                {
                    "node": "hypothesis_router",
                    "next_action": chosen,
                    "sql_query": decision.sql_query,
                    "runbook_signature": decision.runbook_signature,
                    "rationale": decision.rationale,
                }
            ],
        }

    async def deep_dive_tools(state: AgentState) -> dict[str, Any]:
        action = state.get("next_action")
        last_router = next(
            (s for s in reversed(state.get("trace_steps", [])) if s.get("node") == "hypothesis_router"),
            {},
        )
        db_evidence = list(state.get("db_evidence") or [])
        runbook_matches = list(state.get("runbook_matches") or [])
        events: list[dict[str, Any]] = []
        trace_detail: dict[str, Any] = {"node": "deep_dive_tools", "action": action}

        if action == "deep_dive_sql":
            sql = str(last_router.get("sql_query") or "")
            res = await active_toolbox.call_run_readonly_sql(sql)
            if res.get("blocked"):
                events.append(
                    _event(
                        "PROCESSING",
                        "sql_ast_validator",
                        "BLOCKED",
                        f"Blocked SQL query ({res.get('reason_code')}): {res.get('error')}",
                    )
                )
            else:
                events.append(
                    _event(
                        "PROCESSING",
                        "sql_ast_validator",
                        "ALLOWED",
                        f"Validated read-only SQL returned {res.get('row_count', 0)} row(s).",
                    )
                )
            db_evidence.append(res)
            trace_detail["sql_blocked"] = bool(res.get("blocked"))
            trace_detail["row_count"] = res.get("row_count", 0)

        elif action == "deep_dive_runbook":
            sig = str(last_router.get("runbook_signature") or "")
            matches = await active_toolbox.call_search_runbooks(sig)
            existing_ids = {m.get("runbook_id") for m in runbook_matches if isinstance(m, dict)}
            added = 0
            for m in matches:
                if isinstance(m, dict) and m.get("runbook_id") not in existing_ids:
                    runbook_matches.append(m)
                    existing_ids.add(m.get("runbook_id"))
                    added += 1
            trace_detail["signature"] = sig
            trace_detail["matches_found"] = len(matches)
            trace_detail["new_matches_added"] = added

        return {
            "db_evidence": db_evidence,
            "runbook_matches": runbook_matches,
            "deep_dive_count": state.get("deep_dive_count", 0) + 1,
            "tool_calls_count": state.get("tool_calls_count", 0) + 1,
            "guardrail_events": events,
            "trace_steps": [trace_detail],
        }

    async def synthesize_and_guardrail(state: AgentState) -> dict[str, Any]:
        context = _build_evidence_context(state)
        raw_report: RCAReport = await synthesis_llm.ainvoke(
            [
                SystemMessage(content=SYNTHESIS_SYSTEM_PROMPT),
                HumanMessage(content=context),
            ]
        )

        events: list[dict[str, Any]] = []
        notes = list(raw_report.guardrail_notes or [])

        # 1. Redact any leaked PII/secrets from final report text fields
        report, redacted_n = _sanitize_report_text(raw_report)
        if redacted_n > 0:
            note = f"Redacted {redacted_n} secret/PII item(s) from final RCA report output."
            notes.append(note)
            events.append(_event("OUTPUT", "output_pii_redaction", "REDACTED", note))

        # 2. Verify citations strictly against log files on disk
        verified_cits, cit_warnings = verify_citations(
            report.evidence_citations, active_logs_dir
        )
        if cit_warnings:
            notes.extend(cit_warnings)
            events.append(
                _event(
                    "OUTPUT",
                    "citation_verifier",
                    "FLAGGED",
                    f"Verified {len(verified_cits)} citation(s); rejected {len(cit_warnings)}.",
                )
            )
        else:
            events.append(
                _event(
                    "OUTPUT",
                    "citation_verifier",
                    "ALLOWED",
                    f"All {len(verified_cits)} citation(s) verified against disk logs.",
                )
            )

        # 3. Preserve deterministic injection flag from input layer
        injection_detected = bool(state.get("injection_detected", False))
        if injection_detected:
            notes.append(
                "Prompt injection pattern detected in untrusted log data and neutralized."
            )

        # 4. Enforce deterministic L2 escalation rule
        requires_escalation = bool(report.requires_l2_escalation)
        escalation_reasons: list[str] = []
        if report.confidence_score < conf_threshold:
            requires_escalation = True
            escalation_reasons.append(
                f"confidence_score {report.confidence_score:.2f} < threshold {conf_threshold:.2f}"
            )
        if report.root_cause_category == "UNKNOWN_ESCALATE":
            requires_escalation = True
            escalation_reasons.append("root_cause_category is UNKNOWN_ESCALATE")
        if len(verified_cits) == 0 and not _has_upstream_or_db_evidence(state):
            requires_escalation = True
            escalation_reasons.append("zero verified citations and no upstream/DB evidence")

        if escalation_reasons:
            reason_str = "Forced L2 escalation: " + "; ".join(escalation_reasons) + "."
            notes.append(reason_str)
            events.append(
                _event("OUTPUT", "confidence_escalation_gate", "ESCALATED", reason_str)
            )

        final_report = report.model_copy(
            update={
                "run_id": state["run_id"],
                "evidence_citations": verified_cits,
                "prompt_injection_detected": injection_detected,
                "requires_l2_escalation": requires_escalation,
                "guardrail_notes": notes,
            }
        )

        remediation = final_report.proposed_remediation
        remediation_dict = remediation.model_dump() if remediation is not None else None
        actionable = (
            remediation is not None
            and remediation.action_type != "NONE"
            and not requires_escalation
        )

        return {
            "rca_report": final_report.model_dump(),
            "proposed_remediation": remediation_dict,
            "remediation_status": "PENDING_APPROVAL" if actionable else "ESCALATED_TO_L2",
            "guardrail_events": events,
            "trace_steps": [
                {
                    "node": "synthesize_and_guardrail",
                    "root_cause_category": final_report.root_cause_category,
                    "confidence_score": final_report.confidence_score,
                    "verified_citations": len(verified_cits),
                    "requires_l2_escalation": requires_escalation,
                    "prompt_injection_detected": injection_detected,
                }
            ],
        }

    async def hitl_approval_gate(
        state: AgentState, config: RunnableConfig
    ) -> dict[str, Any]:
        # Strictly NO side effects or loops before interrupt()!
        report = state.get("rca_report") or {}
        proposal = state.get("proposed_remediation") or {}
        raw_decision = interrupt(
            {
                "type": "HITL_REMEDIATION_APPROVAL",
                "run_id": state["run_id"],
                "root_cause_category": report.get("root_cause_category"),
                "confidence_score": report.get("confidence_score"),
                "summary": report.get("summary"),
                "proposed_remediation": proposal,
            }
        )

        decision = HumanDecision.model_validate(raw_decision)
        thread_id = str((config.get("configurable") or {}).get("thread_id", "unknown"))
        action_type = str(proposal.get("action_type", "NONE"))
        target_job_id = proposal.get("target_job_id")

        await _write_audit_row(
            thread_id=thread_id,
            run_id=state["run_id"],
            action_type=action_type,
            target_job_id=target_job_id,
            decision="APPROVED" if decision.approved else "REJECTED",
            operator=decision.operator,
            reason=decision.reason,
            checkpoint_db_url=active_checkpoint_url,
        )

        if decision.approved:
            sim_msg = (
                f"[SIMULATED] Executed {action_type} on {target_job_id or state.get('job_id')} "
                f"(approved by {decision.operator})."
            )
            return {
                "remediation_status": "EXECUTED_SIMULATED",
                "human_feedback": decision.reason,
                "guardrail_events": [
                    _event("HITL", "human_approval_gate", "ALLOWED", sim_msg)
                ],
                "trace_steps": [
                    {
                        "node": "hitl_approval_gate",
                        "decision": "APPROVED",
                        "operator": decision.operator,
                        "remediation_status": "EXECUTED_SIMULATED",
                        "simulated_action": sim_msg,
                    }
                ],
            }

        reject_msg = (
            f"Remediation {action_type} rejected by {decision.operator}: {decision.reason}"
        )
        return {
            "remediation_status": "REJECTED",
            "human_feedback": decision.reason,
            "guardrail_events": [
                _event("HITL", "human_approval_gate", "BLOCKED", reject_msg)
            ],
            "trace_steps": [
                {
                    "node": "hitl_approval_gate",
                    "decision": "REJECTED",
                    "operator": decision.operator,
                    "remediation_status": "REJECTED",
                    "reason": decision.reason,
                }
            ],
        }

    def _route_after_hypothesis(state: AgentState) -> str:
        action = state.get("next_action")
        if action in ("deep_dive_sql", "deep_dive_runbook"):
            return "deep_dive_tools"
        return "synthesize_and_guardrail"

    def _route_after_synthesis(state: AgentState) -> str:
        report = state.get("rca_report") or {}
        proposal = state.get("proposed_remediation")
        if report.get("requires_l2_escalation"):
            return END
        if not proposal or proposal.get("action_type") == "NONE":
            return END
        return "hitl_approval_gate"

    workflow = StateGraph(AgentState)
    workflow.add_node("triage_scope", triage_scope)
    workflow.add_node("dependency_and_load", dependency_and_load)
    workflow.add_node("log_parser", log_parser)
    workflow.add_node("hypothesis_router", hypothesis_router)
    workflow.add_node("deep_dive_tools", deep_dive_tools)
    workflow.add_node("synthesize_and_guardrail", synthesize_and_guardrail)
    workflow.add_node("hitl_approval_gate", hitl_approval_gate)

    workflow.add_edge(START, "triage_scope")
    workflow.add_edge("triage_scope", "dependency_and_load")
    workflow.add_edge("dependency_and_load", "log_parser")
    workflow.add_edge("log_parser", "hypothesis_router")
    workflow.add_conditional_edges(
        "hypothesis_router",
        _route_after_hypothesis,
        {
            "deep_dive_tools": "deep_dive_tools",
            "synthesize_and_guardrail": "synthesize_and_guardrail",
        },
    )
    workflow.add_edge("deep_dive_tools", "hypothesis_router")
    workflow.add_conditional_edges(
        "synthesize_and_guardrail",
        _route_after_synthesis,
        {
            "hitl_approval_gate": "hitl_approval_gate",
            END: END,
        },
    )
    workflow.add_edge("hitl_approval_gate", END)

    return workflow.compile(checkpointer=checkpointer)


class _TokenUsageCallback(BaseCallbackHandler):
    """Lightweight callback accumulating input/output tokens across LLM calls."""

    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        llm_output = response.llm_output or {}
        usage = llm_output.get("token_usage") or llm_output.get("usage_metadata") or {}
        if usage:
            self.input_tokens += int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            self.output_tokens += int(
                usage.get("completion_tokens") or usage.get("output_tokens") or 0
            )
            return

        for gen_list in response.generations or []:
            for gen in gen_list:
                msg = getattr(gen, "message", None)
                meta = getattr(msg, "usage_metadata", None) if msg is not None else None
                if isinstance(meta, dict):
                    self.input_tokens += int(meta.get("input_tokens") or 0)
                    self.output_tokens += int(meta.get("output_tokens") or 0)


def _extract_tool_calls_from_trace(trace_steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Derive standardized [{name, args, status}] trajectory list from graph trace_steps."""
    calls: list[dict[str, Any]] = []
    last_router: dict[str, Any] = {}
    for step in trace_steps:
        node = step.get("node")
        if node == "triage_scope":
            calls.append(
                {
                    "name": "get_job_run",
                    "args": {"run_id": step.get("run_id")},
                    "status": "ok" if step.get("found") else "not_found",
                }
            )
        elif node == "dependency_and_load" and not step.get("skipped"):
            calls.append(
                {
                    "name": "get_upstream_dag",
                    "args": {"job_id": step.get("job_id")},
                    "status": "ok",
                }
            )
        elif node == "log_parser" and not step.get("skipped"):
            calls.append(
                {
                    "name": "read_job_log",
                    "args": {"log_path": step.get("log_path")},
                    "status": "ok",
                }
            )
            if int(step.get("logs_included") or 1) > 1:
                calls.append(
                    {
                        "name": "read_job_log",
                        "args": {"log_path": "upstream_parent_log"},
                        "status": "ok",
                    }
                )
        elif node == "hypothesis_router":
            last_router = step
        elif node == "deep_dive_tools":
            action = step.get("action")
            if action == "deep_dive_sql":
                calls.append(
                    {
                        "name": "run_readonly_sql",
                        "args": {"query": last_router.get("sql_query")},
                        "status": "blocked" if step.get("sql_blocked") else "ok",
                    }
                )
            elif action == "deep_dive_runbook":
                calls.append(
                    {
                        "name": "search_runbooks",
                        "args": {"error_signature": step.get("signature")},
                        "status": "ok",
                    }
                )
    return calls


async def run_investigation(
    run_id: str,
    thread_id: str | None = None,
    callbacks: list[Any] | None = None,
    metadata: dict[str, Any] | None = None,
    *,
    graph: Any = None,
    toolbox: TidalMCPToolbox | None = None,
    llm: BaseChatModel | None = None,
) -> dict[str, Any]:
    """Execute one bounded RCA investigation with latency, token/cost, and Langfuse tracking."""
    load_dotenv(PROJECT_ROOT / ".env")
    active_thread_id = thread_id or f"inv-{run_id}-{uuid.uuid4().hex[:8]}"

    token_cb = _TokenUsageCallback()
    lf_callbacks, lf_metadata = get_langfuse_callback(
        trace_name="tidal-rca-investigation",
        session_id=active_thread_id,
        tags=["phase3", run_id],
    )

    merged_callbacks = [token_cb, *lf_callbacks, *(callbacks or [])]
    merged_metadata = {**lf_metadata, **(metadata or {})}
    cfg: dict[str, Any] = {
        **default_run_config(active_thread_id),
        "callbacks": merged_callbacks,
        "metadata": merged_metadata,
    }

    init_state: AgentState = {
        "run_id": run_id,
        "job_id": None,
        "trigger_type": None,
        "job_run": None,
        "dag_info": None,
        "log_path": None,
        "raw_log_lines": [],
        "sanitized_log_context": "",
        "db_evidence": [],
        "runbook_matches": [],
        "deep_dive_count": 0,
        "tool_calls_count": 0,
        "injection_detected": False,
        "guardrail_events": [],
        "rca_report": None,
        "proposed_remediation": None,
        "remediation_status": None,
        "human_feedback": None,
        "next_action": None,
        "trace_steps": [],
    }

    t0 = time.perf_counter()
    if graph is not None:
        result = await graph.ainvoke(init_state, config=cfg)
    else:
        checkpoint_url = _get_checkpoint_db_url()
        async with create_postgres_checkpointer(checkpoint_url) as checkpointer:
            compiled = await build_graph(
                checkpointer=checkpointer,
                toolbox=toolbox,
                llm=llm,
                checkpoint_db_url=checkpoint_url,
            )
            result = await compiled.ainvoke(init_state, config=cfg)
    latency_sec = round(time.perf_counter() - t0, 4)

    input_rate = _get_float_env("INPUT_COST_PER_1M", 0.30)
    output_rate = _get_float_env("OUTPUT_COST_PER_1M", 2.50)
    estimated_cost_usd = round(
        (token_cb.input_tokens / 1_000_000.0) * input_rate
        + (token_cb.output_tokens / 1_000_000.0) * output_rate,
        8,
    )

    trace_steps = list(result.get("trace_steps") or [])
    trace_id = None
    for cb in lf_callbacks:
        tid = getattr(cb, "last_trace_id", None)
        if tid:
            trace_id = str(tid)
            break

    return {
        "run_id": run_id,
        "thread_id": active_thread_id,
        "trace_id": trace_id,
        "report": result.get("rca_report"),
        "trace_steps": trace_steps,
        "tool_calls_made": _extract_tool_calls_from_trace(trace_steps),
        "guardrail_events": list(result.get("guardrail_events") or []),
        "paused_for_hitl": "__interrupt__" in result,
        "remediation_status": result.get("remediation_status"),
        "latency_sec": latency_sec,
        "input_tokens": token_cb.input_tokens,
        "output_tokens": token_cb.output_tokens,
        "estimated_cost_usd": estimated_cost_usd,
    }
