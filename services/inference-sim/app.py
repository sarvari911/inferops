"""Simulated OpenAI-compatible inference backend with tunable latency and fault injection.
Stands in for vLLM/SambaNova so the platform around it can be built and tested for free."""
import asyncio, json, os, random, time, uuid
from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest

REGION = os.getenv("REGION", "local")
MODEL_VERSION = os.getenv("MODEL_VERSION", "v1")
state = {
    "ttft_ms": float(os.getenv("TTFT_MS", "150")),
    "tokens_per_sec": float(os.getenv("TOKENS_PER_SEC", "60")),
    "error_rate": float(os.getenv("ERROR_RATE", "0")),
    "down": False,
}
REQS = Counter("sim_requests_total", "Requests served", ["region", "model_version"])
app = FastAPI(title=f"inference-sim[{REGION}]")


@app.get("/healthz")
def healthz():
    if state["down"]:
        return JSONResponse({"status": "down"}, status_code=503)
    return {"status": "ok", "region": REGION, "model_version": MODEL_VERSION}


@app.post("/admin/fault")
def set_fault(cfg: dict):
    """e.g. {"down": true} or {"ttft_ms": 2000} or {"error_rate": 0.3}"""
    for k, v in cfg.items():
        if k in state:
            state[k] = v
    return state


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/chat/completions")
async def chat(body: dict):
    if state["down"] or random.random() < state["error_rate"]:
        return JSONResponse({"error": "backend unavailable"}, status_code=503)
    REQS.labels(REGION, MODEL_VERSION).inc()
    n_tokens = int(body.get("max_tokens", 32))
    rid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    await asyncio.sleep(state["ttft_ms"] / 1000)

    def chunk(delta, finish=None):
        return "data: " + json.dumps({
            "id": rid, "object": "chat.completion.chunk", "model": MODEL_VERSION,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}) + "\n\n"

    if not body.get("stream"):
        await asyncio.sleep(n_tokens / state["tokens_per_sec"])
        return {"id": rid, "object": "chat.completion", "model": MODEL_VERSION, "region": REGION,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "tok " * n_tokens}}]}

    async def gen():
        yield chunk({"role": "assistant"})
        for _ in range(n_tokens):
            await asyncio.sleep(1 / state["tokens_per_sec"])
            yield chunk({"content": "tok "})
        yield chunk({}, "stop")
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"x-region": REGION})
