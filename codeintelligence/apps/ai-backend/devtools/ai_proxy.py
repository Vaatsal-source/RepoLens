"""A local stand-in for the Gemini API, so development and tests never spend real quota.

Modes
  mock     (default) Answers every call locally. Embeddings are hashed bags of words, so similar texts get
           similar vectors and retrieval behaves realistically. Generation returns a canned, cited answer.
  forward  Relays calls to the real API, but only until --budget requests have been spent; after that it
           answers 429 itself. Use it for the one final smoke test against real Gemini.

Failure injection (for testing backoff and fallbacks): POST /__config with any of
  fail_next      - the next N model calls return 429
  rpm_limit      - enforce a real per-minute limit (429 beyond it)
  fail_status    - status used for injected failures (default 429)
  latency_ms     - artificial delay per call
Inspect with GET /__stats, reset with POST /__reset.

Run:  python -m devtools.ai_proxy --port 8765        then set GEMINI_BASE_URL=http://127.0.0.1:8765
"""
import argparse
import hashlib
import json
import math
import os
import re
import threading
import time
from collections import deque

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

UPSTREAM = "https://generativelanguage.googleapis.com"
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]+")


def hash_embedding(text: str, dim: int = 768) -> list:
    vec = [0.0] * dim
    for token in _TOKEN_RE.findall(text.lower()):
        digest = int(hashlib.md5(token.encode()).hexdigest(), 16)
        vec[digest % dim] += 1.0 + (digest >> 20) % 3 * 0.0  # deterministic, bucket-hashed term frequency
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def create_app(mode: str = "mock", budget: int = None) -> FastAPI:
    app = FastAPI(title="AI proxy")
    lock = threading.Lock()
    state = {"mode": mode, "budget": budget, "calls": [], "config": {}, "recent": deque()}

    def reset():
        state["calls"] = []
        state["config"] = {"fail_next": 0, "rpm_limit": None, "fail_status": 429, "latency_ms": 0}
        state["recent"].clear()

    reset()

    def kind_of(path: str) -> str:
        if "embedContent" in path or "batchEmbedContents" in path:
            return "embed"
        if "streamGenerateContent" in path:
            return "stream"
        if "generateContent" in path:
            return "generate"
        return "other"

    def injected_failure(kind: str):
        cfg = state["config"]
        with lock:
            now = time.time()
            recent = state["recent"]
            while recent and now - recent[0] > 60:
                recent.popleft()
            reason = None
            if state["budget"] is not None and len([c for c in state["calls"] if c["status"] < 400]) >= state["budget"]:
                reason = "Proxy budget exhausted"
            elif cfg["fail_next"] > 0:
                cfg["fail_next"] -= 1
                reason = "Injected failure"
            elif cfg["rpm_limit"] and len(recent) >= cfg["rpm_limit"]:
                reason = "Per-minute limit reached"
            if reason is None:
                recent.append(now)
                return None
            status = cfg["fail_status"] if reason != "Proxy budget exhausted" else 429
            return JSONResponse(
                {"error": {"code": status, "message": reason, "status": "RESOURCE_EXHAUSTED" if status == 429 else "UNAVAILABLE"}},
                status_code=status,
            )

    def record(kind, path, status, prompt_chars=0, out_chars=0, items=1):
        with lock:
            state["calls"].append({
                "kind": kind, "path": path, "status": status, "items": items,
                "approx_in_tokens": prompt_chars // 4, "approx_out_tokens": out_chars // 4,
            })

    @app.get("/__stats")
    def stats():
        ok = [c for c in state["calls"] if c["status"] < 400]
        by_kind = {}
        for c in state["calls"]:
            row = by_kind.setdefault(c["kind"], {"requests": 0, "ok": 0, "rejected": 0, "items": 0, "in_tokens": 0, "out_tokens": 0})
            row["requests"] += 1
            row["ok" if c["status"] < 400 else "rejected"] += 1
            row["items"] += c["items"] if c["status"] < 400 else 0
            row["in_tokens"] += c["approx_in_tokens"]
            row["out_tokens"] += c["approx_out_tokens"]
        return {"mode": state["mode"], "total_requests": len(state["calls"]), "successful": len(ok), "by_kind": by_kind, "calls": state["calls"][-50:]}

    @app.post("/__config")
    async def set_config(request: Request):
        state["config"].update(await request.json())
        return state["config"]

    @app.post("/__reset")
    def do_reset():
        reset()
        return {"ok": True}

    @app.api_route("/{path:path}", methods=["POST", "GET"])
    async def handle(path: str, request: Request):
        full = "/" + path
        kind = kind_of(full)
        body = await request.json() if request.method == "POST" else {}
        failure = injected_failure(kind)
        if failure is not None:
            record(kind, full, failure.status_code)
            return failure
        delay = state["config"]["latency_ms"]
        if delay:
            time.sleep(delay / 1000)

        if state["mode"] == "forward":
            return await _forward(request, full, body, kind, record)

        if kind == "embed":
            if "requests" in body:
                texts = ["".join(p.get("text", "") for p in r["content"]["parts"]) for r in body["requests"]]
                dim = body["requests"][0].get("outputDimensionality", 768)
            else:
                texts = ["".join(p.get("text", "") for p in body["content"]["parts"])]
                dim = body.get("outputDimensionality", 768)
            record(kind, full, 200, prompt_chars=sum(map(len, texts)), items=len(texts))
            vectors = [{"values": hash_embedding(t, dim)} for t in texts]
            return {"embeddings": vectors} if "requests" in body else {"embedding": vectors[0]}

        if kind in ("generate", "stream"):
            prompt = json.dumps(body.get("contents", ""))
            files = list(dict.fromkeys(re.findall(r'path=\\"([^\\"]+)\\" lines=\\"(\d+-\d+)\\"', prompt)))[:3]
            cites = ", ".join(f"`{p}:{l}`" for p, l in files) or "the repository overview"
            text = f"[mock answer] Based on {cites}. This is a deterministic reply from the local AI proxy; no real model was called."
            record(kind, full, 200, prompt_chars=len(prompt), out_chars=len(text))
            usage = {"promptTokenCount": len(prompt) // 4, "candidatesTokenCount": len(text) // 4, "totalTokenCount": (len(prompt) + len(text)) // 4}

            def candidate(part):
                return {"candidates": [{"content": {"role": "model", "parts": [{"text": part}]}, "finishReason": "STOP", "index": 0}], "usageMetadata": usage}

            if kind == "generate":
                return candidate(text)
            third = max(1, len(text) // 3)
            pieces = [text[i : i + third] for i in range(0, len(text), third)]
            return StreamingResponse(("data: " + json.dumps(candidate(p)) + "\r\n\r\n" for p in pieces), media_type="text/event-stream")

        record(kind, full, 404)
        return JSONResponse({"error": {"code": 404, "message": f"Unsupported path {full}"}}, status_code=404)

    return app


async def _forward(request: Request, path: str, body: dict, kind: str, record):
    key = request.headers.get("x-goog-api-key") or os.getenv("GEMINI_API_KEY", "")  # the caller's own key; never stored
    async with httpx.AsyncClient(timeout=60) as client:
        upstream = await client.post(UPSTREAM + path, params=dict(request.query_params), json=body, headers={"x-goog-api-key": key})
    record(kind, path, upstream.status_code, prompt_chars=len(json.dumps(body)), out_chars=len(upstream.text), items=len(body.get("requests", [1])))
    return Response(upstream.content, status_code=upstream.status_code, media_type=upstream.headers.get("content-type"))


def run_in_thread(port: int, **kwargs):
    """Start the proxy on a background thread (used by tests). Returns (server, thread, app)."""
    app = create_app(**kwargs)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread, app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--mode", choices=["mock", "forward"], default="mock")
    parser.add_argument("--budget", type=int, default=None, help="max successful requests (forward mode safety cap)")
    args = parser.parse_args()
    if args.mode == "forward" and args.budget is None:
        parser.error("forward mode requires --budget so a bug can't drain your quota")
    uvicorn.run(create_app(args.mode, args.budget), host="127.0.0.1", port=args.port, log_level="warning")
