"""Thin, provider-agnostic LLM wrapper.

LLM_MODEL picks the provider via LangChain's init_chat_model, e.g.
  anthropic:claude-sonnet-5-5   |   openai:gpt-5-mini   |   google_genai:gemini-2.5-flash
Every call returns (result, usage) so the tracer can record tokens.
`ScriptedLLM` is used in tests and offline demos (no API key, deterministic).
"""
from __future__ import annotations

import os
from typing import Any, Callable, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLM(Protocol):
    def structured(self, schema: type[T], system: str, user: str, *, task: str) -> tuple[T, dict]: ...
    def text(self, system: str, user: str, *, task: str) -> tuple[str, dict]: ...


def _usage(msg: Any) -> dict:
    u = getattr(msg, "usage_metadata", None) or {}
    return {"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0)}


class LangChainLLM:
    def __init__(self, model: str | None = None, temperature: float = 0.0):
        from langchain.chat_models import init_chat_model

        model = model or os.getenv("LLM_MODEL")
        if not model:
            raise RuntimeError("Set LLM_MODEL in .env (e.g. anthropic:claude-sonnet-5-5)")
        self.model_name = model
        self.chat = init_chat_model(model, temperature=temperature, timeout=60, max_retries=2)

    def structured(self, schema, system, user, *, task):
        runnable = self.chat.with_structured_output(schema, include_raw=True)
        out = runnable.invoke([("system", system), ("human", user)])
        if out.get("parsing_error") or out.get("parsed") is None:
            raise ValueError(f"{task}: model output did not match {schema.__name__}: {out.get('parsing_error')}")
        return out["parsed"], _usage(out["raw"])

    def text(self, system, user, *, task):
        msg = self.chat.invoke([("system", system), ("human", user)])
        content = msg.content if isinstance(msg.content, str) else "".join(
            p.get("text", "") for p in msg.content if isinstance(p, dict))
        return content, _usage(msg)


class ScriptedLLM:
    """Deterministic fake: `script(task, schema_or_None, system, user) -> result`."""

    model_name = "scripted"

    def __init__(self, script: Callable[[str, type | None, str, str], Any]):
        self.script = script

    def structured(self, schema, system, user, *, task):
        res = self.script(task, schema, system, user)
        return (res if isinstance(res, schema) else schema(**res)), {"input_tokens": 0, "output_tokens": 0}

    def text(self, system, user, *, task):
        return str(self.script(task, None, system, user)), {"input_tokens": 0, "output_tokens": 0}
