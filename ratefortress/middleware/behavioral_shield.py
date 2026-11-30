"""Behavioral Anomaly & Bot Detection Shield (Day 104).

Analyzes inter-arrival request timing variance per client to distinguish between
programmatic script automation (near-zero jitter) and organic traffic.
Temporarily downgrades suspicious actors to a reduced quota multiplier rather
than hard-blocking.
"""

from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque


class BehavioralShield:
    """Thread-safe tracker for inter-arrival timing variance and bot risk scoring."""

    def __init__(
        self,
        history_window: int = 10,
        regularity_threshold: float = 0.05,
        risk_threshold_suspicious: int = 50,
        risk_threshold_bot: int = 80,
        downgrade_ttl_sec: float = 60.0,
    ):
        self.history_window = history_window
        self.regularity_threshold = regularity_threshold
        self.risk_threshold_suspicious = risk_threshold_suspicious
        self.risk_threshold_bot = risk_threshold_bot
        self.downgrade_ttl_sec = downgrade_ttl_sec
        self._lock = threading.Lock()
        self._history: dict[str, deque[float]] = defaultdict(
            lambda: deque(maxlen=self.history_window)
        )
        self._first_seen: dict[str, float] = {}
        self._flagged_until: dict[str, tuple[float, float]] = {}

    def record_request(self, client_id: str, timestamp: float | None = None) -> float:
        """Records request arrival timestamp and returns coefficient of variation (CV)."""
        now = timestamp if timestamp is not None else time.time()
        with self._lock:
            return self._record_locked(client_id, now)

    def _record_locked(self, client_id: str, now: float) -> float:
        if client_id not in self._first_seen:
            self._first_seen[client_id] = now
        history = self._history[client_id]
        history.append(now)

        if len(history) < 4:
            return 1.0  # Insufficient data; assume normal variance

        deltas = [history[i] - history[i - 1] for i in range(1, len(history))]
        mean_delta = sum(deltas) / len(deltas)
        if mean_delta <= 0:
            return 0.0

        variance = sum((d - mean_delta) ** 2 for d in deltas) / len(deltas)
        std_dev = math.sqrt(variance)
        return std_dev / mean_delta

    def calculate_risk_score(
        self, client_id: str, timestamp: float | None = None
    ) -> tuple[int, str]:
        """Evaluates risk score (0-100) and returns (score, classification).

        Classifications:
        - "normal": Score < 50 (1.0x quota)
        - "suspicious": 50 <= Score < 80 (0.2x quota multiplier)
        - "bot": Score >= 80 (0.1x quota multiplier)
        """
        now = timestamp if timestamp is not None else time.time()
        with self._lock:
            cv = self._record_locked(client_id, now)
            history = self._history[client_id]
            first_seen = self._first_seen[client_id]
            req_count = len(history)
            last_delta = (history[-1] - history[-2]) if req_count >= 2 else 1.0

        score = 0

        # Primary signal: inter-arrival timing regularity (CV < regularity_threshold)
        has_low_variance = False
        if req_count >= 5:
            if cv < 0.02:
                score += 60
                has_low_variance = True
            elif cv < self.regularity_threshold:
                score += 50
                has_low_variance = True
            elif cv < 0.15:
                score += 20

        # Secondary signals only escalate when pacing already exhibits low variance,
        # preventing false positives on legitimate high-jitter client bursts.
        if has_low_variance:
            account_age = max(0.001, now - first_seen)
            if account_age < 5.0 and req_count >= 8:
                score += 25
            if last_delta < 0.01:
                score += 20

        score = min(100, score)

        if score >= self.risk_threshold_bot:
            classification = "bot"
            with self._lock:
                self._flagged_until[client_id] = (now + self.downgrade_ttl_sec, 0.1)
        elif score >= self.risk_threshold_suspicious:
            classification = "suspicious"
            with self._lock:
                self._flagged_until[client_id] = (now + self.downgrade_ttl_sec, 0.2)
        else:
            classification = "normal"

        return score, classification

    def get_quota_scale(
        self, client_id: str, timestamp: float | None = None
    ) -> float:
        """Returns dynamic quota scale factor (1.0 normal, 0.2 suspicious, 0.1 bot)."""
        now = timestamp if timestamp is not None else time.time()
        _, classification = self.calculate_risk_score(client_id, timestamp=now)
        if classification == "bot":
            return 0.1
        if classification == "suspicious":
            return 0.2
        with self._lock:
            cached = self._flagged_until.get(client_id)
            if cached is not None:
                expires_at, scale = cached
                if now <= expires_at:
                    return scale
                self._flagged_until.pop(client_id, None)
        return 1.0

    def get_tier_multiplier_adjustment(
        self, client_id: str, base_multiplier: int, timestamp: float | None = None
    ) -> int:
        """Applies dynamic penalty multiplier based on behavioral risk."""
        scale = self.get_quota_scale(client_id, timestamp=timestamp)
        return max(1, int(base_multiplier * scale))
