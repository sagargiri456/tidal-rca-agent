"""Chat model factory for the Tidal RCA agent."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.language_models.chat_models import BaseChatModel

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def get_llm() -> BaseChatModel:
    """Instantiate the configured chat model with deterministic temperature=0."""
    load_dotenv(PROJECT_ROOT / ".env")
    model_name = os.getenv("LLM_MODEL", "google_genai:gemini-3.5-flash-lite")
    return init_chat_model(
        model_name,
        temperature=0,
        timeout=60,
        max_retries=3,
    )
