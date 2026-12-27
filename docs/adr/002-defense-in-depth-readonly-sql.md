# ADR-002: Defense-in-Depth Read-Only SQL Enforcement

- **Status:** Accepted
- **Date:** 2026-12-27

## Context
Allowing an LLM to generate arbitrary PostgreSQL queries for incident diagnostics creates severe risk of accidental or prompt-injected data mutation, DoS (`pg_sleep`), catalog reconnaissance, or stacked-query injection (`; DROP TABLE ...`).

## Decision
Enforce **four independent layers** of read-only protection:
1. **Application AST Guardrail (`sqlglot`):** `validate_readonly_sql()` parses in PostgreSQL dialect, fails closed on parse errors, enforces exactly 1 `Select`/`Union` statement, rejects comments (AST + regex backstop), walks the entire AST to block mutating/admin nodes (catching mutating CTEs like `WITH d AS (DELETE ...)`), blocks dangerous functions (`pg_sleep`, `pg_read_file`, `dblink`, etc.), and blocks `pg_catalog`/`information_schema`.
2. **MCP Server Check:** `sandbox/mcp_server.py` enforces single-statement `SELECT`/`WITH` and wraps queries in `LIMIT 100`.
3. **Database RBAC:** Dedicated role `tidal_agent_ro` has `SELECT`-only grants, `default_transaction_read_only = on`, `statement_timeout = '3000ms'`, and no `CREATE` privilege on `public`.
4. **Credential Separation:** Checkpointer/audit writes use `CHECKPOINT_DB_URL` (admin/owner role); the MCP tool server never receives admin credentials.

## Consequences
- Even if a prompt injection bypasses the LLM prompt and a regex check, Postgres RBAC and `sqlglot` AST walking independently block mutations.
- Valid analytical CTEs and `UNION` queries continue to work cleanly.

## Alternatives Rejected
- **Regex-only SQL filtering:** Easily bypassed via comments, encoding, or mutating CTEs.
- **Database owner credentials with prompt warnings:** Zero hard security boundary.
