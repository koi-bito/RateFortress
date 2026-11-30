"""Circuit Breaker pattern for RateFortress resilience."""

import time
from collections.abc import Callable
from typing import Any, ClassVar

from ratefortress.monitoring.metrics import CIRCUIT_BREAKER_STATE


class CircuitBreaker:
    """Stateful circuit breaker with Closed, Open, and Half-Open states."""

    STATE_CLOSED = "closed"
    STATE_OPEN = "open"
    STATE_HALF_OPEN = "half_open"

    _STATE_METRIC_MAP: ClassVar[dict[str, int]] = {
        STATE_CLOSED: 0,
        STATE_OPEN: 1,
        STATE_HALF_OPEN: 2,
    }

    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
        fail_open: bool = True,
    ):
        if failure_threshold <= 0:
            raise ValueError("Failure threshold must be positive.")
        if recovery_timeout <= 0:
            raise ValueError("Recovery timeout must be positive.")

        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.fail_open = fail_open

        self.failures = 0
        self.state = self.STATE_CLOSED
        self.opened_at: float | None = None
        self._publish_state()

    def _publish_state(self) -> None:
        CIRCUIT_BREAKER_STATE.set(self._STATE_METRIC_MAP[self.state])

    def _set_state(self, new_state: str) -> None:
        self.state = new_state
        self._publish_state()

    def call(self, func: Callable, *args, fallback: Any | None = None, **kwargs) -> Any:
        effective_fallback = self.fail_open if fallback is None else fallback
        now = time.time()

        # Check if open circuit has reached recovery timeout
        if self.state == self.STATE_OPEN:
            if self.opened_at is not None and (
                now - self.opened_at > self.recovery_timeout
            ):
                self._set_state(self.STATE_HALF_OPEN)
            else:
                return effective_fallback

        try:
            result = func(*args, **kwargs)

            # Success in half-open state confirms recovery -> reset to closed
            if self.state == self.STATE_HALF_OPEN:
                self._set_state(self.STATE_CLOSED)
                self.failures = 0
                self.opened_at = None
            elif self.state == self.STATE_CLOSED:
                self.failures = 0

            return result
        except Exception:
            self.failures += 1
            if (
                self.failures >= self.failure_threshold
                or self.state == self.STATE_HALF_OPEN
            ):
                self._set_state(self.STATE_OPEN)
                self.opened_at = time.time()

            return effective_fallback

    async def async_call(
        self, func: Callable, *args, fallback: Any | None = None, **kwargs
    ) -> Any:
        effective_fallback = self.fail_open if fallback is None else fallback
        now = time.time()

        # Check if open circuit has reached recovery timeout
        if self.state == self.STATE_OPEN:
            if self.opened_at is not None and (
                now - self.opened_at > self.recovery_timeout
            ):
                self._set_state(self.STATE_HALF_OPEN)
            else:
                return effective_fallback

        try:
            result = await func(*args, **kwargs)

            # Success in half-open state confirms recovery -> reset to closed
            if self.state == self.STATE_HALF_OPEN:
                self._set_state(self.STATE_CLOSED)
                self.failures = 0
                self.opened_at = None
            elif self.state == self.STATE_CLOSED:
                self.failures = 0

            return result
        except Exception:
            self.failures += 1
            if (
                self.failures >= self.failure_threshold
                or self.state == self.STATE_HALF_OPEN
            ):
                self._set_state(self.STATE_OPEN)
                self.opened_at = time.time()

            return effective_fallback

    def reset(self) -> None:
        self._set_state(self.STATE_CLOSED)
        self.failures = 0
        self.opened_at = None

    @property
    def is_closed(self) -> bool:
        return self.state == self.STATE_CLOSED

    @property
    def is_open(self) -> bool:
        return self.state == self.STATE_OPEN

    @property
    def is_half_open(self) -> bool:
        return self.state == self.STATE_HALF_OPEN
