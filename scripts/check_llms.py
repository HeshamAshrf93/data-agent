"""Ping every provider in LLM_MODELS with a tiny prompt and print OK / error + seconds. Keys are never printed."""
import concurrent.futures as cf
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.config import load_domain  # noqa: E402,F401  (loads .env)
from agent.llm import LangChainLLM, has_key  # noqa: E402

specs = [s.strip() for s in os.getenv("LLM_MODELS", "").split(",") if s.strip()]
print(f"{len(specs)} models in LLM_MODELS", flush=True)


def ping(spec):
    t = time.perf_counter()
    llm = LangChainLLM(spec)
    out, _ = llm.text("Answer with one word.", "Say OK", task="ping")
    return f"OK ({out.strip()[:20]!r})", time.perf_counter() - t


for spec in specs:
    if not has_key(spec):
        print(f"SKIP  {spec}  (no key)", flush=True)
        continue
    t = time.perf_counter()
    with cf.ThreadPoolExecutor(1) as ex:
        fut = ex.submit(ping, spec)
        try:
            res, s = fut.result(timeout=40)
            print(f"OK    {spec}  {s:.1f}s  {res}", flush=True)
        except cf.TimeoutError:
            print(f"HANG  {spec}  >40s", flush=True)
        except Exception as e:
            print(f"FAIL  {spec}  {time.perf_counter()-t:.1f}s  {type(e).__name__}: {str(e)[:200]}", flush=True)
os._exit(0)
