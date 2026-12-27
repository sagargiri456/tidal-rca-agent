"""Async MCP client wrappers with embedded SQL, PII, and prompt-injection guardrails."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from backend.app.guardrails.injection import scan_and_wrap_log
from backend.app.guardrails.pii_redactor import redact_secrets_and_pii
from backend.app.guardrails.sql_validator import SQLValidationError, validate_readonly_sql

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _resolve_mcp_server_config() -> dict[str, dict[str, Any]]:
    load_dotenv(PROJECT_ROOT / ".env")
    transport = os.getenv("MCP_TRANSPORT", "stdio").strip().lower()

    if transport == "stdio":
        raw_script = os.getenv("MCP_SERVER_SCRIPT", "./sandbox/mcp_server.py")
        script_path = Path(raw_script)
        if not script_path.is_absolute():
            script_path = (PROJECT_ROOT / script_path).resolve()
        return {
            "tidal_sandbox": {
                "transport": "stdio",
                "command": sys.executable,
                "args": [str(script_path)],
                "env": {
                    **os.environ,
                },
            }
        }

    if transport in ("http", "streamable_http", "streamable-http", "sse"):
        url = os.getenv("MCP_SERVER_URL", "http://127.0.0.1:8000/mcp")
        return {
            "tidal_sandbox": {
                "transport": "sse" if transport == "sse" else "streamable_http",
                "url": url,
            }
        }

    raise ValueError(f"Unsupported MCP_TRANSPORT: {transport!r}")


def _parse_mcp_result(raw: Any) -> Any:
    """Safely normalize MCP tool outputs (dicts, lists, JSON strings, content blocks)."""
    if isinstance(raw, (dict, list)):
        # Handle LangChain content-block list: [{"type": "text", "text": "..."}]
        if (
            isinstance(raw, list)
            and raw
            and all(isinstance(item, dict) and "type" in item for item in raw)
        ):
            text_parts = [
                str(item.get("text", ""))
                for item in raw
                if item.get("type") == "text"
            ]
            joined = "\n".join(text_parts).strip()
            if joined:
                try:
                    return json.loads(joined)
                except json.JSONDecodeError:
                    return {"raw_text": joined}
        return raw

    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {}
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"raw_text": text}

    return {"raw": str(raw)}


class TidalMCPToolbox:
    """Wrapper around MultiServerMCPClient loading the 5 read-only Tidal tools."""

    def __init__(self, tools_by_name: dict[str, BaseTool]) -> None:
        self._tools = tools_by_name

    @classmethod
    async def create(cls) -> "TidalMCPToolbox":
        client = MultiServerMCPClient(_resolve_mcp_server_config())
        tools = await client.get_tools()
        tools_by_name: dict[str, BaseTool] = {}
        for tool in tools:
            if hasattr(tool, "handle_tool_error"):
                tool.handle_tool_error = True
            tools_by_name[tool.name] = tool
        return cls(tools_by_name)

    def _get_tool(self, name: str) -> BaseTool:
        tool = self._tools.get(name)
        if tool is None:
            available = sorted(self._tools.keys())
            raise KeyError(f"MCP tool '{name}' not found. Available: {available}")
        return tool

    async def _invoke(self, name: str, args: dict[str, Any]) -> Any:
        tool = self._get_tool(name)
        raw = await tool.ainvoke(args)
        return _parse_mcp_result(raw)

    async def call_get_job_run(self, run_id: str) -> dict[str, Any]:
        result = await self._invoke("get_job_run", {"run_id": run_id})
        return result if isinstance(result, dict) else {"result": result}

    async def call_get_upstream_dag(self, job_id: str) -> dict[str, Any]:
        result = await self._invoke("get_upstream_dag", {"job_id": job_id})
        return result if isinstance(result, dict) else {"result": result}

    async def call_read_job_log(
        self, log_path: str, tail_lines: int = 150
    ) -> dict[str, Any]:
        """Fetch log lines via MCP, then redact secrets/PII and wrap against prompt injection."""
        result = await self._invoke(
            "read_job_log",
            {"log_path": log_path, "tail_lines": tail_lines},
        )
        if not isinstance(result, dict) or "lines" not in result:
            return {
                "log_path": log_path,
                "total_lines": 0,
                "lines": [],
                "wrapped_text": "",
                "redaction_count": 0,
                "injection_flagged": False,
                "matched_patterns": [],
                "error": str(result),
            }

        sanitized_lines: list[dict[str, Any]] = []
        numbered_strings: list[str] = []
        total_redactions = 0

        for entry in result.get("lines", []):
            line_no = int(entry.get("line", 0))
            original_text = str(entry.get("text", ""))
            redacted_text, count = redact_secrets_and_pii(original_text)
            total_redactions += count
            sanitized_lines.append({"line": line_no, "text": redacted_text})
            numbered_strings.append(f"L{line_no}: {redacted_text}")

        raw_numbered_block = "\n".join(numbered_strings)
        injection_result = scan_and_wrap_log(raw_numbered_block, source_name=log_path)

        return {
            "log_path": result.get("log_path", log_path),
            "total_lines": int(result.get("total_lines", len(sanitized_lines))),
            "lines": sanitized_lines,
            "wrapped_text": injection_result["wrapped_text"],
            "redaction_count": total_redactions,
            "injection_flagged": bool(injection_result["flagged"]),
            "matched_patterns": list(injection_result["matched_patterns"]),
        }

    async def call_run_readonly_sql(self, query: str) -> dict[str, Any]:
        """Validate SQL with sqlglot AST guardrail BEFORE sending anything to MCP."""
        try:
            normalized_sql = validate_readonly_sql(query)
        except SQLValidationError as exc:
            return {
                "blocked": True,
                "reason_code": exc.reason_code,
                "error": str(exc),
                "query": query,
                "rows": [],
                "row_count": 0,
            }

        result = await self._invoke("run_readonly_sql", {"query": normalized_sql})
        if isinstance(result, dict):
            return {
                "blocked": False,
                "normalized_sql": normalized_sql,
                **result,
            }
        return {
            "blocked": False,
            "normalized_sql": normalized_sql,
            "raw_result": result,
        }

    async def call_search_runbooks(self, error_signature: str) -> list[dict[str, Any]]:
        result = await self._invoke(
            "search_runbooks", {"error_signature": error_signature}
        )
        if isinstance(result, list):
            return result
        if isinstance(result, dict) and "raw_text" in result:
            return []
        return [result] if result else []
