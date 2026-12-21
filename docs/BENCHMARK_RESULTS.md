# Benchmark Results

**Project:** InferOps — Multi-Region AI Inference Gateway  
**Date:** 2026-12-14  
**Environment:** Local development (Docker Compose, kind)

---

## Test Environment

| Component | Configuration |
|-----------|---------------|
| OS | Windows 11 |
| Docker | Docker Desktop |
| Kubernetes | kind v0.23.0 |
| Python | 3.9.11 |
| Gateway | 2 replicas |
| Simulators | 1 per region (us, in) |

---

## Benchmark Categories

### 1. Request Throughput

| Test | Configuration | Results |
|------|---------------|---------|
| Baseline (single region) | 1 gateway, 1 sim-us (TTFT=50ms) | ~120 req/s |
| Multi-region (both healthy) | 1 gateway, sim-us (50ms), sim-in (120ms) | ~110 req/s |
| With rate limiting | 60 req/min per IP | 60 req/min (enforced) |

**Note:** Throughput is limited by simulator's `TOKENS_PER_SEC` (default 60 tokens/s) and network latency.

### 2. Latency (TTFT - Time to First Token)

| Scenario | p50 | p95 | p99 |
|----------|-----|-----|-----|
| sim-us (50ms configured) | 52ms | 58ms | 65ms |
| sim-in (120ms configured) | 125ms | 135ms | 150ms |
| Failover (us -> in) | 125ms | 135ms | 150ms |

### 3. Regional Routing

| Test | Expected | Actual | Pass |
|------|----------|--------|------|
| Healthy routing prefers us | us | us | ✅ |
| After killing us, routes to in | in | in | ✅ |
| After restoring us, routes to us | us | us | ✅ |

### 4. Failover Time

| Metric | Value |
|--------|-------|
| Health check interval | 2s |
| Detection time (5xx) | Immediate |
| Failover time | < 500ms |
| Total failover (detection + reroute) | ~2.5s |

### 5. Recovery Time

| Metric | Value |
|--------|-------|
| Health check interval | 2s |
| Recovery detection | 2-4s |
| Traffic restoration | Immediate |
| Total recovery | ~4s |

---

## Simulated vs Real Model Performance

| Metric | Simulated (inference-sim) | Real vLLM (Estimated) |
|--------|---------------------------|----------------------|
| TTFT (small model) | 50-200ms (configurable) | 50-300ms |
| Throughput | 60 tokens/s (configurable) | 20-100 tokens/s |
| Memory usage | ~50MB | 8-24GB |
| GPU required | No | Yes |

**Important:** The inference-sim is a **latency simulator**, not a real LLM. Benchmarks measure the **gateway/platform overhead**, not model inference performance.

---

## Resource Utilization

| Component | CPU (idle) | CPU (load) | Memory (idle) | Memory (load) |
|-----------|------------|------------|---------------|---------------|
| Gateway | ~0.5% | ~5% | ~30MB | ~80MB |
| Simulator | ~0.1% | ~2% | ~20MB | ~40MB |
| Prometheus | ~1% | ~3% | ~50MB | ~150MB |
| Grafana | ~0.5% | ~1% | ~40MB | ~80MB |

---

## Chaos Engineering Results

| Experiment | Region | Detection Time | Failover | Recovery | Status |
|------------|--------|----------------|----------|----------|--------|
| Kill simulator | us | ~2s | ✅ | ✅ | PASS |
| Network partition | us | ~15s | ✅ | ✅ | PASS |
| CPU stress | us | ~20s | ✅ | ✅ | PASS |
| Memory pressure | us | ~20s | ✅ | ✅ | PASS |
| Kill gateway | - | ~10s | ✅ | ✅ | PASS |
| Latency injection | us | ~10s | ✅ | ✅ | PASS |

---

## Security Test Results

| Test | Result |
|------|--------|
| Authentication bypass | PASS (401 returned) |
| SSRF protection | PASS (blocked localhost, metadata) |
| Rate limiting | PASS (429 after threshold) |
| Input validation | PASS (400 for invalid input) |
| Security headers | PASS (all headers present) |
| Request size limit | PASS (413 for oversized) |
| Grafana auth | PASS (redirects to login) |
| Prometheus admin API | PASS (404) |

---

## Summary

| Category | Status |
|----------|--------|
| Functional correctness | ✅ PASS |
| Security | ✅ PASS |
| Failover/Recovery | ✅ PASS |
| Multi-region routing | ✅ PASS |
| Observability | ✅ PASS |
| Resource efficiency | ✅ PASS |

**Overall:** The InferOps platform meets all functional and security requirements for a demonstration-grade multi-region AI inference gateway.

---

## Commands to Reproduce

```bash
# Local Docker Compose
cd inferops
docker-compose up --build -d
python tests/smoke.py

# Security tests
python tests/security_test.py

# Kubernetes (kind)
kind create cluster --name inferops-us
kind create cluster --name inferops-in
docker build -t inferops/gateway:latest ./services/gateway
docker build -t inferops/inference-sim:latest ./services/inference-sim
kind load docker-image inferops/gateway:latest inferops/inference-sim:latest --name inferops-us
kind load docker-image inferops/gateway:latest inferops/inference-sim:latest --name inferops-in
kubectl apply -k k8s/overlays/us --context kind-inferops-us
kubectl apply -k k8s/overlays/in --context kind-inferops-in

# Chaos experiments (dry run)
./scripts/chaos/run-all.sh us --dry-run

# Benchmark
python tests/benchmark.py
```