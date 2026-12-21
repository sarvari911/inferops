import os, sys, time, httpx, subprocess

os.environ['ALLOW_LOCALHOST'] = 'true'

# Start simulators
procs = []
procs.append(subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app:app', '--port', '9001', '--log-level', 'warning'], cwd='services/inference-sim', env={**os.environ, 'REGION': 'us', 'TTFT_MS': '50'}))
procs.append(subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app:app', '--port', '9002', '--log-level', 'warning'], cwd='services/inference-sim', env={**os.environ, 'REGION': 'in', 'TTFT_MS': '120'}))
procs.append(subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app:app', '--port', '9000', '--log-level', 'warning'], cwd='services/gateway', env={**os.environ, 'BACKENDS': 'us=http://localhost:9001,in=http://localhost:9002', 'HEALTH_INTERVAL': '0.5', 'API_KEY': ''}))

try:
    time.sleep(3)
    
    # Check health
    for port in [9001, 9002, 9000]:
        try:
            r = httpx.get(f'http://localhost:{port}/healthz', timeout=2)
            print(f'Port {port} healthz:', r.status_code, r.json())
        except Exception as e:
            print(f'Port {port} healthz error:', e)
    
    body = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5}
    
    # Warm-up
    for i in range(2):
        try:
            r = httpx.post('http://localhost:9000/v1/chat/completions', json=body, timeout=10)
            print(f'Warmup {i}: status={r.status_code}, served-by={r.headers.get("x-served-by")}')
        except Exception as e:
            print(f'Warmup {i} error:', e)
    
    # Test requests
    served = set()
    for i in range(5):
        try:
            r = httpx.post('http://localhost:9000/v1/chat/completions', json=body, timeout=10)
            served_by = r.headers.get('x-served-by')
            print(f'Request {i}: status={r.status_code}, served-by={served_by}')
            served.add(served_by)
        except Exception as e:
            print(f'Request {i} error:', e)
    
    print('Served by:', served)
    
finally:
    for p in procs:
        p.terminate()