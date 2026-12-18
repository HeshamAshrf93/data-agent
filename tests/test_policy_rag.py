from pathlib import Path

import pytest

from agent.retrieval import PolicyIndex, parse_policies

IDX = PolicyIndex(parse_policies(Path(__file__).resolve().parent.parent / "domains/bank/policies"))


@pytest.mark.parametrize("query,source", [
    ("daily transfer limit retail customer", "POL-TRF-02 §2.1"),
    ("cash deposits structuring series", "POL-CASH-01 §1.3"),
    ("account becomes dormant after inactivity", "POL-KYC-03 §3.3"),
    ("KYC refresh frequency high-risk customer", "POL-KYC-03 §3.1"),
    ("can a report show the full card number", "POL-DATA-05 §5.2"),
    ("provision for loan 120 days past due", "POL-CRD-04 §4.1"),
])
def test_right_clause_in_top3(query, source):
    assert source in [c.source for c in IDX.search(query, k=3)]
