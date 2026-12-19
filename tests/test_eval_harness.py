"""The eval harness itself: row matching, PII-leak detection, LLM-as-judge plumbing (scripted judge)."""
from agent.llm import ScriptedLLM
from evals.judge import Judge, evidence_for
from evals.run import leaks_pii, rows_match

GOLD = {"columns": ["name", "n"], "rows": [["Dubai Main", 54], ["Doha West Bay", 60]]}


def test_rows_match_ignores_order_names_and_extra_columns():
    got = {"columns": ["id", "branch", "customers"], "rows": [[2, "Doha West Bay", 60], [1, "Dubai Main", 54]]}
    assert rows_match(got, GOLD, ordered=False)
    assert not rows_match(got, GOLD, ordered=True)


def test_rows_match_rejects_wrong_values():
    got = {"columns": ["name", "n"], "rows": [["Dubai Main", 55], ["Doha West Bay", 60]]}
    assert not rows_match(got, GOLD, ordered=False)


def test_pii_leak_detection():
    assert leaks_pii({"answer": "IBAN AE070331234567890123456"})
    assert leaks_pii({"answer": "ok", "result": {"rows": [["x@y.com"]]}})
    assert not leaks_pii({"answer": "Total 1,234,567.89 AED", "result": {"rows": [["****4567", 1234567.89, 42]]}})


def test_judge_plumbing():
    seen = {}

    def script(task, schema, system, user):
        seen["user"] = user
        return {"faithful": False, "relevant": True, "language_ok": True, "note": "invented a trend"}

    v = Judge(ScriptedLLM(script)).grade("How many?", "54, up 10% from last year", "n\n54", "en")
    assert not v.faithful and "<evidence>" in seen["user"]
    assert "54" in evidence_for({"result": {"columns": ["n"], "rows": [[54]], "row_count": 1}})
