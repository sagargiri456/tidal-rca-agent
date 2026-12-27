# ADR-004: Programmatic Log Citation Verification

- **Status:** Accepted
- **Date:** 2026-12-27

## Context
LLMs frequently hallucinate line numbers or subtly paraphrase log excerpts, undermining operator trust during P1 outages and turning RCA reports into unverified summaries.

## Decision
Post-process every `RCAReport` deterministically via `verify_citations(citations, logs_dir)`:
1. Enforce strict path containment (`Path.resolve().is_relative_to(logs_root)`) to block `../` traversal.
2. Verify `1 <= line_number <= total_lines` against the actual file on disk.
3. Require normalized substring match (whitespace-collapsed, case-insensitive) on the **exact** cited line to set `verified=True`.
4. Neighboring `±1` line matches are rejected and logged as warnings (never silently accepted).
5. Unverified or fabricated citations are stripped and recorded in `guardrail_notes`.

## Consequences
- Every citation chip displayed in the Next.js UI opens the exact highlighted line in the slide-over log viewer.
- Citation faithfulness is measured objectively in CI (`evals/run_evals.py`) at $0 judge cost.

## Alternatives Rejected
- **LLM-as-a-judge citation checking:** Slower, non-deterministic, and still misses off-by-one line mismatches.
- **Trusting LLM line numbers directly:** Causes broken click-to-line links and silent hallucinations.
