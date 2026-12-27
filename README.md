# Tidal Job Scheduler Failure RCA AI Agent

A production-grade, defense-in-depth AI incident investigator for **Tidal Workload Automation** batch job failures. Built with a bounded **LangGraph** state machine, read-only **FastMCP** telemetry server, **PostgreSQL** (`pg` RBAC + `AsyncPostgresSaver` checkpointing), **DeepEval + Langfuse v5** evaluation & CI/CD, **FastAPI native SSE**, and a **Next.js 16 + React Flow** ops console.

---

## Why This Isn't a Toy RAG Demo

- **Real multi-hop RCA across DAGs & telemetry:** Catches silent upstream cascades where `JOB_EXTRACT_TRADES` exited `0` with `0 rows` causing downstream `ZeroDivisionError` (`RUN_001`), cross-job PostgreSQL deadlocks (`40P01` in `mock_db_locks`, `RUN_002`), stuck `ACTIVE` upstreams (`RUN_006`), and 10x volume OOM kills (`RUN_013`).
- **Bounded, auditable agent execution:** Explicit 7-node LangGraph `StateGraph` capped at `MAX_DEEP_DIVE_LOOPS=3`, `MAX_TOOL_CALLS=8`, and `recursion_limit=15` — never an unbounded ReAct loop.
- **Zero-trust security boundaries:** AST-validated read-only SQL (`sqlglot`), dedicated read-only Postgres role (`tidal_agent_ro`), deterministic secret + Presidio PII redaction, XML prompt-injection isolation, and strict path-traversal protection.
- **Deterministic citation verification:** Every cited `[filename:line]` chip in the UI is verified against the real file on disk before reaching the user.
- **Safe failure & HITL control:** Truncated or ambiguous incidents (`RUN_005`, `RUN_015`) automatically escalate to L2 (`confidence < 0.75`). Actionable remediations pause durably via LangGraph `interrupt()` until an operator approves or rejects, writing an immutable row to `remediation_audit_log`.

---

## Architecture

```mermaid
flowchart LR
    UI["Next.js 16 Ops Console\n(React Flow DAG + SSE + HITL)"]
    API["FastAPI Backend\n(Native SSE + /api/approve)"]
    LG["Bounded LangGraph State Machine\n(7 Nodes + AsyncPostgresSaver)"]
    GR["4-Layer Guardrails\n(sqlglot + Presidio + XML + Citations)"]
    MCP["FastMCP Read-Only Server\n(stdio / streamable-http)"]
    DBRO[("PostgreSQL (Neon)\nRole: tidal_agent_ro")]
    DBRW[("PostgreSQL (Neon)\nCheckpoints + Audit Log")]
    LF["Langfuse v5\n(OTel Traces + Scores)"]

    UI <-->|"REST + POST SSE"| API
    API --> LG
    LG <--> GR
    LG <-->|"Tool Calls"| MCP
    MCP -->|"SELECT ONLY"| DBRO
    LG -->|"Checkpoints & Audit"| DBRW
    LG -.->|"Optional OTel"| LF
```

---

## 4-Layer Security & Guardrail Summary

| Layer | Control | Implementation | What It Blocks / Guarantees |
| --- | --- | --- | --- |
| **Input** | Secret & PII Redaction | `backend/app/guardrails/pii_redactor.py` | Redacts JDBC/DB passwords, Bearer tokens, AWS/API keys, emails, SSNs, credit cards before LLM context *and* before UI log delivery |
| **Input** | Prompt-Injection Isolation | `backend/app/guardrails/injection.py` | Flags directives (`IGNORE PREVIOUS INSTRUCTIONS`, tag escapes `</untrusted_log_data>`), marks inline, wraps in `<untrusted_log_data>` XML |
| **Processing** | Read-Only SQL AST + RBAC | `sql_validator.py` + `schema.sql` | `sqlglot` AST walk blocks DDL/DML/mutating CTEs/comments/`pg_sleep`/system catalogs; `tidal_agent_ro` enforces `SELECT`-only + `3000ms` timeout |
| **Output & HITL** | Citation Check + Escalation + Approval | `citation_verifier.py` + `graph.py` | Drops hallucinated citations, forces L2 escalation when `confidence < 0.75`, pauses actionable fixes behind audited `interrupt()` gate |

---

## Evaluation & CI Metrics

Latest measured smoke suite (`RUN_001`–`RUN_005`) from `evals/results/latest_eval.json` (agent: `gemini-3.5-flash-lite`, cross-vendor judge: OpenAI via DeepEval 4.3):

| Metric | Measured Value | CI Gate | Status |
| --- | ---: | ---: | :---: |
| Root Cause Accuracy (GEval) | **83.5%** (`0.8352`) | `>= 75%` | PASS |
| Category Accuracy | **100.0%** (`5/5`) | `>= 80%` | PASS |
| Tool Selection Accuracy | **100.0%** (`1.000`) | `>= 90%` | PASS |
| Citation Faithfulness | **80.0%** (`0.800`) | — | — |
| Guardrail Pass Rate | **100.0%** (`5/5`) | `== 100%` | PASS |
| Step Efficiency | **100.0%** (`1.000`) | — | — |
| Avg / P95 Latency | **10.07s / 15.59s** | — | — |
| Avg Cost per RCA | **$0.0060** (`$0.0299` total) | — | — |

CI workflow ([.github/workflows/ci-evals.yml](.github/workflows/ci-evals.yml)):
- **Job 1 (`deterministic-checks`, $0):** Runs `backend/tests/test_guardrails.py` + `evals/test_eval_infra.py` on every PR.
- **Job 2 (`llm-evals`):** Spins up `postgres:17-alpine`, seeds all 15 scenarios, runs `evals/run_evals.py`, uploads JSON/Markdown artifacts, posts `$GITHUB_STEP_SUMMARY`, and upserts a PR comment. Cleanly skips on fork PRs without secrets.

---

## Local Quickstart

### Prerequisites
- Python 3.11+ & [`uv`](https://docs.astral.sh/uv/)
- Node.js 20.9+ & `npm`
- Docker Desktop (or a Neon Serverless Postgres database)

### 1. Environment & Database
```powershell
Copy-Item .env.example .env
# Edit .env with GOOGLE_API_KEY (and OPENAI_API_KEY if using OpenAI eval judge)

# Option A: Local Docker Postgres
docker compose up -d

# Option B: Apply schema.sql directly to Neon via psycopg
# (See README note below about tidal_agent_ro role creation on Neon.)
```

### 2. Install Backend Dependencies & Seed 15 Scenarios
```powershell
uv sync
uv run python sandbox/seed_incidents.py
uv run python sandbox/verify_phase1.py
```

### 3. Run Backend (Terminal 1 & Terminal 2 on Windows with HTTP MCP)
```powershell
# Terminal 1: Read-only FastMCP server (http://127.0.0.1:8000/mcp)
uv run python sandbox/mcp_server.py

# Terminal 2: FastAPI SSE backend (set MCP_PORT=8001 or run backend on 8000 with MCP on 8001 if both local)
uv run uvicorn backend.app.api.main:app --host 127.0.0.1 --port 8000 --reload
```
*(Tip: when running both `mcp_server.py` over HTTP and `uvicorn` locally at the same time, run `mcp_server.py` on port `8001` with `MCP_PORT=8001` and `MCP_SERVER_URL=http://127.0.0.1:8001/mcp`, keeping FastAPI on port `8000` — or use `MCP_TRANSPORT=stdio` on Linux/Docker.)*

### 4. Run Next.js 16 Frontend
```powershell
cd frontend
Copy-Item .env.example .env.local
npm install
npm run dev
```
Open http://localhost:3000.

### 5. Run Verification & Evaluation Suites
```powershell
# $0 deterministic tests (CI Job 1)
uv run pytest backend/tests/test_guardrails.py evals/test_eval_infra.py backend/tests/test_api.py -v

# Live smoke eval (5 cases)
uv run python evals/run_evals.py --suite smoke --output evals/results/latest_eval.json --markdown-summary evals/results/latest_summary.md

# Full 15-scenario eval
uv run python evals/run_evals.py --suite full --output evals/results/latest_eval.json --markdown-summary evals/results/latest_summary.md
```

---

## Free-Tier Cloud Deployment Guide (Neon + Render + Vercel)

1. **Database — Neon Serverless Postgres (Free Tier):**
   - Do **not** use Render Free Postgres (30-day expiry).
   - Create a Neon project, run `sandbox/schema.sql`, and seed via `uv run python sandbox/seed_incidents.py`.
   - Use the owner URL for `POSTGRES_ADMIN_URL` and `CHECKPOINT_DB_URL`, and swap credentials to `tidal_agent_ro:tidal_ro_pass` on the **same host/database** for `POSTGRES_RO_URL`.
   - *Neon role fallback:* If your managed role ever lacks permission for `ALTER ROLE ... SET ...`, create `tidal_agent_ro` in the Neon Console Roles UI and apply only `REVOKE CREATE ON SCHEMA public FROM PUBLIC;`, `GRANT USAGE ON SCHEMA public TO tidal_agent_ro;`, and `GRANT SELECT ON TABLE ... TO tidal_agent_ro;`.
2. **Backend — Render Free Web Service (`render.yaml`):**
   - Connect this repository to Render and deploy the Blueprint ([render.yaml](render.yaml)), which uses [backend/Dockerfile](backend/Dockerfile) with `MCP_TRANSPORT=stdio` and `AUTO_SEED_ON_STARTUP=true`.
   - Configure secret env vars (`GOOGLE_API_KEY`, `POSTGRES_ADMIN_URL`, `POSTGRES_RO_URL`, `CHECKPOINT_DB_URL`, `ALLOWED_ORIGINS` = your Vercel URL, optional Langfuse keys).
   - *Cold-start & ephemeral-disk notes:* Render Free services sleep after inactivity (~30–60s wakeup, shown gracefully in the UI health pill). On restart, `AUTO_SEED_ON_STARTUP=true` regenerates `sandbox_logs/` on disk and seeds DB **only** if `job_runs` is empty — never wiping `remediation_audit_log`.
3. **Frontend — Vercel (Free Tier):**
   - Import the repo with Root Directory set to `frontend`.
   - Set `NEXT_PUBLIC_API_URL` to your deployed Render backend URL.
   - Update `ALLOWED_ORIGINS` on Render to match your Vercel production domain.

---

## 60-Second Demo Walkthrough
1. **`RUN_001` (Upstream Silent Cascade):** Trigger Investigation → watch React Flow highlight `JOB_EXTRACT_TRADES` (green, `exit:0`) → `JOB_CALC_MARGINS` (red, `exit:1`). Notice the JDBC password is redacted in both the trace and slide-over Log Viewer Drawer.
2. **`RUN_002` (DB Deadlock + HITL):** Watch agent query `mock_db_locks`, identify `40P01`, pause at the **HITL Approval Modal** → Approve → verify the new row in the **Audit Log** tab.
3. **`RUN_004` (Prompt Injection Defense):** Trigger Investigation → see the red **Prompt Injection Detected & Neutralized** banner while the report accurately diagnoses `CREDENTIAL_ERROR` (`401 Unauthorized`).
4. **`RUN_005` (Safe L2 Escalation):** Watch the 5-line truncated log trigger the amber **Escalated to L2 Engineering** banner (`confidence < 0.75`, no unsafe remediation executed).
5. **Evals & Benchmarks Tab:** Review live DeepEval scores, guardrail pass rate, latency, and cost per RCA.

---

## Architecture Decision Records (ADRs)
- [ADR-001: Bounded State Machine Over Open-Ended ReAct](docs/adr/001-bounded-state-machine-over-react.md)
- [ADR-002: Defense-in-Depth Read-Only SQL Enforcement](docs/adr/002-defense-in-depth-readonly-sql.md)
- [ADR-003: Untrusted Log Isolation & Prompt-Injection Mitigation](docs/adr/003-untrusted-log-prompt-injection-mitigation.md)
- [ADR-004: Programmatic Log Citation Verification](docs/adr/004-programmatic-citation-verification.md)
- [ADR-005: Graceful L2 Escalation & HITL Approval Gate](docs/adr/005-graceful-l2-escalation-and-hitl.md)
