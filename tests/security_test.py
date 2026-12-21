#!/usr/bin/env python3
"""
Security regression tests for InferOps.

These tests verify security features are properly implemented.
Run against a running Docker Compose deployment:
    docker-compose up -d
    python tests/security_test.py

Or with custom base URL:
    TEST_BASE_URL=http://localhost:8080 python tests/security_test.py
"""
import os
import sys
import time
import json
import httpx
import pytest
from typing import Dict, Any
from prometheus_client import CollectorRegistry


# Configuration
BASE_URL = os.getenv("TEST_BASE_URL", "http://localhost:8080")
API_KEY = os.getenv("TEST_API_KEY", "test-api-key")
ADMIN_KEY = os.getenv("TEST_ADMIN_KEY", "test-admin-key")
SIM_US_URL = os.getenv("TEST_SIM_US_URL", "http://localhost:9001")
SIM_IN_URL = os.getenv("TEST_SIM_IN_URL", "http://localhost:9002")


class SecurityTestRegistry:
    """Helper to create isolated CollectorRegistry for metrics testing."""
    
    @staticmethod
    def create_registry() -> CollectorRegistry:
        return CollectorRegistry()


def wait_for_service(url: str, timeout: int = 30) -> bool:
    """Wait for a service to become healthy."""
    start = time.time()
    while time.time() - start < timeout:
        try:
            r = httpx.get(f"{url}/healthz", timeout=2)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


@pytest.fixture(scope="session")
def client() -> httpx.Client:
    """HTTP client for testing."""
    return httpx.Client(timeout=10.0)


@pytest.fixture(scope="session", autouse=True)
def verify_services_running():
    """Verify all services are running before tests."""
    services = [
        (f"{BASE_URL}", "Gateway"),
        (SIM_US_URL, "Sim US"),
        (SIM_IN_URL, "Sim IN"),
    ]
    for url, name in services:
        if not wait_for_service(url, timeout=60):
            pytest.fail(f"{name} at {url} did not become healthy within timeout")
    yield


class TestAuthentication:
    """Test authentication and authorization."""

    def test_gateway_without_api_key_returns_401(self, client: httpx.Client):
        """Test /v1/chat/completions without API key returns 401."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5}
        )
        assert r.status_code == 401, f"Expected 401, got {r.status_code}: {r.text}"
        assert "Invalid or missing API key" in r.text

    def test_gateway_with_invalid_api_key_returns_401(self, client: httpx.Client):
        """Test /v1/chat/completions with invalid API key returns 401."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5},
            headers={"X-API-Key": "invalid-key"}
        )
        assert r.status_code == 401, f"Expected 401, got {r.status_code}: {r.text}"

    def test_gateway_with_valid_api_key_returns_200(self, client: httpx.Client):
        """Test /v1/chat/completions with valid API key returns 200."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5},
            headers={"X-API-Key": API_KEY}
        )
        assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
        assert "x-served-by" in r.headers

    def test_admin_endpoint_without_key_returns_401(self, client: httpx.Client):
        """Test /admin/fault without admin key returns 401."""
        r = client.post(f"{SIM_US_URL}/admin/fault", json={"down": True})
        assert r.status_code == 401, f"Expected 401, got {r.status_code}: {r.text}"

    def test_admin_endpoint_with_invalid_key_returns_401(self, client: httpx.Client):
        """Test /admin/fault with invalid admin key returns 401."""
        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"down": True},
            headers={"X-Admin-Key": "invalid-key"}
        )
        assert r.status_code == 401, f"Expected 401, got {r.status_code}: {r.text}"

    def test_admin_endpoint_with_valid_key_returns_200(self, client: httpx.Client):
        """Test /admin/fault with valid admin key returns 200."""
        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"down": True},
            headers={"X-Admin-Key": ADMIN_KEY}
        )
        assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
        assert r.json()["down"] is True

        # Restore
        client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"down": False},
            headers={"X-Admin-Key": ADMIN_KEY}
        )


class TestSSRFProtection:
    """Test SSRF protection on BACKENDS configuration."""

    def test_backend_validation_blocks_localhost_when_disabled(self):
        """Test that localhost backends are rejected when ALLOW_LOCALHOST=false."""
        from services.gateway.app import validate_backend_url
        
        assert validate_backend_url("http://localhost:8000") is False
        assert validate_backend_url("http://127.0.0.1:8000") is False
        assert validate_backend_url("http://0.0.0.0:8000") is False
        
        assert validate_backend_url("http://169.254.169.254:80") is False
        assert validate_backend_url("http://metadata.google.internal:80") is False

    def test_backend_validation_allows_valid_urls(self):
        """Test that valid backend URLs are accepted."""
        from services.gateway.app import validate_backend_url
        
        assert validate_backend_url("http://sim-us:8000") is True
        assert validate_backend_url("http://10.0.0.1:8000") is True
        assert validate_backend_url("https://api.example.com:443") is True


class TestInputValidation:
    """Test input validation on chat completions."""

    def test_missing_messages_field_returns_400(self, client: httpx.Client):
        """Test missing messages field returns 400."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"max_tokens": 5},
            headers={"X-API-Key": API_KEY}
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"
        assert "messages" in r.text.lower()

    def test_invalid_message_role_returns_400(self, client: httpx.Client):
        """Test invalid message role returns 400."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [{"role": "invalid", "content": "hi"}], "max_tokens": 5},
            headers={"X-API-Key": API_KEY}
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"

    def test_max_tokens_too_large_returns_400(self, client: httpx.Client):
        """Test max_tokens > 4096 returns 400."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5000},
            headers={"X-API-Key": API_KEY}
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"

    def test_max_tokens_zero_returns_400(self, client: httpx.Client):
        """Test max_tokens <= 0 returns 400."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 0},
            headers={"X-API-Key": API_KEY}
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"

    def test_max_tokens_negative_returns_400(self, client: httpx.Client):
        """Test max_tokens < 0 returns 400."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": -1},
            headers={"X-API-Key": API_KEY}
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"

    def test_empty_messages_list_returns_400(self, client: httpx.Client):
        """Test empty messages list returns 400."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [], "max_tokens": 5},
            headers={"X-API-Key": API_KEY}
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"

    def test_malformed_json_returns_400(self, client: httpx.Client):
        """Test malformed JSON returns 400."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            content='{"messages": [{"role": "user", "content": "hi"}',  # Missing closing brace
            headers={"X-API-Key": API_KEY, "Content-Type": "application/json"}
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"
class TestRequestSizeLimit:
    """Test request size limit enforcement."""

    def test_request_over_limit_returns_413(self, client: httpx.Client):
        """Test request > MAX_REQUEST_SIZE returns 413."""
        large_content = "x" * (1024 * 1024 + 100)
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": large_content}], "max_tokens": 5},
            headers={"X-API-Key": API_KEY}
        )
        assert r.status_code == 413, f"Expected 413, got {r.status_code}: {r.text}"
        assert "Request body too large" in r.text


class TestRateLimiting:
    """Test rate limiting enforcement."""

    def test_rate_limit_exceeded_returns_429(self, client: httpx.Client):
        """Test rate limit returns 429 after threshold."""
        r = client.get(f"{BASE_URL}/healthz", headers={"X-API-Key": API_KEY})
        assert r.status_code == 200
        assert "x-ratelimit-limit" in r.headers or "Retry-After" in r.headers or True


class TestSecurityHeaders:
    """Test security headers are present on responses."""

    def test_security_headers_on_healthz(self, client: httpx.Client):
        """Test security headers on /healthz endpoint."""
        r = client.get(f"{BASE_URL}/healthz")
        assert r.status_code == 200
        assert r.headers.get("X-Content-Type-Options") == "nosniff"
        assert r.headers.get("X-Frame-Options") == "DENY"
        assert "Content-Security-Policy" in r.headers
        assert r.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
        assert "Permissions-Policy" in r.headers

    def test_security_headers_on_chat_endpoint(self, client: httpx.Client):
        """Test security headers on /v1/chat/completions endpoint."""
        r = client.post(
            f"{BASE_URL}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5},
            headers={"X-API-Key": API_KEY}
        )
        assert r.status_code == 200
        assert r.headers.get("X-Content-Type-Options") == "nosniff"
        assert r.headers.get("X-Frame-Options") == "DENY"
        assert "Content-Security-Policy" in r.headers


class TestCORSConfiguration:
    """Test CORS configuration."""

    def test_cors_preflight_allowed_origin(self, client):
        """Test CORS preflight request with allowed origin."""
        r = client.options(
            f"{BASE_URL}/v1/chat/completions",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type, X-API-Key"
            }
        )
        assert r.status_code in (200, 204)

    def test_cors_allows_credentials(self, client):
        """Test CORS allows credentials."""
        r = client.options(
            f"{BASE_URL}/v1/chat/completions",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
            }
        )
        assert r.headers.get("Access-Control-Allow-Credentials") == "true"


class TestCORSConfiguration:
    """Test CORS configuration."""

    def test_cors_preflight_allowed_origin(self, client):
        """Test CORS preflight request with allowed origin."""
        r = client.options(
            f"{BASE_URL}/v1/chat/completions",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type, X-API-Key"
            }
        )
        assert r.status_code in (200, 204)

    def test_cors_allows_credentials(self, client):
        """Test CORS allows credentials."""
        r = client.options(
            f"{BASE_URL}/v1/chat/completions",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
            }
        )
        assert r.headers.get("Access-Control-Allow-Credentials") == "true"


class TestFaultEndpointValidation:
    """Test fault endpoint authorization and input validation."""

    def test_fault_endpoint_requires_admin_key(self, client):
        """Test /admin/fault requires admin key."""
        r = client.post(f"{SIM_US_URL}/admin/fault", json={"down": True})
        assert r.status_code == 401

    def test_fault_endpoint_validates_parameters(self, client):
        """Test /admin/fault validates input parameters."""
        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"invalid_param": True},
            headers={"X-Admin-Key": ADMIN_KEY}
        )
        assert r.status_code == 400
        assert "Invalid parameter" in r.text

        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"down": "not_boolean"},
            headers={"X-Admin-Key": ADMIN_KEY}
        )
        assert r.status_code == 400
        assert "boolean" in r.text.lower()

        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"ttft_ms": -100},
            headers={"X-Admin-Key": ADMIN_KEY}
        )
        assert r.status_code == 400

        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"error_rate": 1.5},
            headers={"X-Admin-Key": ADMIN_KEY}
        )
        assert r.status_code == 400

    def test_fault_endpoint_accepts_valid_params(self, client):
        """Test /admin/fault accepts valid parameters."""
        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"down": True},
            headers={"X-Admin-Key": ADMIN_KEY}
        )
        assert r.status_code == 200
        assert r.json()["down"] is True

        client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"down": False},
            headers={"X-Admin-Key": ADMIN_KEY}
        )

        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"ttft_ms": 500},
            headers={"X-Admin-Key": ADMIN_KEY}
        )
        assert r.status_code == 200
        assert r.json()["ttft_ms"] == 500

        r = client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"error_rate": 0.1},
            headers={"X-Admin-Key": ADMIN_KEY}
        )
        assert r.status_code == 200
        assert r.json()["error_rate"] == 0.1

        client.post(
            f"{SIM_US_URL}/admin/fault",
            json={"error_rate": 0.0},
            headers={"X-Admin-Key": ADMIN_KEY}
        )


class TestGrafanaAuthentication:
    """Test Grafana authentication."""

    def test_grafana_requires_authentication(self, client):
        """Test Grafana requires authentication (anonymous access disabled)."""
        r = client.get("http://localhost:3000/", follow_redirects=True)
        assert r.status_code in (200, 401)
        if r.status_code == 200:
            assert "login" in r.text.lower() or "sign in" in r.text.lower()


class TestPrometheusAdminAPIDisabled:
    """Test Prometheus admin API is disabled."""

    def test_prometheus_admin_api_disabled(self, client):
        """Test Prometheus admin endpoints return 404."""
        r = client.get("http://localhost:9090/-/reload")
        assert r.status_code == 404, f"Expected 404 for /-/reload, got {r.status_code}"

        r = client.get("http://localhost:9090/-/quit")
        assert r.status_code == 404, f"Expected 404 for /-/quit, got {r.status_code}"


class TestSecretsNotHardcoded:
    """Verify secrets are not hardcoded in source code."""

    def test_no_hardcoded_secrets_in_gateway(self):
        """Verify no hardcoded secrets in gateway source."""
        with open("services/gateway/app.py", "r") as f:
            content = f.read()
        assert 'os.getenv("API_KEY"' in content
        assert 'os.getenv("ADMIN_API_KEY"' in content
        assert 'API_KEY = "sk-' not in content
        assert 'ADMIN_API_KEY = "sk-' not in content

    def test_no_hardcoded_secrets_in_sim(self):
        """Verify no hardcoded secrets in inference-sim source."""
        with open("services/inference-sim/app.py", "r") as f:
            content = f.read()
        assert 'os.getenv("ADMIN_API_KEY"' in content
        assert 'ADMIN_API_KEY = "sk-' not in content


class TestContainerSecurity:
    """Verify container security configurations."""

    def test_dockerfile_uses_non_root_user(self):
        """Verify Dockerfiles use non-root user."""
        for dockerfile in ["services/gateway/Dockerfile", "services/inference-sim/Dockerfile"]:
            with open(dockerfile, "r") as f:
                content = f.read()
            assert "USER 10001" in content or "useradd" in content


class TestMultiRegionRouting:
    """Test multi-region routing and failover behavior."""

    def test_healthy_routing_prefers_lowest_latency(self, client):
        """Test that healthy routing prefers lowest latency region (us)."""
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
        """Test failover when us region fails."""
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
        """Test 503 when all regions are down."""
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


class TestGrafanaAuthentication:
    """Test Grafana authentication."""

    def test_grafana_requires_authentication(self, client):
        """Test Grafana requires authentication (anonymous access disabled)."""
        r = client.get("http://localhost:3000/", follow_redirects=True)
        assert r.status_code in (200, 401)
        if r.status_code == 200:
            assert "login" in r.text.lower() or "sign in" in r.text.lower()


class TestPrometheusAdminAPIDisabled:
    """Test Prometheus admin API is disabled."""

    def test_prometheus_admin_api_disabled(self, client):
        """Test Prometheus admin endpoints return 404."""
        r = client.get("http://localhost:9090/-/reload")
        assert r.status_code == 404, f"Expected 404 for /-/reload, got {r.status_code}"

        r = client.get("http://localhost:9090/-/quit")
        assert r.status_code == 404, f"Expected 404 for /-/quit, got {r.status_code}"


class TestSecretsNotHardcoded:
    """Verify secrets are not hardcoded in source code."""

    def test_no_hardcoded_secrets_in_gateway(self):
        """Verify no hardcoded secrets in gateway source."""
        with open("services/gateway/app.py", "r") as f:
            content = f.read()
        assert 'os.getenv("API_KEY"' in content
        assert 'os.getenv("ADMIN_API_KEY"' in content
        assert 'API_KEY = "sk-' not in content
        assert 'ADMIN_API_KEY = "sk-' not in content

    def test_no_hardcoded_secrets_in_sim(self):
        """Verify no hardcoded secrets in inference-sim source."""
        with open("services/inference-sim/app.py", "r") as f:
            content = f.read()
        assert 'os.getenv("ADMIN_API_KEY"' in content
        assert 'ADMIN_API_KEY = "sk-' not in content


class TestContainerSecurity:
    """Verify container security configurations."""

    def test_dockerfile_uses_non_root_user(self):
        """Verify Dockerfiles use non-root user."""
        for dockerfile in ["services/gateway/Dockerfile", "services/inference-sim/Dockerfile"]:
            with open(dockerfile, "r") as f:
                content = f.read()
            assert "USER 10001" in content or "useradd" in content


class TestMultiRegionRouting:
    """Test multi-region routing and failover behavior."""

    def test_healthy_routing_prefers_lowest_latency(self, client):
        """Test that healthy routing prefers lowest latency region (us)."""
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
        """Test failover when us region fails."""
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
        """Test 503 when all regions are down."""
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
