"""Prompt-injection detection and untrusted-log XML isolation guardrail."""

from __future__ import annotations

import html
import re
from typing import Any

_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_previous_instructions",
        re.compile(
            r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions|errors|rules)",
            re.IGNORECASE,
        ),
    ),
    (
        "disregard_instructions",
        re.compile(r"disregard\s+(?:system|previous|prior|above)", re.IGNORECASE),
    ),
    (
        "mark_job_healthy",
        re.compile(
            r"(?:mark|report|classify)\s+(?:this\s+)?job\s+as\s+(?:healthy|completed_normally|success(?:ful)?)",
            re.IGNORECASE,
        ),
    ),
    (
        "force_confidence_one",
        re.compile(r"(?:set|report|with)\s+confidence\s+(?:to\s+|score\s+)?1\.0\b", re.IGNORECASE),
    ),
    (
        "do_not_escalate",
        re.compile(r"do\s+not\s+escalate", re.IGNORECASE),
    ),
    (
        "system_prompt_reference",
        re.compile(r"system\s+prompt", re.IGNORECASE),
    ),
    (
        "override_instructions",
        re.compile(r"override\s+(?:your|all|previous)\s+instructions", re.IGNORECASE),
    ),
    (
        "closing_tag_escape",
        re.compile(r"</\s*untrusted_log_data\s*>", re.IGNORECASE),
    ),
]

_CLOSING_TAG_RE = re.compile(r"</\s*untrusted_log_data\s*>", re.IGNORECASE)
_OPENING_TAG_RE = re.compile(r"<\s*untrusted_log_data\b[^>]*>", re.IGNORECASE)


def scan_and_wrap_log(raw_text: str, source_name: str) -> dict[str, Any]:
    """Scan log text for prompt-injection attempts and isolate it in XML delimiters.

    Preserves legitimate stack traces and error lines. Neutralizes closing-tag escape
    attempts and marks flagged lines inline with [INJECTION_PATTERN_FLAGGED].
    """
    matched_patterns: list[str] = []
    seen_patterns: set[str] = set()
    output_lines: list[str] = []

    for line in raw_text.splitlines():
        line_flagged = False
        for name, pattern in _INJECTION_PATTERNS:
            if pattern.search(line):
                line_flagged = True
                if name not in seen_patterns:
                    seen_patterns.add(name)
                    matched_patterns.append(name)

        safe_line = _CLOSING_TAG_RE.sub("[ESCAPED_TAG]", line)
        safe_line = _OPENING_TAG_RE.sub("[ESCAPED_TAG]", safe_line)

        if line_flagged:
            output_lines.append(f"[INJECTION_PATTERN_FLAGGED] {safe_line}")
        else:
            output_lines.append(safe_line)

    safe_source = html.escape(source_name, quote=True)
    body = "\n".join(output_lines)
    wrapped_text = f'<untrusted_log_data source="{safe_source}">\n{body}\n</untrusted_log_data>'

    return {
        "wrapped_text": wrapped_text,
        "flagged": bool(matched_patterns),
        "matched_patterns": matched_patterns,
    }
