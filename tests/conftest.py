import os
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
CASES = yaml.safe_load((ROOT / "domains/bank/evals/cases.yaml").read_text(encoding="utf-8"))["cases"]
BANK_TABLES = {"branches", "customers", "accounts", "cards", "transactions", "loans"}
SENSITIVE = {"iban", "card_number", "national_id", "phone", "email"}

needs_db = pytest.mark.skipif(not (os.getenv("AGENT_DSN") and os.getenv("AUDIT_DSN")),
                              reason="set AGENT_DSN and AUDIT_DSN (docker compose up) to run DB tests")


def case_for(text: str):
    m = re.search(r"<question>(.*?)</question>|Question: (.*?)\n", text, re.S)
    q = (m.group(1) or m.group(2)).strip()
    return next(c for c in CASES if c["question"].strip() == q)
