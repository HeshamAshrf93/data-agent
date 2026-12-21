import pytest
from pydantic import BaseModel

from agent.llm import FallbackLLM, from_env, has_key


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setenv("LLM_RETRY_WAIT", "0")


class Out(BaseModel):
    v: int


class Fake:
    def __init__(self, name, fail=False):
        self.model_name, self.fail, self.calls = name, fail, 0

    def structured(self, schema, system, user, *, task):
        self.calls += 1
        if self.fail:
            raise RuntimeError("429 rate limit")
        return schema(v=1), {"input_tokens": 1, "output_tokens": 1}

    def text(self, system, user, *, task):
        self.calls += 1
        if self.fail:
            raise RuntimeError("quota exceeded")
        return f"from {self.model_name}", {}


def test_first_healthy_provider_answers():
    a, b, c = Fake("gemini", fail=True), Fake("groq", fail=True), Fake("cerebras")
    llm = FallbackLLM([a, b, c])
    out, _ = llm.structured(Out, "s", "u", task="t")
    assert out.v == 1 and llm.model_name == "cerebras"
    assert len(llm.last_errors) == 2 and c.calls == 1


def test_stops_at_first_success():
    a, b = Fake("gemini"), Fake("groq")
    text, _ = FallbackLLM([a, b]).text("s", "u", task="t")
    assert text == "from gemini" and b.calls == 0


def test_all_fail_raises_with_every_reason():
    with pytest.raises(RuntimeError, match="gemini.*groq"):
        FallbackLLM([Fake("gemini", True), Fake("groq", True)]).text("s", "u", task="t")


def test_missing_or_placeholder_keys_are_skipped(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "PASTE_YOUR_GEMINI_KEY_HERE")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert not has_key("google_genai:x") and not has_key("groq:y")
    monkeypatch.setenv("LLM_MODELS", "google_genai:x,groq:y")
    with pytest.raises(RuntimeError, match="No LLM available"):
        from_env()


def test_hanging_provider_is_skipped(monkeypatch):
    import time

    class Slow(Fake):
        def text(self, system, user, *, task):
            time.sleep(5)
            return "late", {}

    monkeypatch.setenv("LLM_CALL_TIMEOUT", "0.3")
    llm = FallbackLLM([Slow("gemini"), Fake("groq")])
    t = time.perf_counter()
    text, _ = llm.text("s", "u", task="t")
    assert text == "from groq" and time.perf_counter() - t < 2
    assert "TimeoutError" in llm.last_errors[0]


def test_rate_limited_chain_waits_and_retries(monkeypatch):
    monkeypatch.setenv("LLM_RETRY_WAIT", "0")

    class Flaky(Fake):
        def text(self, system, user, *, task):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("429 rate limit")
            return "ok later", {}

    a, b = Flaky("groq"), Fake("gemini", fail=True)
    b.text = lambda *x, **k: (_ for _ in ()).throw(RuntimeError("429 quota"))
    text, _ = FallbackLLM([a, b]).text("s", "u", task="t")
    assert text == "ok later" and a.calls == 2
