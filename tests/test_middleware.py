"""Tests for FastAPI application and RateLimitMiddleware."""

import os
import time

import pytest
from fastapi.testclient import TestClient

from ratefortress.api.main import create_app
from ratefortress.storage.redis_client import get_redis_client


@pytest.fixture(scope="module")
def client():
    if os.getenv("USE_FAKE_REDIS", "").lower() in ("0", "false", "no"):
        get_redis_client(db=0, fallback_to_fake=False).flushdb()
    with TestClient(create_app()) as tc:
        yield tc


def test_root_and_headers_present(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["service"] == "RateFortress"

    # Check rate limit headers exist on standard 200 OK responses
    assert "X-RateLimit-Limit" in response.headers
    assert "X-RateLimit-Remaining" in response.headers
    assert "Retry-After" not in response.headers  # RFC 6585/7231: Retry-After absent on 200 OK
    assert "X-RateLimit-Tier" in response.headers
    assert response.headers["X-RateLimit-Tier"] == "anonymous"


def test_endpoint_rate_limiting_triggers_429(client):
    # /api/expensive-endpoint has limit=5
    # Anonymous client: 5 requests allowed, 6th must receive HTTP 429
    headers = {"X-Forwarded-For": "192.168.1.100"}

    for _ in range(5):
        resp = client.get("/api/expensive-endpoint", headers=headers)
        assert resp.status_code == 200

    blocked_resp = client.get("/api/expensive-endpoint", headers=headers)
    assert blocked_resp.status_code == 429
    assert blocked_resp.headers["X-RateLimit-Remaining"] == "0"
    assert int(blocked_resp.headers["Retry-After"]) >= 1
    assert "error" in blocked_resp.json()
    assert blocked_resp.json()["error"] == "rate limit exceeded"


def test_paid_api_key_multiplier(client):
    # Free tier key has 1x multiplier (5 requests for expensive endpoint)
    # Paid tier key has 10x multiplier (50 requests for expensive endpoint)
    free_headers = {"X-API-Key": "key_free_abc"}
    paid_headers = {"X-API-Key": "key_paid_xyz"}

    # Free tier user gets limit of 5
    free_resp = client.get("/api/expensive-endpoint", headers=free_headers)
    assert free_resp.status_code == 200
    assert free_resp.headers["X-RateLimit-Tier"] == "free"
    assert int(free_resp.headers["X-RateLimit-Limit"]) == 5

    # Paid user can execute 10 requests without being blocked.
    # Alternate brief delays keep timing jitter > BehavioralShield's CV=0.05 bot threshold on fast CI runners.
    for idx in range(10):
        if idx % 2 == 0:
            time.sleep(0.03)
        resp = client.get("/api/expensive-endpoint", headers=paid_headers)
        assert resp.status_code == 200
        assert resp.headers["X-RateLimit-Tier"] == "paid"
        assert int(resp.headers["X-RateLimit-Limit"]) == 50  # 5 * 10


def test_endpoints_enforce_independently(client):
    headers = {"X-Forwarded-For": "10.0.0.99"}

    # Exceed limit on expensive endpoint (limit=5)
    for _ in range(5):
        assert client.get("/api/expensive-endpoint", headers=headers).status_code == 200
    assert client.get("/api/expensive-endpoint", headers=headers).status_code == 429

    # Another endpoint (/api/test, limit=10) should still be accessible for the same user!
    test_resp = client.get("/api/test", headers=headers)
    assert test_resp.status_code == 200
