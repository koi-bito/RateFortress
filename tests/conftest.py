"""Shared pytest configuration and fixtures for RateFortress test suite."""

import os

import pytest

from ratefortress.storage.redis_client import get_redis_client


def _live_redis_requested() -> bool:
    return bool(os.getenv("TARGET_LIVE_REDIS")) or os.getenv(
        "USE_FAKE_REDIS", ""
    ).lower() in ("0", "false", "no")


# Check tests default to fast isolated execution unless live Redis is targeted
if not _live_redis_requested():
    os.environ["USE_FAKE_REDIS"] = "true"
os.environ["TESTING"] = "true"



@pytest.fixture(autouse=True)
def configure_test_environment(monkeypatch):
    """Check test runs default to fast isolated execution unless live Redis is targeted."""
    if not _live_redis_requested():
        monkeypatch.setenv("USE_FAKE_REDIS", "true")


@pytest.fixture
def redis_client():
    """Provides a fresh, isolated Redis client bound to DB index 1."""
    client = get_redis_client(db=1)
    client.flushdb()
    yield client
    client.flushdb()
