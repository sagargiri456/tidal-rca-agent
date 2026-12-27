"""FastAPI backend with native SSE streaming for the Tidal RCA AI Agent."""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, time as dt_time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.sse import EventSourceResponse, ServerSentEvent
from langgraph.types import Command
from psycopg.rows import dict_row

from backend.app.agent.graph import (
    _TokenUsageCallback,
    build_graph,
    create_postgres_checkpointer,
    default_run_config,
)
from backend.app.agent.state import AgentState
from backend.app.guardrails.pii_redactor import redact_secrets_and_pii
from backend.app.observability import (
    flush_observability,
    get_langfuse_callback,
    is_langfuse_configured,
)
from backend.app.schemas import HumanDecision

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(PROJECT_ROOT / ".env")

DEFAULT_ADMIN_URL = "postgresql://tidal_admin:tidal_admin_pass@localhost:5432/tidal_sandbox"
DEFAULT_RO_URL = "postgresql://tidal_agent_ro:tidal_ro_pass@localhost:5432/tidal_sandbox"
DEFAULT_LOGS_DIR = PROJECT_ROOT / "sandbox" / "sandbox_logs"
EVAL_RESULTS_PATH = PROJECT_ROOT / "evals" / "results" / "latest_eval.json"

# Neutral UI labels (do NOT expose ground-truth root cause answers before investigation)
SCENARIO_LABELS: dict[str, str] = {
    "RUN_001": "Margin Calculation Crash",
    "RUN_002": "GL Posting Failure",
    "RUN_003": "Inbound Payroll Transfer",
    "RUN_004": "Settlement API Export",
    "RUN_005": "Legacy Bridge Sync",
    "RUN_006": "Finance Close SLA Breach",
    "RUN_007": "Analytics Parquet Ingest",
    "RUN_008": "Pooled Trade Loader",
    "RUN_009": "Account Balance Sweep",
    "RUN_010": "Claims CSV Copy",
    "RUN_011": "Regulatory Export Archive",
    "RUN_012": "Monthly Partition Query",
    "RUN_013": "High-Volume Tick Aggregation",
    "RUN_014": "Settlement File Load",
    "RUN_015": "Vendor Poll Bridge",
}


def _get_ro_url() -> str:
    return os.getenv("POSTGRES_RO_URL", DEFAULT_RO_URL)


def _get_admin_url() -> str:
    return os.getenv("POSTGRES_ADMIN_URL", DEFAULT_ADMIN_URL)


def _get_checkpoint_url() -> str:
    return os.getenv("CHECKPOINT_DB_URL", _get_admin_url())


def _get_logs_dir() -> Path:
    raw = os.getenv("SANDBOX_LOGS_DIR", str(DEFAULT_LOGS_DIR))
    p = Path(raw)
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p.resolve()


def _serialize(value: Any) -> Any:
    if isinstance(value, (datetime, date, dt_time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: _serialize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_serialize(v) for v in value]
    return value


def _resolve_safe_log_path(filename: str) -> Path:
    if not filename or "\x00" in filename:
        raise ValueError("Invalid log filename.")
    # Reject obvious traversal components before resolving too
    if ".." in Path(filename).parts:
        raise ValueError("Path traversal detected.")
    logs_root = _get_logs_dir()
    candidate = Path(filename)
    resolved = (
        candidate.resolve()
        if candidate.is_absolute()
        else (logs_root / candidate).resolve()
    )
    if not resolved.is_relative_to(logs_root) or resolved == logs_root:
        raise ValueError("Access denied: path resolves outside SANDBOX_LOGS_DIR.")
    return resolved


def _auto_seed_if_needed() -> None:
    """For ephemeral cloud deploys: ensure logs exist & seed ONLY when job_runs is empty."""
    from sandbox import seed_incidents

    logs_dir = _get_logs_dir()
    scripts_dir = PROJECT_ROOT / "sandbox" / "mock_scripts"
    admin_url = _get_admin_url()

    # Always ensure logs exist on ephemeral container filesystem
    if not (logs_dir / "run_001_calc_margins.log").exists():
        seed_incidents.generate_mock_files(logs_dir, scripts_dir)

    with psycopg.connect(admin_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = 'job_runs'
                );
                """
            )
            has_table = bool(cur.fetchone()[0])
            if not has_table:
                schema_sql = (PROJECT_ROOT / "sandbox" / "schema.sql").read_text(
                    encoding="utf-8"
                )
                cur.execute(schema_sql)
                conn.commit()

            cur.execute("SELECT count(*) FROM job_runs;")
            run_count = int(cur.fetchone()[0])

    if run_count == 0:
        logger.info("AUTO_SEED_ON_STARTUP: job_runs empty; seeding sandbox scenarios.")
        seed_incidents.seed_database(admin_url, logs_dir, scripts_dir)
    else:
        logger.info(
            "AUTO_SEED_ON_STARTUP: job_runs already populated (%d rows); preserving DB and audit log.",
            run_count,
        )


def _initial_state(run_id: str) -> AgentState:
    return {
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


def _summarize_step(node_name: str, update: dict[str, Any]) -> str:
    steps = update.get("trace_steps") or []
    last = steps[-1] if steps and isinstance(steps[-1], dict) else {}
    if node_name == "triage_scope":
        return f"Loaded {last.get('job_id') or 'job'} ({last.get('status') or 'unknown'})"
    if node_name == "dependency_and_load":
        return (
            f"Traversed DAG: {last.get('node_count', 0)} node(s), "
            f"{last.get('upstream_edge_count', 0)} upstream edge(s)"
        )
    if node_name == "log_parser":
        return (
            f"Read {last.get('lines_read', 0)} line(s) from {last.get('log_path')}; "
            f"redactions={last.get('redaction_count', 0)}, injection={last.get('injection_flagged', False)}"
        )
    if node_name == "hypothesis_router":
        return f"Next action: {last.get('next_action')} ({last.get('rationale', '')[:90]})"
    if node_name == "deep_dive_tools":
        action = last.get("action")
        if action == "deep_dive_sql":
            status = "BLOCKED" if last.get("sql_blocked") else f"{last.get('row_count', 0)} row(s)"
            return f"SQL deep-dive: {status}"
        return f"Runbook search '{last.get('signature', '')}': {last.get('matches_found', 0)} match(es)"
    if node_name == "synthesize_and_guardrail":
        return (
            f"Synthesized {last.get('root_cause_category')} "
            f"(conf={last.get('confidence_score')}, verified_cits={last.get('verified_citations')})"
        )
    if node_name == "hitl_approval_gate":
        return f"HITL gate: {last.get('remediation_status') or 'completed'}"
    return f"Executed {node_name}"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    load_dotenv(PROJECT_ROOT / ".env")
    auto_seed = os.getenv("AUTO_SEED_ON_STARTUP", "false").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    if auto_seed:
        try:
            _auto_seed_if_needed()
        except Exception as exc:
            logger.exception("AUTO_SEED_ON_STARTUP failed: %s", exc)

    checkpoint_url = _get_checkpoint_url()
    app.state.graph = None
    app.state.checkpointer = None
    try:
        async with create_postgres_checkpointer(checkpoint_url) as checkpointer:
            app.state.checkpointer = checkpointer
            app.state.graph = await build_graph(
                checkpointer=checkpointer,
                checkpoint_db_url=checkpoint_url,
            )
            logger.info("FastAPI lifespan initialized checkpointer and compiled LangGraph.")
            yield
    finally:
        app.state.graph = None
        app.state.checkpointer = None


app = FastAPI(
    title="Tidal RCA AI Agent API",
    version="1.0.0",
    lifespan=lifespan,
)

raw_origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:3000")
allowed_origins = [o.strip() for o in raw_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, Any]:
    db_status = "disconnected"
    scenarios_count = 0
    try:
        with psycopg.connect(_get_ro_url(), connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM job_runs WHERE run_id ~ '^RUN_[0-9]{3}$';"
                )
                scenarios_count = int(cur.fetchone()[0])
        db_status = "connected"
    except Exception as exc:
        logger.warning("Health DB check failed: %s", exc)

    return {
        "status": "ok" if db_status == "connected" else "degraded",
        "db": db_status,
        "scenarios_count": scenarios_count,
        "langfuse_enabled": is_langfuse_configured(),
    }


@app.get("/api/scenarios")
def list_scenarios() -> list[dict[str, Any]]:
    try:
        with psycopg.connect(_get_ro_url(), row_factory=dict_row, connect_timeout=5) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        r.run_id,
                        r.job_id,
                        j.job_name,
                        r.status,
                        r.exit_code,
                        r.start_time,
                        a.trigger_type,
                        a.severity
                    FROM job_runs r
                    JOIN job_definitions j ON j.job_id = r.job_id
                    LEFT JOIN LATERAL (
                        SELECT trigger_type, severity
                        FROM event_alerts ea
                        WHERE ea.run_id = r.run_id
                        ORDER BY ea.triggered_at DESC, ea.alert_id DESC
                        LIMIT 1
                    ) a ON TRUE
                    WHERE r.run_id ~ '^RUN_[0-9]{3}$'
                    ORDER BY r.run_id ASC;
                    """
                )
                rows = cur.fetchall()
    except Exception as exc:
        logger.warning("Failed to list scenarios: %s", exc)
        raise HTTPException(status_code=503, detail="Database unavailable.") from exc

    result: list[dict[str, Any]] = []
    for row in rows:
        item = _serialize(dict(row))
        item["category_hint"] = SCENARIO_LABELS.get(item["run_id"], item["job_name"])
        result.append(item)
    return result


def _layout_dag_layers(
    node_ids: list[str],
    edges: list[dict[str, Any]],
) -> dict[str, tuple[int, int]]:
    """Compute left-to-right topological layer coordinates (x, y) without overlap."""
    node_set = set(node_ids)
    parents: dict[str, list[str]] = defaultdict(list)
    children: dict[str, list[str]] = defaultdict(list)
    indegree: dict[str, int] = {nid: 0 for nid in node_ids}

    for edge in edges:
        src = edge["source"]
        tgt = edge["target"]
        if src in node_set and tgt in node_set and src != tgt:
            children[src].append(tgt)
            parents[tgt].append(src)
            indegree[tgt] += 1

    layer: dict[str, int] = {nid: 0 for nid in node_ids}
    queue: deque[str] = deque(sorted(nid for nid, deg in indegree.items() if deg == 0))
    visited = 0
    while queue:
        curr = queue.popleft()
        visited += 1
        for nxt in sorted(children[curr]):
            layer[nxt] = max(layer[nxt], layer[curr] + 1)
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    # Fallback for any node left in a cycle
    if visited < len(node_ids):
        for nid in sorted(node_ids):
            if nid not in layer:
                layer[nid] = 0

    by_layer: dict[int, list[str]] = defaultdict(list)
    for nid in sorted(node_ids):
        by_layer[layer[nid]].append(nid)

    positions: dict[str, tuple[int, int]] = {}
    for col, group in sorted(by_layer.items()):
        total_height = (len(group) - 1) * 145
        y_start = -total_height // 2
        for idx, nid in enumerate(group):
            positions[nid] = (col * 290 + 40, y_start + idx * 145 + 160)
    return positions


@app.get("/api/dag/{job_id}")
def get_dag(job_id: str) -> dict[str, Any]:
    try:
        with psycopg.connect(_get_ro_url(), row_factory=dict_row, connect_timeout=5) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT job_id FROM job_definitions WHERE job_id = %s;",
                    (job_id,),
                )
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")

                discovered: set[str] = {job_id}
                edge_rows: list[dict[str, Any]] = []
                seen_edges: set[tuple[str, str]] = set()
                queue: deque[str] = deque([job_id])
                visited: set[str] = set()

                while queue:
                    curr = queue.popleft()
                    if curr in visited:
                        continue
                    visited.add(curr)
                    cur.execute(
                        """
                        SELECT dependency_id, job_id, depends_on_job_id, required_status, dependency_type
                        FROM job_dependencies
                        WHERE (job_id = %s OR depends_on_job_id = %s)
                          AND depends_on_job_id IS NOT NULL
                        ORDER BY dependency_id ASC;
                        """,
                        (curr, curr),
                    )
                    for row in cur.fetchall():
                        src = row["depends_on_job_id"]
                        tgt = row["job_id"]
                        if (src, tgt) not in seen_edges:
                            seen_edges.add((src, tgt))
                            edge_rows.append(row)
                        for nid in (src, tgt):
                            discovered.add(nid)
                            if nid not in visited:
                                queue.append(nid)

                job_ids = sorted(discovered)
                cur.execute(
                    """
                    SELECT
                        j.job_id,
                        j.job_name,
                        j.job_type,
                        j.agent_host,
                        j.owner_team,
                        lr.run_id AS latest_run_id,
                        lr.status AS latest_status,
                        lr.exit_code AS latest_exit_code,
                        lr.duration_sec AS latest_duration_sec,
                        lr.log_path AS latest_log_path
                    FROM job_definitions j
                    LEFT JOIN LATERAL (
                        SELECT run_id, status, exit_code, duration_sec, log_path
                        FROM job_runs r
                        WHERE r.job_id = j.job_id
                        ORDER BY r.start_time DESC NULLS LAST, r.run_id DESC
                        LIMIT 1
                    ) lr ON TRUE
                    WHERE j.job_id = ANY(%s)
                    ORDER BY j.job_id ASC;
                    """,
                    (job_ids,),
                )
                node_rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Failed to fetch DAG for %s: %s", job_id, exc)
        raise HTTPException(status_code=503, detail="Database unavailable.") from exc

    status_by_id = {r["job_id"]: r["latest_status"] for r in node_rows}
    rf_edges: list[dict[str, Any]] = []
    for row in edge_rows:
        src = row["depends_on_job_id"]
        tgt = row["job_id"]
        tgt_failed = status_by_id.get(tgt) in ("COMPLETED_ABNORMALLY", "TIMED_OUT")
        rf_edges.append(
            {
                "id": f"e-{src}-{tgt}",
                "source": src,
                "target": tgt,
                "animated": bool(tgt_failed or tgt == job_id),
                "label": row["required_status"],
                "data": {
                    "dependency_type": row["dependency_type"],
                    "required_status": row["required_status"],
                },
            }
        )

    positions = _layout_dag_layers(job_ids, rf_edges)
    rf_nodes: list[dict[str, Any]] = []
    for row in node_rows:
        nid = row["job_id"]
        x, y = positions.get(nid, (40, 160))
        rf_nodes.append(
            {
                "id": nid,
                "type": "tidalNode",
                "position": {"x": x, "y": y},
                "data": _serialize(
                    {
                        "job_id": nid,
                        "job_name": row["job_name"],
                        "job_type": row["job_type"],
                        "agent_host": row["agent_host"],
                        "owner_team": row["owner_team"],
                        "run_id": row["latest_run_id"],
                        "status": row["latest_status"] or "WAITING_ON_DEPENDENCIES",
                        "exit_code": row["latest_exit_code"],
                        "duration_sec": row["latest_duration_sec"],
                        "log_path": row["latest_log_path"],
                        "is_target": nid == job_id,
                    }
                ),
            }
        )

    return {"root_job_id": job_id, "nodes": rf_nodes, "edges": rf_edges}


@app.get("/api/logs/{filename:path}")
def get_log_file(filename: str) -> dict[str, Any]:
    try:
        resolved = _resolve_safe_log_path(filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not resolved.exists() or not resolved.is_file():
        raise HTTPException(status_code=404, detail=f"Log file '{filename}' not found.")

    raw_lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    redacted_lines: list[dict[str, Any]] = []
    for idx, line in enumerate(raw_lines, start=1):
        safe_text, _ = redact_secrets_and_pii(line)
        redacted_lines.append({"line": idx, "text": safe_text})

    return {"filename": filename, "total_lines": len(redacted_lines), "lines": redacted_lines}


@app.post("/api/investigate/{run_id}", response_class=EventSourceResponse)
async def investigate_run(
    run_id: str,
    response: Response,
) -> AsyncIterator[ServerSentEvent]:
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"

    graph = getattr(app.state, "graph", None)
    if graph is None:
        yield ServerSentEvent(
            event="error",
            data={"message": "Agent graph is not initialized."},
        )
        return

    thread_id = f"ui-{run_id}-{uuid.uuid4().hex[:8]}"
    token_cb = _TokenUsageCallback()
    lf_callbacks, lf_metadata = get_langfuse_callback(
        trace_name="tidal-rca-ui-investigation",
        session_id=thread_id,
        tags=["phase4-ui", run_id],
    )
    cfg: dict[str, Any] = {
        **default_run_config(thread_id),
        "callbacks": [token_cb, *lf_callbacks],
        "metadata": lf_metadata,
    }

    t0 = time.perf_counter()
    emitted_guardrails = 0
    paused_payload: dict[str, Any] | None = None
    final_status = "COMPLETED"
    last_report: dict[str, Any] | None = None

    try:
        async for part in graph.astream(
            _initial_state(run_id),
            config=cfg,
            stream_mode=["updates", "values"],
            version="v2",
        ):
            part_type = part.get("type")
            data = part.get("data")

            if part_type == "updates" and isinstance(data, dict):
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                for node_name, update in data.items():
                    if node_name == "__interrupt__":
                        continue
                    if not isinstance(update, dict):
                        continue
                    yield ServerSentEvent(
                        event="step",
                        data={
                            "node": node_name,
                            "summary": _summarize_step(node_name, update),
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "elapsed_ms": elapsed_ms,
                            "detail": _serialize(
                                (update.get("trace_steps") or [{}])[-1]
                                if update.get("trace_steps")
                                else {}
                            ),
                        },
                    )
                    new_events = update.get("guardrail_events") or []
                    for ev in new_events:
                        emitted_guardrails += 1
                        yield ServerSentEvent(
                            event="guardrail",
                            data=_serialize(ev),
                        )
                    if update.get("rca_report"):
                        last_report = _serialize(update["rca_report"])
                        latency_sec = round(time.perf_counter() - t0, 3)
                        input_rate = float(os.getenv("INPUT_COST_PER_1M", "0.30"))
                        output_rate = float(os.getenv("OUTPUT_COST_PER_1M", "2.50"))
                        est_cost = round(
                            (token_cb.input_tokens / 1_000_000.0) * input_rate
                            + (token_cb.output_tokens / 1_000_000.0) * output_rate,
                            6,
                        )
                        yield ServerSentEvent(
                            event="report",
                            data={
                                "report": last_report,
                                "metrics": {
                                    "latency_sec": latency_sec,
                                    "input_tokens": token_cb.input_tokens,
                                    "output_tokens": token_cb.output_tokens,
                                    "estimated_cost_usd": est_cost,
                                },
                            },
                        )

            elif part_type == "values" and isinstance(data, dict):
                interrupts = data.get("interrupts") or data.get("__interrupt__")
                if interrupts:
                    first_int = interrupts[0]
                    val = getattr(first_int, "value", None)
                    if val is None and isinstance(first_int, dict):
                        val = first_int.get("value", first_int)
                    paused_payload = _serialize(val)

        # Confirm interrupt state deterministically via aget_state
        state_snap = await graph.aget_state(cfg)
        if state_snap and getattr(state_snap, "interrupts", None):
            first_int = state_snap.interrupts[0]
            paused_payload = _serialize(getattr(first_int, "value", first_int))

        if paused_payload is not None:
            final_status = "PAUSED_FOR_HITL"
            yield ServerSentEvent(
                event="hitl_required",
                data={
                    "thread_id": thread_id,
                    "proposal": paused_payload.get("proposed_remediation", paused_payload),
                    "context": paused_payload,
                },
            )
        elif last_report and last_report.get("requires_l2_escalation"):
            final_status = "ESCALATED_TO_L2"

        yield ServerSentEvent(
            event="done",
            data={
                "thread_id": thread_id,
                "status": final_status,
                "guardrail_count": emitted_guardrails,
            },
        )
    except Exception as exc:
        logger.exception("SSE investigation error for %s: %s", run_id, exc)
        yield ServerSentEvent(
            event="error",
            data={"message": "Investigation failed; check backend logs for details."},
        )
    finally:
        flush_observability()


@app.post("/api/approve/{thread_id}")
async def approve_remediation(thread_id: str, decision: HumanDecision) -> dict[str, Any]:
    graph = getattr(app.state, "graph", None)
    if graph is None:
        raise HTTPException(status_code=503, detail="Agent graph is not initialized.")

    cfg = default_run_config(thread_id)
    state_snap = await graph.aget_state(cfg)
    if state_snap is None or not getattr(state_snap, "values", None):
        raise HTTPException(status_code=404, detail=f"Thread '{thread_id}' not found.")

    if not getattr(state_snap, "interrupts", None):
        raise HTTPException(
            status_code=409,
            detail=f"Thread '{thread_id}' is not paused at an approval interrupt.",
        )

    resumed = await graph.ainvoke(Command(resume=decision.model_dump()), config=cfg)
    steps = resumed.get("trace_steps") or []
    hitl_step = next(
        (s for s in reversed(steps) if isinstance(s, dict) and s.get("node") == "hitl_approval_gate"),
        {},
    )

    audit_entry: dict[str, Any] | None = None
    try:
        async with await psycopg.AsyncConnection.connect(
            _get_checkpoint_url(), autocommit=True, row_factory=dict_row
        ) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT audit_id, thread_id, run_id, action_type, target_job_id,
                           decision, operator, reason, decided_at
                    FROM remediation_audit_log
                    WHERE thread_id = %s
                    ORDER BY audit_id DESC
                    LIMIT 1;
                    """,
                    (thread_id,),
                )
                row = await cur.fetchone()
                if row:
                    audit_entry = _serialize(dict(row))
    except Exception as exc:
        logger.warning("Failed to fetch created audit row for %s: %s", thread_id, exc)

    return _serialize(
        {
            "thread_id": thread_id,
            "remediation_status": resumed.get("remediation_status"),
            "remediation_result": hitl_step.get("simulated_action")
            or hitl_step.get("reason")
            or "",
            "audit_entry": audit_entry,
        }
    )


@app.get("/api/audit-log")
def get_audit_log(limit: int = Query(default=25, ge=1, le=100)) -> list[dict[str, Any]]:
    try:
        with psycopg.connect(
            _get_checkpoint_url(), row_factory=dict_row, connect_timeout=5
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.tables
                        WHERE table_schema = 'public' AND table_name = 'remediation_audit_log'
                    );
                    """
                )
                if not cur.fetchone()["exists"]:
                    return []
                cur.execute(
                    """
                    SELECT audit_id, thread_id, run_id, action_type, target_job_id,
                           decision, operator, reason, decided_at
                    FROM remediation_audit_log
                    ORDER BY decided_at DESC, audit_id DESC
                    LIMIT %s;
                    """,
                    (limit,),
                )
                return [_serialize(dict(r)) for r in cur.fetchall()]
    except Exception as exc:
        logger.warning("Failed to read audit log: %s", exc)
        raise HTTPException(status_code=503, detail="Database unavailable.") from exc


@app.get("/api/evals/latest")
def get_latest_evals() -> dict[str, Any]:
    if not EVAL_RESULTS_PATH.exists():
        return {
            "available": False,
            "message": "Run evals/run_evals.py to generate metrics",
        }
    try:
        payload = json.loads(EVAL_RESULTS_PATH.read_text(encoding="utf-8"))
        return {"available": True, **payload}
    except Exception as exc:
        logger.warning("Failed to parse latest_eval.json: %s", exc)
        return {
            "available": False,
            "message": "Latest eval artifact could not be parsed.",
        }
