"""List models each configured key can use (free ones where the API says so). Keys are never printed."""
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.config import load_domain  # noqa: E402,F401  (loads .env)

_out = open(Path(__file__).resolve().parent.parent / ".vscode" / "models.txt", "w", encoding="utf-8")
_print = print


def print(*a, **k):  # noqa: A001 — also keep a copy in .vscode/models.txt (git-ignored)
    _print(*a, **k)
    _print(*a, file=_out, flush=True)


def get(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "data-agent", **(headers or {})})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode())


def show(name, fn):
    try:
        ids = fn()
        print(f"\n== {name} ({len(ids)})", flush=True)
        for i in ids[:40]:
            print("  ", i, flush=True)
    except Exception as e:
        print(f"\n== {name}: ERROR {type(e).__name__}: {str(e)[:200]}", flush=True)


k = os.getenv("GROQ_API_KEY")
if k:
    show("groq", lambda: sorted(m["id"] for m in get("https://api.groq.com/openai/v1/models",
                                                     {"Authorization": f"Bearer {k}"})["data"]))
k = os.getenv("GOOGLE_API_KEY")
if k:
    show("gemini (generateContent)", lambda: [m["name"].split("/")[-1] for m in get(
        "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
        {"x-goog-api-key": k})["models"] if "generateContent" in m.get("supportedGenerationMethods", [])])
show("openrouter :free", lambda: sorted(m["id"] for m in get("https://openrouter.ai/api/v1/models")["data"]
                                        if m["id"].endswith(":free")))
k = os.getenv("REQUESTY_API_KEY")
if k:
    def rq():
        data = get("https://router.requesty.ai/v1/models", {"Authorization": f"Bearer {k}"})["data"]
        free = [m["id"] for m in data if str(m.get("input_price", m.get("pricing", {}).get("prompt", "1"))) in ("0", "0.0")]
        return free or [f"(no price field) first ids: {[m['id'] for m in data[:10]]} keys={list(data[0].keys())}"]
    show("requesty free", rq)
k = os.getenv("MISTRAL_API_KEY")
if k:
    show("mistral", lambda: sorted(m["id"] for m in get("https://api.mistral.ai/v1/models",
                                                        {"Authorization": f"Bearer {k}"})["data"]))
