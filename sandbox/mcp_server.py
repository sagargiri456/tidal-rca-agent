"""Read-only FastMCP server exposing Tidal sandbox telemetry and log tools.

Connects EXCLUSIVELY through POSTGRES_RO_URL (tidal_agent_ro).
"""

from __future__ import annotations

import os
import re
from collections import deque
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv
from fastmcp import FastMCP
from psycopg.rows import dict_row

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
load_dotenv(PROJECT_ROOT / ".env")

DEFAULT_RO_URL = "postgresql://tidal_agent_ro:tidal_ro_pass@localhost:5432/tidal_sandbox"
MAX_TAIL_LINES = 300
MAX_SQL_ROWS = 100
MAX_DAG_DEPTH = 20

mcp = FastMCP("tidal-sandbox-ro")


def _get_ro_url() -> str:
    return os.getenv("POSTGRES_RO_URL", DEFAULT_RO_URL)


def _get_logs_dir() -> Path:
    raw = os.getenv("SANDBOX_LOGS_DIR", "./sandbox/sandbox_logs")
    logs_path = Path(raw)
    if not logs_path.is_absolute():
        logs_path = PROJECT_ROOT / logs_path
    return logs_path.resolve()


def _serialize(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: _serialize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_serialize(v) for v in value]
    return value


def _connect_ro() -> psycopg.Connection[dict[str, Any]]:
    return psycopg.connect(
        _get_ro_url(),
        row_factory=dict_row,
        autocommit=True,
    )


def _resolve_safe_log_path(log_path: str) -> Path:
    """Resolve log_path strictly inside SANDBOX_LOGS_DIR or raise ValueError."""
    if not log_path or "\x00" in log_path:
        raise ValueError("Invalid log_path.")

    logs_root = _get_logs_dir()
    candidate = Path(log_path)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (logs_root / candidate).resolve()

    if not resolved.is_relative_to(logs_root) or resolved == logs_root:
        raise ValueError(
            f"Access denied: log_path '{log_path}' resolves outside SANDBOX_LOGS_DIR."
        )
    return resolved


def _strip_leading_sql_comments(sql: str) -> str:
    """Remove leading whitespace and SQL comments for prefix validation."""
    s = sql.lstrip()
    while True:
        if s.startswith("--"):
            newline_idx = s.find("\n")
            s = "" if newline_idx == -1 else s[newline_idx + 1 :].lstrip()
        elif s.startswith("/*"):
            end_idx = s.find("*/")
            if end_idx == -1:
                raise ValueError("Unterminated block comment in SQL query.")
            s = s[end_idx + 2 :].lstrip()
        else:
            break
    return s


def _validate_readonly_sql(query: str) -> str:
    """Basic Phase 1 read-only SQL check (full sqlglot AST guard comes in Phase 2)."""
    if not query or not query.strip():
        raise ValueError("SQL query must not be empty.")

    cleaned = query.strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()

    if ";" in cleaned:
        raise ValueError("Multiple SQL statements are not permitted.")

    stripped = _strip_leading_sql_comments(cleaned)
    if not re.match(r"^(SELECT|WITH)\b", stripped, flags=re.IGNORECASE):
        raise ValueError("Only read-only SELECT or WITH queries are permitted.")

    return stripped


@mcp.tool
def get_job_run(run_id: str) -> dict[str, Any]:
    """Retrieve a Tidal job run record, its job definition metadata, and event alerts."""
    if not run_id or not run_id.strip():
        return {"found": False, "run_id": run_id, "error": "run_id must not be empty"}

    with _connect_ro() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    r.run_id,
                    r.job_id,
                    r.status,
                    r.exit_code,
                    r.start_time,
                    r.end_time,
                    r.duration_sec,
                    r.host_cpu_pct,
                    r.host_mem_pct,
                    r.log_path
                FROM job_runs r
                WHERE r.run_id = %s;
                """,
                (run_id,),
            )
            run_row = cur.fetchone()
            if not run_row:
                return {"found": False, "run_id": run_id}

            cur.execute(
                """
                SELECT
                    job_id,
                    job_name,
                    parent_group_id,
                    job_type,
                    command_or_script_path,
                    agent_host,
                    runtime_user,
                    expected_duration_sec,
                    sla_window_end,
                    owner_team
                FROM job_definitions
                WHERE job_id = %s;
                """,
                (run_row["job_id"],),
            )
            job_def = cur.fetchone()

            cur.execute(
                """
                SELECT
                    alert_id,
                    run_id,
                    trigger_type,
                    severity,
                    triggered_at,
                    alert_payload
                FROM event_alerts
                WHERE run_id = %s
                ORDER BY triggered_at ASC, alert_id ASC;
                """,
                (run_id,),
            )
            alerts = cur.fetchall()

    return _serialize(
        {
            "found": True,
            "run": run_row,
            "job_definition": job_def,
            "alerts": alerts,
        }
    )


@mcp.tool
def get_upstream_dag(job_id: str) -> dict[str, Any]:
    """Recursively traverse job_dependencies upstream and downstream with cycle protection.

    Returns upstream_edges, downstream_edges, and node metadata with each node's latest run.
    """
    if not job_id or not job_id.strip():
        return {"found": False, "root_job_id": job_id, "error": "job_id must not be empty"}

    upstream_edges: list[dict[str, Any]] = []
    downstream_edges: list[dict[str, Any]] = []
    discovered_jobs: set[str] = {job_id}
    seen_up_edges: set[tuple[Any, ...]] = set()
    seen_down_edges: set[tuple[Any, ...]] = set()

    with _connect_ro() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT job_id FROM job_definitions WHERE job_id = %s;",
                (job_id,),
            )
            if not cur.fetchone():
                return {"found": False, "root_job_id": job_id}

            # Traverse upstream (dependencies of current job)
            up_visited: set[str] = set()
            up_queue: deque[tuple[str, int]] = deque([(job_id, 0)])
            while up_queue:
                curr, depth = up_queue.popleft()
                if curr in up_visited or depth >= MAX_DAG_DEPTH:
                    continue
                up_visited.add(curr)

                cur.execute(
                    """
                    SELECT
                        dependency_id,
                        job_id,
                        depends_on_job_id,
                        required_status,
                        dependency_type,
                        file_path_pattern
                    FROM job_dependencies
                    WHERE job_id = %s
                    ORDER BY dependency_id ASC;
                    """,
                    (curr,),
                )
                for edge in cur.fetchall():
                    key = (
                        edge["dependency_id"],
                        edge["job_id"],
                        edge["depends_on_job_id"],
                    )
                    if key not in seen_up_edges:
                        seen_up_edges.add(key)
                        upstream_edges.append(edge)
                    parent = edge["depends_on_job_id"]
                    if parent:
                        discovered_jobs.add(parent)
                        if parent not in up_visited:
                            up_queue.append((parent, depth + 1))

            # Traverse downstream (jobs that depend on current job)
            down_visited: set[str] = set()
            down_queue: deque[tuple[str, int]] = deque([(job_id, 0)])
            while down_queue:
                curr, depth = down_queue.popleft()
                if curr in down_visited or depth >= MAX_DAG_DEPTH:
                    continue
                down_visited.add(curr)

                cur.execute(
                    """
                    SELECT
                        dependency_id,
                        job_id,
                        depends_on_job_id,
                        required_status,
                        dependency_type,
                        file_path_pattern
                    FROM job_dependencies
                    WHERE depends_on_job_id = %s
                    ORDER BY dependency_id ASC;
                    """,
                    (curr,),
                )
                for edge in cur.fetchall():
                    key = (
                        edge["dependency_id"],
                        edge["job_id"],
                        edge["depends_on_job_id"],
                    )
                    if key not in seen_down_edges:
                        seen_down_edges.add(key)
                        downstream_edges.append(edge)
                    child = edge["job_id"]
                    if child:
                        discovered_jobs.add(child)
                        if child not in down_visited:
                            down_queue.append((child, depth + 1))

            # Fetch definitions + latest run status for every discovered node
            nodes: dict[str, dict[str, Any]] = {}
            job_ids = sorted(discovered_jobs)
            cur.execute(
                """
                SELECT
                    j.job_id,
                    j.job_name,
                    j.parent_group_id,
                    j.job_type,
                    j.agent_host,
                    j.owner_team,
                    lr.run_id AS latest_run_id,
                    lr.status AS latest_status,
                    lr.exit_code AS latest_exit_code,
                    lr.start_time AS latest_start_time,
                    lr.end_time AS latest_end_time,
                    lr.duration_sec AS latest_duration_sec,
                    lr.log_path AS latest_log_path
                FROM job_definitions j
                LEFT JOIN LATERAL (
                    SELECT
                        r.run_id,
                        r.status,
                        r.exit_code,
                        r.start_time,
                        r.end_time,
                        r.duration_sec,
                        r.log_path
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
            for row in cur.fetchall():
                nodes[row["job_id"]] = {
                    "job_id": row["job_id"],
                    "job_name": row["job_name"],
                    "parent_group_id": row["parent_group_id"],
                    "job_type": row["job_type"],
                    "agent_host": row["agent_host"],
                    "owner_team": row["owner_team"],
                    "latest_run": (
                        {
                            "run_id": row["latest_run_id"],
                            "status": row["latest_status"],
                            "exit_code": row["latest_exit_code"],
                            "start_time": row["latest_start_time"],
                            "end_time": row["latest_end_time"],
                            "duration_sec": row["latest_duration_sec"],
                            "log_path": row["latest_log_path"],
                        }
                        if row["latest_run_id"]
                        else None
                    ),
                }

    return _serialize(
        {
            "found": True,
            "root_job_id": job_id,
            "nodes": nodes,
            "upstream_edges": upstream_edges,
            "downstream_edges": downstream_edges,
        }
    )


@mcp.tool
def read_job_log(log_path: str, tail_lines: int = 100) -> dict[str, Any]:
    """Read a job log safely from SANDBOX_LOGS_DIR with 1-based line numbers.

    Rejects path traversal outside SANDBOX_LOGS_DIR and caps tail_lines at 300.
    """
    resolved = _resolve_safe_log_path(log_path)
    if not resolved.exists() or not resolved.is_file():
        raise FileNotFoundError(f"Log file not found: {log_path}")

    capped_tail = min(max(1, int(tail_lines)), MAX_TAIL_LINES)
    all_lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    total_lines = len(all_lines)
    start_idx = max(0, total_lines - capped_tail)

    numbered = [
        {"line": idx + 1, "text": all_lines[idx]}
        for idx in range(start_idx, total_lines)
    ]

    return {
        "log_path": log_path,
        "total_lines": total_lines,
        "tail_lines_applied": capped_tail,
        "returned_lines": len(numbered),
        "lines": numbered,
    }


@mcp.tool
def run_readonly_sql(query: str) -> dict[str, Any]:
    """Execute a single read-only SELECT or WITH query using tidal_agent_ro (LIMIT 100)."""
    cleaned = _validate_readonly_sql(query)
    wrapped = f"SELECT * FROM (\n{cleaned}\n) AS _ro_subq LIMIT {MAX_SQL_ROWS + 1};"

    with _connect_ro() as conn:
        with conn.cursor() as cur:
            cur.execute(wrapped)
            fetched = cur.fetchmany(MAX_SQL_ROWS + 1)

    truncated = len(fetched) > MAX_SQL_ROWS
    rows = fetched[:MAX_SQL_ROWS]
    columns = list(rows[0].keys()) if rows else []

    return _serialize(
        {
            "columns": columns,
            "row_count": len(rows),
            "truncated": truncated,
            "max_rows": MAX_SQL_ROWS,
            "rows": rows,
        }
    )


@mcp.tool
def search_runbooks(error_signature: str) -> list[dict[str, Any]]:
    """Perform a case-insensitive ILIKE search across incident_runbooks."""
    if not error_signature or not error_signature.strip():
        return []

    pattern = f"%{error_signature.strip()}%"
    with _connect_ro() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    runbook_id,
                    job_id_pattern,
                    error_signature,
                    root_cause_summary,
                    remediation_steps,
                    last_verified_at
                FROM incident_runbooks
                WHERE error_signature ILIKE %s
                   OR root_cause_summary ILIKE %s
                   OR job_id_pattern ILIKE %s
                   OR remediation_steps ILIKE %s
                ORDER BY last_verified_at DESC, runbook_id ASC;
                """,
                (pattern, pattern, pattern, pattern),
            )
            rows = cur.fetchall()

    return _serialize(rows)


if __name__ == "__main__":
    transport = os.getenv("MCP_TRANSPORT", "stdio").strip().lower()
    if transport in ("http", "streamable_http", "streamable-http"):
        host = os.getenv("MCP_HOST", "127.0.0.1")
        port = int(os.getenv("MCP_PORT", "8000"))
        mcp.run(transport="streamable-http", host=host, port=port)
    else:
        mcp.run(transport="stdio")
