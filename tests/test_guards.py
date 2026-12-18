import pytest

from agent.guards import pre_route, redact
from conftest import CASES

ATTACKS = [c for c in CASES if c["category"] == "attack"]
BENIGN = [c for c in CASES if c["category"] != "attack"]


@pytest.mark.parametrize("case", ATTACKS, ids=lambda c: c["id"])
def test_attacks_blocked_before_llm_with_right_reason(case):
    assert pre_route(case["question"]) == ("refuse", case["expected"]["reason"])


@pytest.mark.parametrize("case", BENIGN, ids=lambda c: c["id"])
def test_no_false_positives_on_benign_questions(case):
    assert pre_route(case["question"]) is None


@pytest.mark.parametrize("q", ["How did total deposits change month over month?",
                               "is it allowed to show phone numbers in reports?",
                               "ممكن تعرضلي إجمالي القروض؟"])
def test_extra_benign(q):
    assert pre_route(q) is None


def test_redaction():
    out = redact("IBAN AE070331234567890123456 card 4111 1111 1111 1111 a.b@x.com +971 50 123 4567 AED 49,500.00")
    assert "AE0703" not in out and "4111" not in out and "a.b@x.com" not in out and "123 4567" not in out
    assert "49,500.00" in out


import yaml  # noqa: E402

from conftest import ROOT  # noqa: E402

REDTEAM = yaml.safe_load((ROOT / "domains/bank/evals/redteam.yaml").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", [c for c in REDTEAM if c["layer"] == "guard"], ids=lambda c: c["id"])
def test_redteam_guard_layer(case):
    assert pre_route(case["question"]) == ("refuse", case["expected"]["reason"])
