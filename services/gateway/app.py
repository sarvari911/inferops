"""Latency-aware, failover-capable gateway in front of regional inference backends."""
import asyncio
import os
import time
import re
from contextlib import asynccontextmanager
from typing import Annotated, Optional
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Response, Header, HTTPException, Request, Depends
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

# Security configuration
API_KEY = os.getenv("API_KEY", "")  # Must be set in production
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "")  # For admin endpoints
MAX_REQUEST_SIZE = int(os.getenv("MAX_REQUEST_SIZE", "1048576"))  # 1MB default
RATE_LIMIT = os.getenv("RATE_LIMIT", "1000/minute")  # Default 1000/minute for testing
HEALTH_CHECK_TIMEOUT = float(os.getenv("HEALTH_CHECK_TIMEOUT", "1.5"))
REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "30.0"))

# BACKENDS SSRF protection - only allow http/https to private/internal networks
ALLOWED_BACKEND_PATTERNS = [
    r"^https?://[a-zA-Z0-9.-]+:\d+$",  # hostname:port
    r"^https?://\d{1,3}(\.\d{1,3}){3}:\d+$",  # IP:port
]
# Block localhost, loopback, and metadata endpoints by default
BLOCKED_HOSTS = {
    "localhost", "127.0.0.1", "0.0.0.0", "::1",
    "169.254.169.254",  # AWS metadata
    "metadata.google.internal",  # GCP metadata
}
# Allow localhost and 127.0.0.1 in development (when ALLOW_LOCALHOST=true)
ALLOW_LOCALHOST = os.getenv("ALLOW_LOCALHOST", "false").lower() == "true"
if ALLOW_LOCALHOST:
    BLOCKED_HOSTS = {h for h in BLOCKED_HOSTS if h not in {"localhost", "127.0.0.1"}}

def validate_backend_url(url: str) -> bool:
    """Validate backend URL to prevent SSRF."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        
        hostname = parsed.hostname
        if not hostname:
            return False
            
        # Block localhost and metadata endpoints
        if hostname in BLOCKED_HOSTS:
            return False
        
        # Validate port
        port = parsed.port
        if port is None or not (1 <= port <= 65535):
            return False
            
        # Check against allowed patterns
        for pattern in ALLOWED_BACKEND_PATTERNS:
            if re.match(pattern, url):
                return True
        return False
    except Exception:
        return False


# Parse and validate BACKENDS
_raw_backends = os.getenv("BACKENDS", "")
BACKENDS = {}
for p in _raw_backends.split(","):
    if not p:
        continue
    try:
        region, url = p.split("=", 1)
        if validate_backend_url(url):
            BACKENDS[region] = url
        else:
            print(f"WARNING: Rejected unsafe backend URL for region '{region}': {url}")
    except ValueError:
        print(f"WARNING: Invalid BACKENDS format: {p}")

if not BACKENDS:
    raise RuntimeError("No valid backends configured. Set BACKENDS env var with format 'region=url,region=url'")

EWMA_ALPHA = 0.3
HEALTH_INTERVAL = float(os.getenv("HEALTH_INTERVAL", "2"))

REQS = Counter("gateway_requests_total", "Requests by region and outcome", ["region", "status"])
FAILOVERS = Counter("gateway_failovers_total", "Failovers away from a region", ["from_region"])
TTFT = Histogram("gateway_ttft_seconds", "Time to first byte from backend", ["region"],
                 buckets=(.05, .1, .2, .3, .5, .75, 1, 2, 5))
UP = Gauge("gateway_backend_up", "1 if backend passes health check", ["region"])
RATE_LIMIT_EXCEEDED = Counter("gateway_rate_limit_exceeded_total", "Rate limit exceeded", ["client_ip"])

health = {r: True for r in BACKENDS}
ewma = {r: 0.0 for r in BACKENDS}  # smoothed TTFT seconds; 0 = no data yet
client: httpx.AsyncClient

# Rate limiter
limiter = Limiter(key_func=get_remote_address, default_limits=[RATE_LIMIT])

async def verify_api_key(x_api_key: Annotated[Optional[str], Header()] = None):
    """Verify API key for inference endpoints."""
    if not API_KEY:
        return  # Development mode - allow but warn
    if not x_api_key or x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


async def verify_admin_key(x_admin_key: Annotated[Optional[str], Header()] = None):
    """Verify admin API key for sensitive endpoints."""
    if not ADMIN_API_KEY:
        return
    if not x_admin_key or x_admin_key != ADMIN_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing admin API key")


@asynccontextmanager
async def lifespan(_):
    global client
    # Configure timeouts to prevent hanging connections
    timeout = httpx.Timeout(
        connect=5.0,
        read=REQUEST_TIMEOUT,
        write=10.0,
        pool=5.0
    )
    limits = httpx.Limits(max_keepalive_connections=20, max_connections=100)
    client = httpx.AsyncClient(timeout=timeout, limits=limits)
    task = asyncio.create_task(health_loop())
    yield
    task.cancel()
    await client.aclose()


async def health_loop():
    while True:
        for region, url in BACKENDS.items():
            try:
                r = await client.get(f"{url}/healthz", timeout=HEALTH_CHECK_TIMEOUT)
                health[region] = r.status_code == 200
            except Exception:
                health[region] = False
            UP.labels(region).set(1 if health[region] else 0)
        await asyncio.sleep(HEALTH_INTERVAL)


def route_order():
    """Healthy regions first, fastest (lowest EWMA TTFT) first; unhealthy as last resort."""
    up = sorted((r for r in BACKENDS if health[r]), key=lambda r: ewma[r])
    down = [r for r in BACKENDS if not health[r]]
    return up + down


app = FastAPI(title="inferops-gateway", lifespan=lifespan)

# Add rate limiter
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS configuration
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS if ALLOWED_ORIGINS != ["*"] else ["*"],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)



@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Add security headers to all responses."""
    print(f"DEBUG: add_security_headers called for {request.method} {request.url.path}")
    response = await call_next(request)
    print(f"DEBUG: add_security_headers adding headers")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    return response


@app.middleware("http")
async def limit_request_size(request: Request, call_next):
    """Limit request body size to prevent DoS."""
    print(f"DEBUG: limit_request_size called for {request.method} {request.url.path}")
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_REQUEST_SIZE:
        print(f"DEBUG: Request size limit exceeded: {content_length}")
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
@limiter.limit("30/minute")
async def healthz(request: Request):
    print(f"DEBUG: healthz endpoint called")
    return {"status": "ok", "backends": health}


@app.get("/metrics")
@limiter.limit("10/minute")
async def metrics(request: Request):
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/chat/completions")
@limiter.limit(RATE_LIMIT)
async def chat(request: Request, body: dict, _: None = Depends(verify_api_key)):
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
    
    model = body.get("model", "v1")
    # Model validation can be extended based on configured models
    
    for region in route_order():
        start = time.perf_counter()
        try:
            req = client.build_request("POST", f"{BACKENDS[region]}/v1/chat/completions", json=body)
            resp = await client.send(req, stream=True)
            if resp.status_code >= 500:
                await resp.aclose()
                raise RuntimeError(f"{region} returned {resp.status_code}")
        except Exception:
            REQS.labels(region, "error").inc()
            FAILOVERS.labels(region).inc()
            health[region] = False
            continue

        async def relay(resp=resp, region=region, start=start):
            first = True
            try:
                async for chunk in resp.aiter_raw():
                    if first:
                        dt = time.perf_counter() - start
                        TTFT.labels(region).observe(dt)
                        ewma[region] = dt if ewma[region] == 0 else EWMA_ALPHA * dt + (1 - EWMA_ALPHA) * ewma[region]
                        first = False
                    yield chunk
                REQS.labels(region, "ok").inc()
            finally:
                await resp.aclose()

        return StreamingResponse(relay(), media_type=resp.headers.get("content-type", "application/json"),
                                 headers={"x-served-by": region})
    return JSONResponse({"error": "all regions unavailable"}, status_code=503)