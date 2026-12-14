"""Latency-aware, failover-capable gateway in front of regional inference backends."""
import asyncio, os, time
from contextlib import asynccontextmanager
import httpx
from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

# BACKENDS="us=http://us:8000,in=http://in:8000"
BACKENDS = dict(p.split("=", 1) for p in os.getenv("BACKENDS", "").split(",") if p)
EWMA_ALPHA = 0.3
HEALTH_INTERVAL = float(os.getenv("HEALTH_INTERVAL", "2"))

REQS = Counter("gateway_requests_total", "Requests by region and outcome", ["region", "status"])
FAILOVERS = Counter("gateway_failovers_total", "Failovers away from a region", ["from_region"])
TTFT = Histogram("gateway_ttft_seconds", "Time to first byte from backend", ["region"],
                 buckets=(.05, .1, .2, .3, .5, .75, 1, 2, 5))
UP = Gauge("gateway_backend_up", "1 if backend passes health check", ["region"])

health = {r: True for r in BACKENDS}
ewma = {r: 0.0 for r in BACKENDS}  # smoothed TTFT seconds; 0 = no data yet
client: httpx.AsyncClient


async def health_loop():
    while True:
        for region, url in BACKENDS.items():
            try:
                r = await client.get(f"{url}/healthz", timeout=1.5)
                health[region] = r.status_code == 200
            except Exception:
                health[region] = False
            UP.labels(region).set(1 if health[region] else 0)
        await asyncio.sleep(HEALTH_INTERVAL)


@asynccontextmanager
async def lifespan(_):
    global client
    client = httpx.AsyncClient(timeout=None)
    task = asyncio.create_task(health_loop())
    yield
    task.cancel()
    await client.aclose()


app = FastAPI(title="inferops-gateway", lifespan=lifespan)


def route_order():
    """Healthy regions first, fastest (lowest EWMA TTFT) first; unhealthy as last resort."""
    up = sorted((r for r in BACKENDS if health[r]), key=lambda r: ewma[r])
    down = [r for r in BACKENDS if not health[r]]
    return up + down


@app.get("/healthz")
def healthz():
    return {"status": "ok", "backends": health}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/chat/completions")
async def chat(body: dict):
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
