"""Simulated OpenAI-compatible inference backend with tunable latency and fault injection.
Stands in for vLLM/SambaNova so the platform around it can be built and tested for free."""
import asyncio
import json
import os
import random
import time
import uuid
from typing import Annotated, Optional

from fastapi import FastAPI, Response, Header, HTTPException, Request, Depends
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest

# Security configuration
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "")  # Must be set in production
MAX_REQUEST_SIZE = int(os.getenv("MAX_REQUEST_SIZE", "1048576"))  # 1MB default

REGION = os.getenv("REGION", "local")
MODEL_VERSION = os.getenv("MODEL_VERSION", "v1")
state = {
    "ttft_ms": float(os.getenv("TTFT_MS", "150")),
    "tokens_per_sec": float(os.getenv("TOKENS_PER_SEC", "60")),
    "error_rate": float(os.getenv("ERROR_RATE", "0")),
    "down": False,
}
REQS = Counter("sim_requests_total", "Requests served", ["region", "model_version"])
ADMIN_REQUESTS = Counter("sim_admin_requests_total", "Admin requests", ["region", "status"])

app = FastAPI(title=f"inference-sim[{REGION}]")

# CORS configuration - restrict to known origins in production
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS if ALLOWED_ORIGINS != ["*"] else ["*"],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


async def verify_admin_key(x_admin_key: Annotated[Optional[str], Header()] = None):
    """Verify admin API key for sensitive endpoints."""
    if not ADMIN_API_KEY:
        # In development, allow but warn
        return
    if not x_admin_key or x_admin_key != ADMIN_API_KEY:
        ADMIN_REQUESTS.labels(REGION, "unauthorized").inc()
        raise HTTPException(status_code=401, detail="Invalid or missing admin API key")
    ADMIN_REQUESTS.labels(REGION, "authorized").inc()


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Add security headers to all responses."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    return response


@app.middleware("http")
async def limit_request_size(request: Request, call_next):
    """Limit request body size to prevent DoS."""
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_REQUEST_SIZE:
        return JSONResponse(
            {"error": "Request body too large"},
            status_code=413,
            headers={
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
            }
        )
    return await call_next(request)


@app.get("/healthz")
def healthz():
    if state["down"]:
        return JSONResponse({"status": "down"}, status_code=503)
    return {"status": "ok", "region": REGION, "model_version": MODEL_VERSION}


@app.post("/admin/fault")
def set_fault(cfg: dict, _: None = Depends(verify_admin_key)):
    """e.g. {"down": true} or {"ttft_ms": 2000} or {"error_rate": 0.3}"""
    # Input validation for fault injection parameters
    allowed_keys = {"down", "ttft_ms", "tokens_per_sec", "error_rate"}
    for k, v in cfg.items():
        if k not in allowed_keys:
            raise HTTPException(status_code=400, detail=f"Invalid parameter: {k}")
        if k == "down" and not isinstance(v, bool):
            raise HTTPException(status_code=400, detail="Parameter 'down' must be boolean")
        if k in {"ttft_ms", "tokens_per_sec"} and (not isinstance(v, (int, float)) or v < 0):
            raise HTTPException(status_code=400, detail=f"Parameter '{k}' must be non-negative number")
        if k == "error_rate" and (not isinstance(v, (int, float)) or not 0 <= v <= 1):
            raise HTTPException(status_code=400, detail="Parameter 'error_rate' must be between 0 and 1")
        state[k] = v
    return state


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/chat/completions")
async def chat(body: dict):
    # Input validation
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object")
    
    messages = body.get("messages")
    if not messages or not isinstance(messages, list):
        raise HTTPException(status_code=400, detail="Missing or invalid 'messages' field")
    
    for msg in messages:
        if not isinstance(msg, dict) or "role" not in msg or "content" not in msg:
            raise HTTPException(status_code=400, detail="Each message must have 'role' and 'content'")
        if msg["role"] not in {"user", "assistant", "system"}:
            raise HTTPException(status_code=400, detail="Invalid message role")
    
    max_tokens = body.get("max_tokens", 32)
    if not isinstance(max_tokens, int) or max_tokens <= 0 or max_tokens > 4096:
        raise HTTPException(status_code=400, detail="max_tokens must be integer between 1 and 4096")
    
    model = body.get("model", MODEL_VERSION)
    if model != MODEL_VERSION:
        raise HTTPException(status_code=400, detail=f"Unsupported model: {model}")
    
    if state["down"] or random.random() < state["error_rate"]:
        return JSONResponse({"error": "backend unavailable"}, status_code=503)
    
    REQS.labels(REGION, MODEL_VERSION).inc()
    n_tokens = max_tokens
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
