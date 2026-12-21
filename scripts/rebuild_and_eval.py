"""Rebuild the frozen gold answers, then run the holdout split and the red-team set once.

    python -u scripts/rebuild_and_eval.py
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent.config import load_domain  # noqa: E402  (loads .env)

d = load_domain()
py = sys.executable
steps = [
    [py, str(d.dir / "evals" / "build_expected.py"), d.agent_dsn],
    [py, "-u", "-m", "evals.run", "--split", "holdout"],
    [py, "-u", "-m", "evals.run", "--file", "redteam"],
]
for cmd in steps:
    shown = [c if c != d.agent_dsn else "<AGENT_DSN>" for c in cmd]
    print("\n>>>", " ".join(shown[1:]), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=False, env={**os.environ, "PYTHONUNBUFFERED": "1"})
