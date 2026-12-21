"""Thin, provider-agnostic LLM wrapper with a free-tier fallback chain.

LLM_MODELS = comma-separated "provider:model" list, tried in order; when one fails
(rate limit, quota, outage, bad output) the next one answers. LLM_MODEL (single) still works.
  google_genai:<model> → GOOGLE_API_KEY | groq:<model> → GROQ_API_KEY | cerebras:<model> → CEREBRAS_API_KEY
  mistral:<model> → MISTRAL_API_KEY | openrouter:<model> → OPENROUTER_API_KEY | requesty:<model> → REQUESTY_API_KEY | anthropic:/openai: as before
A provider whose key is missing is skipped.


LLM_MODEL picks the provider via LangChain's init_chat_model, e.g.
  anthropic:claude-sonnet-5-5   |   openai:gpt-5-mini   |   google_genai:gemini-3.5-flash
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


# OpenAI-compatible free tiers: prefix -> (base_url, key env var)
OPENAI_COMPAT = {
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "cerebras": ("https://api.cerebras.ai/v1", "CEREBRAS_API_KEY"),
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "requesty": ("https://router.requesty.ai/v1", "REQUESTY_API_KEY"),
}
KEY_ENV = {"google_genai": "GOOGLE_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY",
           **{k: v[1] for k, v in OPENAI_COMPAT.items()}}


def has_key(spec: str) -> bool:
    env = KEY_ENV.get(spec.split(":", 1)[0])
    val = os.getenv(env, "").strip() if env else "x"
    return bool(val) and not val.startswith("PASTE_")


class LangChainLLM:
    def __init__(self, model: str | None = None, temperature: float = 0.0):
        model = model or os.getenv("LLM_MODEL")
        if not model:
            raise RuntimeError("Set LLM_MODELS (or LLM_MODEL) in .env, e.g. google_genai:gemini-3.5-flash")
        self.model_name = model
        prefix, _, name = model.partition(":")
        self._method = None
        if prefix in OPENAI_COMPAT:
            from langchain_openai import ChatOpenAI

            base_url, env = OPENAI_COMPAT[prefix]
            self.chat = ChatOpenAI(model=name, base_url=base_url, api_key=os.getenv(env), temperature=temperature,
                                   timeout=60, max_retries=0)
            self._method = "function_calling"      # widest support across compatible endpoints
        else:
            from langchain.chat_models import init_chat_model

            self.chat = init_chat_model(model, temperature=temperature, timeout=60, max_retries=0)

    def structured(self, schema, system, user, *, task):
        kw = {"method": self._method} if self._method else {}
        runnable = self.chat.with_structured_output(schema, include_raw=True, **kw)
        out = runnable.invoke([("system", system), ("human", user)])
        if out.get("parsing_error") or out.get("parsed") is None:
            raise ValueError(f"{task}: model output did not match {schema.__name__}: {out.get('parsing_error')}")
        return out["parsed"], _usage(out["raw"])

    def text(self, system, user, *, task):
        msg = self.chat.invoke([("system", system), ("human", user)])
        content = msg.content if isinstance(msg.content, str) else "".join(
            p.get("text", "") for p in msg.content if isinstance(p, dict))
        return content, _usage(msg)


class FallbackLLM:
    """Tries each LLM in order; the first that answers wins. Failures are kept for the trace."""

    def __init__(self, llms: list):
        if not llms:
            raise RuntimeError("No LLM available: set LLM_MODELS and at least one provider key in .env")
        self.llms = llms
        self.model_name = llms[0].model_name
        self.last_errors: list[str] = []

    def _try(self, method: str, *args, **kw):
        import time

        rounds = int(os.getenv("LLM_CHAIN_ROUNDS", "3"))
        wait = float(os.getenv("LLM_RETRY_WAIT", "20"))
        for r in range(rounds):
            try:
                return self._round(method, *args, **kw)
            except RuntimeError:
                limited = all(("429" in e or "rate" in e.lower() or "quota" in e.lower() or "Timeout" in e)
                              for e in self.last_errors)
                if not limited or r == rounds - 1:
                    raise
                time.sleep(wait * (r + 1))             # free tiers reset per minute: wait, then try the chain again

    def _round(self, method: str, *args, **kw):
        import concurrent.futures as cf

        self.last_errors = []
        timeout = float(os.getenv("LLM_CALL_TIMEOUT", "45"))
        for llm in self.llms:
            ex = cf.ThreadPoolExecutor(1)
            try:
                try:                                    # a provider that hangs must not freeze the agent
                    out = ex.submit(getattr(llm, method), *args, **kw).result(timeout=timeout)
                except cf.TimeoutError:
                    raise TimeoutError(f"no answer in {timeout:.0f}s") from None
                self.model_name = llm.model_name
                return out
            except Exception as e:                      # rate limit, quota, outage, timeout, bad output -> next
                self.last_errors.append(f"{llm.model_name}: {type(e).__name__}: {str(e)[:160]}")
            finally:
                ex.shutdown(wait=False, cancel_futures=True)
        raise RuntimeError("All LLM providers failed: " + " | ".join(self.last_errors))

    def structured(self, schema, system, user, *, task):
        return self._try("structured", schema, system, user, task=task)

    def text(self, system, user, *, task):
        return self._try("text", system, user, task=task)


def from_env(var: str = "LLM_MODELS", fallback_var: str = "LLM_MODEL") -> FallbackLLM:
    raw = os.getenv(var) or os.getenv(fallback_var) or ""
    specs = [s.strip() for s in raw.split(",") if s.strip()]
    return FallbackLLM([LangChainLLM(s) for s in specs if has_key(s)])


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
