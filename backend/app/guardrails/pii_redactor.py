"""Deterministic secret redaction + Presidio PII redaction with safe regex fallback."""

from __future__ import annotations

import logging
import re
import threading
from typing import Any

logger = logging.getLogger(__name__)

# Deterministic secret patterns run FIRST (always enabled)
_PEM_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
_URI_CREDS_RE = re.compile(
    r"((?:jdbc:)?[a-zA-Z][a-zA-Z0-9+.-]*://[^:\s/@]+:)([^@\s/]+)(@)"
)
_PASSWORD_KV_RE = re.compile(
    r"(\b(?:password|passwd|pwd)\s*=\s*)([^\s&;\"')]+)",
    re.IGNORECASE,
)
_BEARER_TOKEN_RE = re.compile(
    r"(\bBearer\s+)(?!\[REDACTED_SECRET\])([A-Za-z0-9._~+/=-]{8,})",
    re.IGNORECASE,
)
_AWS_KEY_RE = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_GENERIC_SECRET_KV_RE = re.compile(
    r"(\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret)\s*[:=]\s*[\"']?)(?!\[REDACTED_SECRET\])([^\s\"'&,;]{6,})([\"']?)",
    re.IGNORECASE,
)

# Regex fallback for PII when Presidio/spaCy model is unavailable
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b(?!000|666|9\d{2})\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
_CREDIT_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,16}\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)"
)

_PRESIDIO_ENTITIES = ["EMAIL_ADDRESS", "US_SSN", "PHONE_NUMBER", "CREDIT_CARD"]
_PRESIDIO_TAG_MAP = {
    "EMAIL_ADDRESS": "[REDACTED_EMAIL]",
    "US_SSN": "[REDACTED_SSN]",
    "PHONE_NUMBER": "[REDACTED_PHONE]",
    "CREDIT_CARD": "[REDACTED_CREDIT_CARD]",
}

_presidio_lock = threading.Lock()
_presidio_initialized = False
_analyzer: Any = None
_anonymizer: Any = None
_operator_config_cls: Any = None


def _get_presidio_engines() -> tuple[Any, Any, Any] | None:
    """Lazily initialize Presidio once; return None and warn if spaCy model is missing."""
    global _presidio_initialized, _analyzer, _anonymizer, _operator_config_cls
    if _presidio_initialized:
        if _analyzer is not None and _anonymizer is not None:
            return _analyzer, _anonymizer, _operator_config_cls
        return None

    with _presidio_lock:
        if _presidio_initialized:
            if _analyzer is not None and _anonymizer is not None:
                return _analyzer, _anonymizer, _operator_config_cls
            return None
        _presidio_initialized = True
        try:
            import os

            if os.getenv("PRESIDIO_ENABLED", "auto").strip().lower() in (
                "0",
                "false",
                "no",
                "off",
            ):
                logger.info("PRESIDIO_ENABLED=false; using deterministic secret/PII regexes.")
                return None

            import spacy

            # Never trigger a runtime ~382MB spaCy download (fails without pip & OOMs small containers).
            if not spacy.util.is_package("en_core_web_lg"):
                logger.warning(
                    "spaCy model 'en_core_web_lg' is not installed; falling back to deterministic PII regexes."
                )
                return None

            from presidio_analyzer import AnalyzerEngine
            from presidio_anonymizer import AnonymizerEngine
            from presidio_anonymizer.entities import OperatorConfig

            analyzer = AnalyzerEngine()
            # Probe analyzer once to confirm underlying NLP model works cleanly
            analyzer.analyze(text="probe", entities=["EMAIL_ADDRESS"], language="en")
            _analyzer = analyzer
            _anonymizer = AnonymizerEngine()
            _operator_config_cls = OperatorConfig
            return _analyzer, _anonymizer, _operator_config_cls
        except (Exception, SystemExit) as exc:
            logger.warning(
                "Presidio/spaCy unavailable (%s); falling back to deterministic PII regexes.",
                exc,
            )
            return None


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _redact_secrets_regex(text: str) -> tuple[str, int]:
    count = 0

    def _count_sub(pattern: re.Pattern[str], repl: Any, value: str) -> str:
        nonlocal count
        new_value, n = pattern.subn(repl, value)
        count += n
        return new_value

    text = _count_sub(_PEM_KEY_RE, "[REDACTED_SECRET]", text)
    text = _count_sub(_URI_CREDS_RE, r"\1[REDACTED_SECRET]\3", text)
    text = _count_sub(_PASSWORD_KV_RE, r"\1[REDACTED_SECRET]", text)
    text = _count_sub(_BEARER_TOKEN_RE, r"\1[REDACTED_SECRET]", text)
    text = _count_sub(_AWS_KEY_RE, "[REDACTED_SECRET]", text)
    text = _count_sub(_GENERIC_SECRET_KV_RE, r"\1[REDACTED_SECRET]\3", text)
    return text, count


def _redact_pii_regex(text: str) -> tuple[str, int]:
    count = 0

    text, n = _EMAIL_RE.subn("[REDACTED_EMAIL]", text)
    count += n

    text, n = _SSN_RE.subn("[REDACTED_SSN]", text)
    count += n

    def _cc_repl(match: re.Match[str]) -> str:
        nonlocal count
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if _luhn_valid(digits):
            count += 1
            return "[REDACTED_CREDIT_CARD]"
        return raw

    text = _CREDIT_CARD_RE.sub(_cc_repl, text)

    text, n = _PHONE_RE.subn("[REDACTED_PHONE]", text)
    count += n

    return text, count


def redact_secrets_and_pii(text: str) -> tuple[str, int]:
    """Redact secrets and PII while preserving timestamps, job IDs, exit codes, PIDs, and paths.

    Returns (redacted_text, redaction_count).
    """
    if not text:
        return text, 0

    redacted, total_count = _redact_secrets_regex(text)

    engines = _get_presidio_engines()
    if engines is not None:
        analyzer, anonymizer, operator_config_cls = engines
        try:
            results = analyzer.analyze(
                text=redacted,
                entities=_PRESIDIO_ENTITIES,
                language="en",
            )
            if results:
                operators = {
                    entity: operator_config_cls("replace", {"new_value": tag})
                    for entity, tag in _PRESIDIO_TAG_MAP.items()
                }
                anon_result = anonymizer.anonymize(
                    text=redacted,
                    analyzer_results=results,
                    operators=operators,
                )
                redacted = anon_result.text
                total_count += len(results)
        except Exception as exc:
            logger.warning(
                "Presidio redaction failed (%s); falling back to regex PII redaction.",
                exc,
            )

    # Always run deterministic regex PII pass as a backstop (catches items Presidio skips).
    redacted, pii_count = _redact_pii_regex(redacted)
    total_count += pii_count
    return redacted, total_count
