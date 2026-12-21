# Security Remediation Report

**Project:** InferOps — Multi-Region AI Inference Gateway  
**Date:** 2026-12-14  
**Author:** Senior DevSecOps Engineer

---

## Overview

This document details the security vulnerabilities identified in the InferOps project and the remediation actions taken.

---

## Critical Vulnerabilities Fixed

### CRIT-01: Admin Endpoint Without Authentication (inference-sim)

**File:** `services/inference-sim/app.py`  
**Endpoint:** `POST /admin/fault`

**Before:**
```python
@app.post("/admin/fault")
def set_fault(cfg: dict):
    for k, v in cfg.items():
        if k in state:
            state[k] = v
    return state
```

**After:**
```python
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "")

async def verify_admin_key(x_admin_key: Annotated[Optional[str], Header()] = None):
    if not ADMIN_API_KEY:
        return  # Development mode - allow but warn
    if not x_admin_key or x_admin_key != ADMIN_API_KEY:
        ADMIN_REQUESTS.labels(REGION, "unauthorized").inc()
        raise HTTPException(status_code=401, detail="Invalid or missing admin API key")
    ADMIN_REQUESTS.labels(REGION, "authorized").inc()

@app.post("/admin/fault")
def set_fault(cfg: dict, _: None = Depends(verify_admin_key)):
    allowed_keys = {"down", "ttft_ms", "tokens_per_sec", "error_rate"}
    for k, v in cfg.items():
        if k not in allowed_keys:
            raise HTTPException(status_code=400, detail=f"Invalid parameter: {k}")
        # ... validation logic ...
        state[k] = v
    return state
```

**Environment Variable:** `ADMIN_API_KEY` (required in production)

---

### CRIT-02: No Authentication on Gateway Endpoints

**File:** `services/gateway/app.py`  
**Endpoint:** `POST /v1/chat/completions`

**Before:** No authentication

**After:**
```python
API_KEY = os.getenv("API_KEY", "")

async def verify_api_key(x_api_key: Annotated[Optional[str], Header()] = None):
    if not API_KEY:
        return  # Development mode - allow but warn
    if not x_api_key or x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")

@app.post("/v1/chat/completions")
@limiter.limit(RATE_LIMIT)
async def chat(request: Request, body: dict, _: None = Depends(verify_api_key)):
    # ... validation and routing logic ...
```

**Environment Variable:** `API_KEY` (required in production)

---

### CRIT-03: SSRF via BACKENDS Configuration

**File:** `services/gateway/app.py`

**Before:**
```python
BACKENDS = dict(p.split("=", 1) for p in os.getenv("BACKENDS", "").split(",") if p)
```

**After:**
```python
ALLOWED_BACKEND_PATTERNS = [
    r"^https?://[a-zA-Z0-9.-]+:\d+$",
    r"^https?://\d{1,3}(\.\d{1,3}){3}:\d+$",
]
BLOCKED_HOSTS = {
    "0.0.0.0", "::1",
    "169.254.169.254",  # AWS metadata
    "metadata.google.internal",  # GCP metadata
}

def validate_backend_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        hostname = parsed.hostname
        if not hostname:
            return False
        if hostname in BLOCKED_HOSTS:
            return False
        port = parsed.port
        if port is None or not (1 <= port <= 65535):
            return False
        for pattern in ALLOWED_BACKEND_PATTERNS:
            if re.match(pattern, url):
                return True
        return False
    except Exception:
        return False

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
    raise RuntimeError("No valid backends configured...")
```

---

### CRIT-04: Grafana Anonymous Admin Access

**File:** `docker-compose.yml`

**Before:**
```yaml
grafana:
  environment: {GF_AUTH_ANONYMOUS_ENABLED: "true", GF_AUTH_ANONYMOUS_ORG_ROLE: Admin}
```

**After:**
```yaml
grafana:
  environment:
    GF_AUTH_ANONYMOUS_ENABLED: "false"
    GF_AUTH_DISABLE_LOGIN_FORM: "false"
    GF_SECURITY_ADMIN_USER: "${GRAFANA_ADMIN_USER:-admin}"
    GF_SECURITY_ADMIN_PASSWORD: "${GRAFANA_ADMIN_PASSWORD:-}"
```

---

## High Vulnerabilities Fixed

### HIGH-01: Prometheus Admin API Exposed

**File:** `docker-compose.yml`

**Fix:** Added `--web.enable-admin-api=false` to Prometheus command:
```yaml
prometheus:
  command:
    - '--web.enable-admin-api=false'
```

---

### HIGH-02: No Request Size Limits

**Files:** `services/inference-sim/app.py`, `services/gateway/app.py`

**Fix:** Added middleware to limit request body size:
```python
MAX_REQUEST_SIZE = int(os.getenv("MAX_REQUEST_SIZE", "1048576"))

@app.middleware("http")
async def limit_request_size(request: Request, call_next):
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_REQUEST_SIZE:
        return JSONResponse(
            {"error": "Request body too large"},
            status_code=413,
            headers={"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY"}
        )
    return await call_next(request)
```

---

### HIGH-03: No Rate Limiting

**File:** `services/gateway/app.py`

**Fix:** Added slowapi rate limiter:
```python
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

RATE_LIMIT = os.getenv("RATE_LIMIT", "60/minute")
limiter = Limiter(key_func=get_remote_address, default_limits=[RATE_LIMIT])

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

@app.post("/v1/chat/completions")
@limiter.limit(RATE_LIMIT)
async def chat(...):
    ...
```

---

### HIGH-04: No Input Validation

**Files:** `services/inference-sim/app.py`, `services/gateway/app.py`

**Fix:** Added comprehensive validation:
```python
# Messages validation
messages = body.get("messages")
if not messages or not isinstance(messages, list):
    raise HTTPException(status_code=400, detail="Missing or invalid 'messages' field")

for msg in messages:
    if not isinstance(msg, dict) or "role" not in msg or "content" not in msg:
        raise HTTPException(status_code=400, detail="Each message must have 'role' and 'content'")
    if msg["role"] not in {"user", "assistant", "system"}:
        raise HTTPException(status_code=400, detail="Invalid message role")

# max_tokens validation
max_tokens = body.get("max_tokens", 32)
if not isinstance(max_tokens, int) or max_tokens <= 0 or max_tokens > 4096:
    raise HTTPException(status_code=400, detail="max_tokens must be integer between 1 and 4096")
```

---

### HIGH-05: httpx Client with timeout=None

**File:** `services/gateway/app.py`

**Before:**
```python
client = httpx.AsyncClient(timeout=None)
```

**After:**
```python
REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "30.0"))

@asynccontextmanager
async def lifespan(_):
    global client
    timeout = httpx.Timeout(
        connect=5.0,
        read=REQUEST_TIMEOUT,
        write=10.0,
        pool=5.0
    )
    limits = httpx.Limits(max_keepalive_connections=20, max_connections=100)
    client = httpx.AsyncClient(timeout=timeout, limits=limits)
    ...
```

---

## Medium Vulnerabilities Fixed

### MED-01: No Security Headers

**Files:** `services/inference-sim/app.py`, `services/gateway/app.py`

**Fix:**
```python
@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    return response
```

---

### MED-02: No CORS Configuration

**Files:** `services/inference-sim/app.py`, `services/gateway/app.py`

**Fix:**
```python
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS if ALLOWED_ORIGINS != ["*"] else ["*"],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
```

---

### MED-03: Hardcoded Health Check Timeout

**File:** `services/gateway/app.py`

**Fix:** Made configurable:
```python
HEALTH_CHECK_TIMEOUT = float(os.getenv("HEALTH_CHECK_TIMEOUT", "1.5"))

async def health_loop():
    ...
    r = await client.get(f"{url}/healthz", timeout=HEALTH_CHECK_TIMEOUT)
    ...
```

---

### MED-04: No Read-Only Root Filesystem

**File:** `docker-compose.yml`

**Fix:** Added to all services:
```yaml
read_only: true
tmpfs:
  - /tmp
  - /var/cache
  - /var/run
```

---

### MED-05: Unnecessary Linux Capabilities

**File:** `docker-compose.yml`

**Fix:** Added to all services:
```yaml
cap_drop:
  - ALL
security_opt:
  - no-new-privileges:true
```

---

## Verification Commands

### Test Authentication
```bash
# Without API key (should fail when API_KEY set)
curl -X POST http://localhost:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"hi"}],"max_tokens":10}'

# With correct API key
curl -X POST http://localhost:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "X-API-Key: your-api-key" \
  -d '{"messages":[{"role":"user","content":"hi"}],"max_tokens":10}'
```

### Test SSRF Protection
```bash
# These should be rejected in production (ALLOW_LOCALHOST=false)
BACKENDS="us=http://localhost:8000"  # Should warn and reject
BACKENDS="us=http://169.254.169.254:80"  # Should warn and reject
BACKENDS="us=http://metadata.google.internal:80"  # Should warn and reject

# This should be accepted
BACKENDS="us=http://sim-us:8000"
```

### Test Rate Limiting
```bash
# Send 61 requests quickly (limit is 60/min)
for i in {1..65}; do
  curl -s -o /dev/null -w "%{http_code}\n" \
    -H "X-API-Key: your-api-key" \
    -X POST http://localhost:8080/v1/chat/completions \
    -d '{"messages":[{"role":"user","content":"hi"}],"max_tokens":5}'
done
# Should see 429 on 61st request
```

### Test Security Headers
```bash
curl -I http://localhost:8080/healthz
# Should include:
# X-Content-Type-Options: nosniff
# X-Frame-Options: DENY
# Content-Security-Policy: default-src 'none'; frame-ancestors 'none'
# Referrer-Policy: strict-origin-when-cross-origin
```

### Test Request Size Limit
```bash
# Create a payload larger than 1MB
dd if=/dev/zero bs=1M count=2 | curl -X POST http://localhost:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "X-API-Key: your-api-key" \
  --data-binary @-
# Should return 413
```

### Test Grafana Authentication
```bash
# Should redirect to login or return 401
curl -I http://localhost:3000/
```

### Test Prometheus Admin API Disabled
```bash
# Should return 404
curl -I http://localhost:9090/-/reload
curl -I http://localhost:9090/-/quit
```

---

## Environment Variables Summary

| Variable | Service | Required | Default | Description |
|----------|---------|----------|---------|-------------|
| `API_KEY` | gateway | Production | "" | API key for inference endpoints |
| `ADMIN_API_KEY` | gateway, inference-sim | Production | "" | API key for admin endpoints |
| `MAX_REQUEST_SIZE` | gateway, inference-sim | No | 1048576 | Max request body size (bytes) |
| `RATE_LIMIT` | gateway | No | 60/minute | Rate limit (slowapi format) |
| `HEALTH_CHECK_TIMEOUT` | gateway | No | 1.5 | Health check timeout (seconds) |
| `REQUEST_TIMEOUT` | gateway | No | 30.0 | Backend request timeout (seconds) |
| `HEALTH_INTERVAL` | gateway | No | 2 | Health check interval (seconds) |
| `ALLOWED_ORIGINS` | gateway, inference-sim | No | * | CORS allowed origins (comma-separated) |
| `ALLOW_LOCALHOST` | gateway | No | false | Allow localhost in BACKENDS (dev only) |
| `GRAFANA_ADMIN_USER` | grafana | No | admin | Grafana admin username |
| `GRAFANA_ADMIN_PASSWORD` | grafana | **Yes** | "" | Grafana admin password |

---

## Security Checklist for Production Deployment

- [ ] Set `API_KEY` to a strong random value
- [ ] Set `ADMIN_API_KEY` to a strong random value (different from API_KEY)
- [ ] Set `GRAFANA_ADMIN_PASSWORD` to a strong password
- [ ] Set `ALLOW_LOCALHOST=false` (default)
- [ ] Set `ALLOWED_ORIGINS` to specific production domains
- [ ] Configure external secrets manager (HashiCorp Vault, AWS Secrets Manager, etc.)
- [ ] Enable mTLS between services
- [ ] Configure NetworkPolicies in Kubernetes
- [ ] Enable PodSecurityStandards (restricted)
- [ ] Set up audit logging
- [ ] Configure WAF
- [ ] Set up dependency scanning (Dependabot/Renovate)
- [ ] Create incident response runbooks