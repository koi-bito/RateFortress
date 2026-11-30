"""Unit and concurrency tests for the Behavioral Anomaly Shield (Day 104)."""

import random
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ratefortress.middleware.behavioral_shield import BehavioralShield
from ratefortress.middleware.config import EndpointRule
from ratefortress.middleware.key_manager import APIKeyManager
from ratefortress.middleware.rate_limit_middleware import RateLimitMiddleware


def test_rigid_script_timing_flagged_as_suspicious():
    """Validates that near-zero timing variance (CV < 0.05) triggers suspicious/bot classification."""
    shield = BehavioralShield()
    client_id = "bot_script_client"

    base_time = 1000.0
    score, classification = 0, "normal"
    for i in range(10):
        t = base_time + (i * 0.050)
        score, classification = shield.calculate_risk_score(client_id, timestamp=t)

    assert score >= 50
    assert classification in ("suspicious", "bot")


def test_human_jitter_traffic_classified_as_normal():
    """Validates that natural jittered timing variance retains normal classification."""
    shield = BehavioralShield()
    client_id = "human_client"

    current_time = 1000.0
    random.seed(42)
    score, classification = 0, "normal"
    for _ in range(10):
        current_time += random.uniform(0.200, 1.500)
        score, classification = shield.calculate_risk_score(client_id, timestamp=current_time)

    assert score < 50
    assert classification == "normal"


def test_tier_multiplier_dynamic_downgrade():
    """Validates that high-risk actors receive penalized multipliers without hard drops."""
    shield = BehavioralShield()
    bot_id = "automated_crawler"

    base_time = 1000.0
    for i in range(8):
        shield.calculate_risk_score(bot_id, timestamp=base_time + (i * 0.005))

    adjusted = shield.get_tier_multiplier_adjustment(
        bot_id, base_multiplier=10, timestamp=1000.040
    )
    assert adjusted < 10
    assert adjusted in (1, 2)


def test_50_thread_concurrency_and_timing_variance():
    """Runs 50 concurrent threads across scripted bots and jittered clients safely."""
    shield = BehavioralShield()
    num_scripted = 25
    num_human = 25

    def run_scripted_client(idx: int) -> tuple[str, int, str]:
        cid = f"scripted_bot_{idx}"
        score, cls = 0, "normal"
        for step in range(10):
            ts = 2000.0 + idx * 0.001 + step * 0.100
            score, cls = shield.calculate_risk_score(cid, timestamp=ts)
        return cid, score, cls

    def run_human_client(idx: int) -> tuple[str, int, str]:
        cid = f"organic_user_{idx}"
        rng = random.Random(1000 + idx)
        ts = 2000.0
        score, cls = 0, "normal"
        for _ in range(10):
            ts += rng.uniform(0.15, 1.8)
            score, cls = shield.calculate_risk_score(cid, timestamp=ts)
        return cid, score, cls

    with ThreadPoolExecutor(max_workers=50) as executor:
        script_futures = [executor.submit(run_scripted_client, i) for i in range(num_scripted)]
        human_futures = [executor.submit(run_human_client, i) for i in range(num_human)]

        script_results = [f.result() for f in script_futures]
        human_results = [f.result() for f in human_futures]

    for cid, score, cls in script_results:
        assert score >= 50, f"{cid} should be flagged, got score={score}, cls={cls}"
        assert cls in ("suspicious", "bot")

    for cid, score, cls in human_results:
        assert score < 50, f"{cid} should remain normal, got score={score}, cls={cls}"
        assert cls == "normal"


def test_middleware_behavioral_shield_downgrades_suspicious_client():
    """Verifies BehavioralShield is wired into RateLimitMiddleware and downgrades flagged bots."""
    import time

    shield = BehavioralShield()
    key_mgr = APIKeyManager()
    paid_key = key_mgr.issue_key(tier="paid", limit_multiplier=10, custom_key_id="paid_bot_key")

    # Pre-seed rigid bot timing pattern on current timeline
    base = time.time() - 0.5
    for i in range(8):
        shield.calculate_risk_score(paid_key, timestamp=base + i * 0.05)

    app = FastAPI()
    rules = {"/api/protected": EndpointRule(limit=10, window_seconds=60, algorithm="fixed_window")}
    app.add_middleware(
        RateLimitMiddleware,
        rules=rules,
        key_manager=key_mgr,
        behavioral_shield=shield,
    )

    @app.get("/api/protected")
    def protected():
        return {"ok": True}

    client = TestClient(app)
    resp = client.get("/api/protected", headers={"X-API-Key": paid_key})
    assert resp.status_code == 200
    # Base effective limit would be 10 * 10 = 100, downgraded by 0.2x (suspicious) or 0.1x (bot)
    assert int(resp.headers["X-RateLimit-Limit"]) in (10, 20)
