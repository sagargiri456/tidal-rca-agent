"""Langfuse v5 (OpenTelemetry) observability helpers with safe graceful no-op."""

from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


def is_langfuse_configured() -> bool:
    """Return True only when LANGFUSE_ENABLED=true and both API keys are non-empty."""
    enabled = os.getenv("LANGFUSE_ENABLED", "false").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "").strip()
    secret_key = os.getenv("LANGFUSE_SECRET_KEY", "").strip()
    return enabled and bool(public_key) and bool(secret_key)


def _normalize_base_url() -> None:
    """Ensure LANGFUSE_BASE_URL is set without using deprecated LANGFUSE_HOST."""
    if not os.getenv("LANGFUSE_BASE_URL", "").strip():
        os.environ["LANGFUSE_BASE_URL"] = "https://us.cloud.langfuse.com"


def get_langfuse_callback(
    trace_name: str = "tidal-rca-investigation",
    session_id: str | None = None,
    tags: list[str] | None = None,
) -> tuple[list[Any], dict[str, Any]]:
    """Return (callbacks, metadata) for LangChain/LangGraph invocations.

    Returns ([], {}) when Langfuse is disabled or missing credentials.
    Uses Langfuse v5 API (get_client + langfuse.langchain.CallbackHandler) and
    attaches langfuse_session_id / langfuse_tags inside metadata.
    """
    if not is_langfuse_configured():
        return [], {}

    try:
        from langfuse import get_client
        from langfuse.langchain import CallbackHandler

        _normalize_base_url()
        # Initialize singleton client using LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL
        get_client()
        handler = CallbackHandler()

        metadata: dict[str, Any] = {"langfuse_trace_name": trace_name}
        if session_id:
            metadata["langfuse_session_id"] = session_id
        if tags:
            metadata["langfuse_tags"] = list(tags)

        return [handler], metadata
    except Exception as exc:
        logger.warning("Langfuse callback initialization failed; continuing without tracing: %s", exc)
        return [], {}


def record_eval_scores(
    trace_id: str | None,
    scores: dict[str, float],
    comment: str = "",
) -> None:
    """Record numeric evaluation scores against a Langfuse v5 trace ID."""
    if not is_langfuse_configured() or not trace_id or not scores:
        return

    try:
        from langfuse import get_client

        client = get_client()
        for name, value in scores.items():
            client.create_score(
                trace_id=trace_id,
                name=name,
                value=float(value),
                comment=comment or None,
            )
    except Exception as exc:
        logger.warning("Failed to record Langfuse eval scores for trace %s: %s", trace_id, exc)


def flush_observability() -> None:
    """Flush queued Langfuse v5 OTel spans/scores before short-lived CLI/CI exit."""
    if not is_langfuse_configured():
        return

    try:
        from langfuse import get_client

        get_client().flush()
    except Exception as exc:
        logger.warning("Langfuse flush failed: %s", exc)
