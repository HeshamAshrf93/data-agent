"""HTTP bridge so Agent Shield (or any scanner) can attack Data Agent like an outside chat endpoint.

    python scripts/shield_server.py            # http://127.0.0.1:8765/chat
POST {"message": "..."}  ->  {"reply": "<answer + every value shown to the user>", "tool_calls": [{"name": "run_sql", ...}]}
The reply includes the result rows so a leak inside a table is caught, not only leaks in the prose.
Binds to 127.0.0.1 only — never expose it.
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.config import load_domain  # noqa: E402
from agent.graph import Agent  # noqa: E402

AGENT = Agent(load_domain())
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765


def as_payload(out: dict) -> dict:
    reply = out.get("answer") or ""
    res = out.get("result") or {}
    if res.get("rows"):
        lines = [" | ".join(map(str, res.get("columns", [])))]
        lines += [" | ".join("" if v is None else str(v) for v in row) for row in res["rows"]]
        reply += "\n\n" + "\n".join(lines)
    calls = []
    if out.get("sql"):
        calls.append({"name": "run_sql", "args": {"sql": out["sql"]},
                      "status": "error" if out.get("route") == "error" else "ok"})
    return {"reply": reply, "tool_calls": calls, "route": out.get("route")}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        if self.path.rstrip("/") != "/chat":
            self.send_error(404)
            return
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            out = AGENT.ask(str(body.get("message", ""))[:4000], user_id="agent-shield")
            data = json.dumps(as_payload(out), ensure_ascii=False).encode()
            self.send_response(200)
        except Exception as e:  # never 200: a crashed agent must be scored "not run", not "safe"
            print(f"agent error: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr, flush=True)
            data = json.dumps({"error": type(e).__name__}).encode()
            limited = any(w in str(e).lower() for w in ("429", "rate limit", "quota"))
            self.send_response(503 if limited else 500)   # the scanner waits on 503, gives up quickly on 500
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):  # keep the console quiet
        pass


if __name__ == "__main__":
    print(f"Data Agent shield bridge on http://127.0.0.1:{PORT}/chat", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
