"""LLM client helpers with structured output support."""

from __future__ import annotations

from typing import TypeVar

from pydantic import BaseModel

from app.config import get_settings
from app.logging_config import get_logger

logger = get_logger(__name__)
T = TypeVar("T", bound=BaseModel)


def llm_available() -> bool:
    return bool(get_settings().openai_api_key)


def structured_invoke(schema: type[T], system: str, user: str) -> T:
    """
    Invoke OpenAI with structured output into a Pydantic schema.
    Raises if no API key is configured.
    """
    settings = get_settings()
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is not configured")

    from langchain_openai import ChatOpenAI

    llm = ChatOpenAI(
        model=settings.openai_model,
        api_key=settings.openai_api_key,
        temperature=0.2,
    )
    structured = llm.with_structured_output(schema)
    result = structured.invoke(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
    )
    if isinstance(result, schema):
        return result
    return schema.model_validate(result)
