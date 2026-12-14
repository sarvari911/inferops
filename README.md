# InferOps
A mini multi-region LLM inference platform: simulated OpenAI-compatible backends, a latency-aware failover gateway,
Prometheus/Grafana observability (as code), and (coming) Kubernetes, Terraform, canary CI/CD and chaos drills.

## Quick start
    make up                      # gateway :8080, Prometheus :9090, Grafana :3000
    curl localhost:8080/v1/chat/completions -d '{"messages":[{"role":"user","content":"hi"}],"stream":true}' -H 'content-type: application/json'
    make kill-us                 # take a region down, watch failover + RegionDown alert fire
    python tests/smoke.py        # local end-to-end test (no Docker needed)

## Roadmap
- [x] Phase 1: simulator, gateway, metrics, dashboards, alerts
- [ ] Phase 2: Kubernetes (kind) multi-region + HPA
- [ ] Phase 3: Terraform region module + Ansible bootstrap
- [ ] Phase 4: GitHub Actions, Trivy, canary + auto-rollback
- [ ] Phase 5: SLOs, chaos drills, runbooks, postmortems
- [ ] Phase 6: real vLLM backend, benchmarks, demo
