"""End-to-end smoke test: starts 2 sims + gateway locally, kills a region, asserts failover."""
import os, subprocess, sys, time, httpx

# Get the project root directory (parent of tests directory)
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def start(app_dir, port, env):
    return subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(port), "--log-level", "warning"],
                            cwd=os.path.join(PROJECT_ROOT, app_dir), env={**os.environ, **env})

procs = [start("services/inference-sim", 9001, {"REGION": "us", "TTFT_MS": "50"}),
         start("services/inference-sim", 9002, {"REGION": "in", "TTFT_MS": "120"}),
         start("services/gateway", 9000, {"BACKENDS": "us=http://localhost:9001,in=http://localhost:9002", "HEALTH_INTERVAL": "0.5", "ALLOW_LOCALHOST": "true"})]
try:
    time.sleep(3)
    body = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5}
    for _ in range(2): httpx.post("http://localhost:9000/v1/chat/completions", json=body)  # warm-up: gateway samples each region once
    served = {httpx.post("http://localhost:9000/v1/chat/completions", json=body).headers["x-served-by"] for _ in range(5)}
    print("healthy routing ->", served); assert served == {"us"}  # lowest-latency region wins
    httpx.post("http://localhost:9001/admin/fault", json={"down": True})
    r = httpx.post("http://localhost:9000/v1/chat/completions", json=body)
    print("after killing us ->", r.status_code, r.headers["x-served-by"]); assert r.status_code == 200 and r.headers["x-served-by"] == "in"
    httpx.post("http://localhost:9002/admin/fault", json={"down": True}); time.sleep(1)
    r = httpx.post("http://localhost:9000/v1/chat/completions", json=body)
    print("all down ->", r.status_code); assert r.status_code == 503
    m = httpx.get("http://localhost:9000/metrics").text
    assert "gateway_failovers_total" in m
    print("SMOKE TEST PASSED")
finally:
    for p in procs: p.terminate()
