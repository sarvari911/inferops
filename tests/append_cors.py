with open(r'C:\Users\sarva\inferops\inferops\tests\security_test.py', 'a') as f:
    f.write("""

class TestGrafanaAuthentication:
    \"\"\"Test Grafana authentication.\"\"\"

    def test_grafana_requires_authentication(self, client):
        \"\"\"Test Grafana requires authentication (anonymous access disabled).\"\"\"
        r = client.get("http://localhost:3000/", follow_redirects=True)
        assert r.status_code in (200, 401)
        if r.status_code == 200:
            assert "login" in r.text.lower() or "sign in" in r.text.lower()


class TestPrometheusAdminAPIDisabled:
    \"\"\"Test Prometheus admin API is disabled.\"\"\"

    def test_prometheus_admin_api_disabled(self, client):
        \"\"\"Test Prometheus admin endpoints return 404.\"\"\"
        r = client.get("http://localhost:9090/-/reload")
        assert r.status_code == 404, f"Expected 404 for /-/reload, got {r.status_code}"

        r = client.get("http://localhost:9090/-/quit")
        assert r.status_code == 404, f"Expected 404 for /-/quit, got {r.status_code}"


class TestSecretsNotHardcoded:
    \"\"\"Verify secrets are not hardcoded in source code.\"\"\"

    def test_no_hardcoded_secrets_in_gateway(self):
        \"\"\"Verify no hardcoded secrets in gateway source.\"\"\"
        with open("services/gateway/app.py", "r") as f:
            content = f.read()
        assert 'os.getenv("API_KEY"' in content
        assert 'os.getenv("ADMIN_API_KEY"' in content
        assert 'API_KEY = "sk-' not in content
        assert 'ADMIN_API_KEY = "sk-' not in content

    def test_no_hardcoded_secrets_in_sim(self):
        \"\"\"Verify no hardcoded secrets in inference-sim source.\"\"\"
        with open("services/inference-sim/app.py", "r") as f:
            content = f.read()
        assert 'os.getenv("ADMIN_API_KEY"' in content
        assert 'ADMIN_API_KEY = "sk-" not in content


class TestContainerSecurity:
    \"\"\"Verify container security configurations.\"\"\"

    def test_dockerfile_uses_non_root_user(self):
        \"\"\"Verify Dockerfiles use non-root user.\"\"\"
        for dockerfile in ["services/gateway/Dockerfile", "services/inference-sim/Dockerfile"]:
            with open(dockerfile, "r") as f:
                content = f.read()
            assert "USER 10001" in content or "useradd" in content


class TestMultiRegionRouting:
    \"\"\"Test multi-region routing and failover behavior.\"\"\"

    def test_healthy_routing_prefers_lowest_latency(self, client):
        \"\"\"Test that healthy routing prefers lowest latency region (us).\"\"\"
        served = set()
        for _ in range(10):
            r = client.post(
                f"{BASE_URL}/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5},
                headers={"X-API-Key": API_KEY}
            )
            assert r.status_code == 200
            served.add(r.headers.get("x-served-by"))
        assert "us" in served

    def test_failover_on_region_failure(self, client):
        \"\"\"Test failover when us region fails.\"\"\"
        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"down": True},
            headers={"X-Admin-Key": ADMIN_KEY}
        )
        assert r.status_code == 200
        time.sleep(1)

        served = set()
        for _ in range(5):
            r = client.post(
                f"{BASE_URL}/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5},
                headers={"X-API-Key": API_KEY}
            )
            assert r.status_code == 200
            served.add(r.headers.get("x-served-by"))
        assert served == {"in"}

        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"down": False},
            headers={"X-Admin-Key": ADMIN_KEY}
        )
        assert r.status_code == 200
        time.sleep(1)

    def test_all_regions_down_returns_503(self, client):
        \"\"\"Test 503 when all regions are down.\"\"\"
        for url in [SIM_US_URL, SIM_IN_URL]:
            client.post(
                f"{url}/admin/fault",
                json={"down": True},
                headers={"X-Admin-Key": ADMIN_KEY}
            )
        time.sleep(1)

        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5},
            headers={"X-API-Key": API_KEY}
        )
        assert r.status_code == 503
        assert "all regions unavailable" in r.text

        for url in [SIM_US_URL, SIM_IN_URL]:
            client.post(
                f"{url}/admin/fault",
                json={"down": False},
                headers={"X-Admin-Key": ADMIN_KEY}
            )


if __name__ == "__main__":
    import subprocess
    sys.exit(subprocess.call([sys.executable, "-m", "pytest", __file__, "-v"]))
""")
print("Appended remaining tests")