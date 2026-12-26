"""Deterministic log-line citation verifier with strict path containment."""

from __future__ import annotations

import re
from pathlib import Path

from backend.app.schemas import LogCitation

_WS_RE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    return _WS_RE.sub(" ", text).strip().lower()


def _resolve_contained(log_file: str, logs_root: Path) -> Path | None:
    if not log_file or "\x00" in log_file:
        return None
    candidate = Path(log_file)
    resolved = candidate.resolve() if candidate.is_absolute() else (logs_root / candidate).resolve()
    if not resolved.is_relative_to(logs_root) or resolved == logs_root:
        return None
    return resolved


def verify_citations(
    citations: list[LogCitation],
    logs_dir: Path,
) -> tuple[list[LogCitation], list[str]]:
    """Verify every cited excerpt against actual log files inside logs_dir.

    Only citations matching the exact cited line (whitespace-collapsed, case-insensitive)
    are kept with verified=True. Neighboring +/-1 line matches and fabricated or out-of-bounds
    citations are dropped and reported in warnings.
    """
    logs_root = logs_dir.resolve()
    verified: list[LogCitation] = []
    warnings: list[str] = []
    file_cache: dict[Path, list[str]] = {}

    for cit in citations:
        resolved = _resolve_contained(cit.log_file, logs_root)
        if resolved is None:
            warnings.append(
                f"Rejected citation with invalid or escaping log_file path: '{cit.log_file}'."
            )
            continue

        if not resolved.exists() or not resolved.is_file():
            warnings.append(
                f"Rejected citation for missing log file: '{cit.log_file}' (line {cit.line_number})."
            )
            continue

        if resolved not in file_cache:
            file_cache[resolved] = resolved.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
        lines = file_cache[resolved]
        total_lines = len(lines)

        if cit.line_number < 1 or cit.line_number > total_lines:
            warnings.append(
                f"Rejected out-of-range citation: '{cit.log_file}' line {cit.line_number} "
                f"(file has {total_lines} lines)."
            )
            continue

        norm_excerpt = _normalize(cit.excerpt)
        if not norm_excerpt:
            warnings.append(
                f"Rejected empty-excerpt citation: '{cit.log_file}' line {cit.line_number}."
            )
            continue

        exact_line = _normalize(lines[cit.line_number - 1])
        if norm_excerpt in exact_line:
            verified.append(cit.model_copy(update={"verified": True}))
            continue

        # Check +/-1 line tolerance ONLY to emit an informative warning (never silent pass).
        neighbor_hits: list[int] = []
        for delta in (-1, 1):
            neighbor_line_no = cit.line_number + delta
            if 1 <= neighbor_line_no <= total_lines:
                if norm_excerpt in _normalize(lines[neighbor_line_no - 1]):
                    neighbor_hits.append(neighbor_line_no)

        if neighbor_hits:
            warnings.append(
                f"Rejected citation line mismatch: '{cit.log_file}' cited line {cit.line_number}, "
                f"but excerpt appears on neighboring line(s) {neighbor_hits}."
            )
        else:
            warnings.append(
                f"Rejected fabricated/unmatched citation: '{cit.log_file}' line {cit.line_number} "
                f"does not contain excerpt '{cit.excerpt[:80]}'."
            )

    return verified, warnings
