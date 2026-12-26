"""AST-based read-only SQL guardrail using sqlglot (PostgreSQL dialect)."""

from __future__ import annotations

import re

import sqlglot
from sqlglot import errors as sqlglot_errors
from sqlglot import exp


class SQLValidationError(ValueError):
    """Raised when a SQL query fails the read-only AST security policy."""

    def __init__(self, reason_code: str, message: str) -> None:
        self.reason_code = reason_code
        super().__init__(f"[{reason_code}] {message}")


_FORBIDDEN_NODE_NAMES: tuple[str, ...] = (
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Drop",
    "Alter",
    "Create",
    "Set",
    "Transaction",
    "Command",
    "TruncateTable",
    "Grant",
    "Revoke",
)

_FORBIDDEN_NODE_TYPES: tuple[type[exp.Expression], ...] = tuple(
    node_cls
    for name in _FORBIDDEN_NODE_NAMES
    if isinstance((node_cls := getattr(exp, name, None)), type)
    and issubclass(node_cls, exp.Expression)
)

_FORBIDDEN_FUNCTIONS: frozenset[str] = frozenset(
    {
        "pg_sleep",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "dblink",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "lo_import",
        "lo_export",
    }
)

_FORBIDDEN_SCHEMAS: frozenset[str] = frozenset(
    {
        "pg_catalog",
        "information_schema",
    }
)

_SINGLE_QUOTED_RE = re.compile(r"'(?:''|[^'])*'")
_COMMENT_MARKER_RE = re.compile(r"--|/\*|\*/")


def _strip_single_quoted_literals(sql: str) -> str:
    return _SINGLE_QUOTED_RE.sub("''", sql)


def _check_comments_raw(query: str) -> None:
    without_literals = _strip_single_quoted_literals(query)
    if _COMMENT_MARKER_RE.search(without_literals):
        raise SQLValidationError(
            "SQL_COMMENTS_FORBIDDEN",
            "SQL comments (-- or /* */) are not permitted.",
        )


def _extract_func_name(node: exp.Expression) -> str | None:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower() if node.name else None
    if isinstance(node, exp.Func):
        name = node.sql_name()
        return name.lower() if name else None
    return None


def validate_readonly_sql(query: str) -> str:
    """Validate that query is a single, comment-free, pure read-only Postgres SELECT/WITH/UNION.

    Returns normalized PostgreSQL SQL on success; raises SQLValidationError otherwise.
    """
    if not query or not query.strip():
        raise SQLValidationError("EMPTY_QUERY", "SQL query must not be empty.")

    raw = query.strip()
    _check_comments_raw(raw)

    try:
        parsed = sqlglot.parse(raw, read="postgres")
    except sqlglot_errors.ParseError as exc:
        raise SQLValidationError("PARSE_ERROR", f"Failed to parse SQL: {exc}") from exc
    except Exception as exc:  # fail closed on any unexpected parser error
        raise SQLValidationError("PARSE_ERROR", f"Unexpected SQL parse failure: {exc}") from exc

    if len(parsed) != 1 or parsed[0] is None:
        raise SQLValidationError(
            "MULTI_STATEMENT",
            f"Expected strictly 1 SQL statement, got {len(parsed)}.",
        )

    stmt = parsed[0]
    if not isinstance(stmt, (exp.Select, exp.Union)):
        raise SQLValidationError(
            "NON_SELECT_STATEMENT",
            f"Top-level statement must be SELECT or UNION (got {type(stmt).__name__}).",
        )

    for node in stmt.walk():
        if getattr(node, "comments", None):
            raise SQLValidationError(
                "SQL_COMMENTS_FORBIDDEN",
                "SQL comments are not permitted inside queries.",
            )

        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            raise SQLValidationError(
                "FORBIDDEN_AST_NODE",
                f"Forbidden SQL construct detected: {type(node).__name__}.",
            )

        func_name = _extract_func_name(node)
        if func_name and func_name in _FORBIDDEN_FUNCTIONS:
            raise SQLValidationError(
                "FORBIDDEN_FUNCTION",
                f"Forbidden PostgreSQL function detected: {func_name}.",
            )

        if isinstance(node, exp.Table):
            schema_name = (node.db or "").lower()
            catalog_name = (node.catalog or "").lower()
            if schema_name in _FORBIDDEN_SCHEMAS or catalog_name in _FORBIDDEN_SCHEMAS:
                raise SQLValidationError(
                    "FORBIDDEN_SCHEMA",
                    f"Access to system catalog '{schema_name or catalog_name}' is forbidden.",
                )

    return stmt.sql(dialect="postgres")
