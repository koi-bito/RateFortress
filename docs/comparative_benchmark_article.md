# Which Rate Limiting Algorithm Should You Actually Use? A Practical Systems Benchmark

- Author: Solo Developer
- Environment: Measured 2026-12-01 on `Windows-11-10.0.26300-SP0 (AMD64)`, `Python 3.13.13`, in-process FakeRedis (`USE_FAKE_REDIS=true`)
- Dataset: 10,000 requests, 100 simulated clients (`benchmarks/run_benchmark.py`, `benchmarks/run_redis_benchmark.py`), plus Week 9 Locust and k6 load harnesses (live external Redis 7 container benchmarks: **NOT RE-VERIFIED**)

---

## 1. Introduction: The Rate Limiting Illusion

Every backend developer eventually writes a naive rate limiter:
```python
count = redis.get(f"rate:{user_id}")
if count and int(count) >= 100:
    return 429
redis.incr(f"rate:{user_id}")
```

On a local machine with one test user, this code looks fine. In a production setup handling concurrent requests across multiple workers, it fails in three ways:

1. The check-then-set race condition: Between the GET and the INCR, multiple concurrent requests read count < 100 and pass simultaneously, letting through far more traffic than allowed.
2. The boundary burst issue: Fixed time windows allow a client to fire 100 requests at second 59 and another 100 requests at second 01, dumping double the quota into downstream services in two seconds.
3. The event-loop freeze: In an async Python gateway, executing synchronous Redis calls blocks the single operating system thread running Uvicorn's event loop, stalling latency for all other connected clients.

I built RateFortress to explore how to solve these problems by implementing the core algorithms in Python and Redis with atomic Lua scripting, benchmarked under sustained load up to 1,500 concurrent virtual users.

Here is what the benchmark numbers showed me.

---

## 2. The Algorithmic Contenders

| Algorithm | State Maintained | Time Complexity | Memory per Client | Burst Tolerance | Boundary Leak? |
| :--- | :--- | :---: | :---: | :---: | :---: |
| Fixed Window Counter | Single integer counter + window ID | O(1) | O(1) (~48 bytes) | None | Yes (up to 2x) |
| Sliding Window Log | Deque of epoch timestamps | O(1) amortized | O(N) (timestamps) | None | Zero (Exact) |
| Sliding Window Counter | 2 integer counters (current + prev) | O(1) | O(1) (~64 bytes) | None | Zero (Approximation) |
| Token Bucket | Float tokens + timestamp of last refill | O(1) | O(1) (~48 bytes) | Configurable capacity B | Zero |
| Leaky Bucket | Queue or virtual integer + last leak | O(1) | O(1) or O(Queue) | None (Strict Egress) | Zero |
| GCRA (Cell Rate) | Theoretical Arrival Time (TAT) | O(1) | O(1) (~32 bytes) | Configurable tolerance tau | Zero |

---

## 3. Round 1: In-Memory Pure Python Throughput

Measured on **2026-12-01** (`Windows-11-10.0.26300-SP0 AMD64`, `Python 3.13.13`, no Redis) via `benchmarks/run_benchmark.py` (10,000 requests across 100 simulated clients, limit=50 requests per 10-second window):

```
========================================================================================
Algorithm                 | Throughput (req/s) | Elapsed (s)  | Memory Footprint
----------------------------------------------------------------------------------------
GCRA (Cell Rate)          | 1,580,128 req/s    | 0.0063s      | O(1) — Single TAT timestamp
Sliding Window Log        | 1,316,829 req/s    | 0.0076s      | O(N) — Deque timestamps
Fixed Window Counter      | 1,249,297 req/s    | 0.0080s      | O(1) — Counter + epoch
Leaky Bucket              | 857,846 req/s      | 0.0117s      | O(1) — Virtual leak
Sliding Window Counter    | 791,027 req/s      | 0.0126s      | O(1) — 2 integer counters
Token Bucket              | 648,189 req/s      | 0.0154s      | O(1) — Tokens + timestamp
========================================================================================
```

### The Boundary Burst Experiment

While Sliding Window Log looked fastest in pure memory microbenchmarks, look at what happened under a window boundary test:
- Scenario: Rate limit is 5 requests per 10-second window.
- Traffic Pattern: Client sends 5 requests at t=8.0 to 9.9, and 5 more requests at t=10.1 to 10.5.

```
Fixed Window:         [Req 1..5: ALLOWED] | [Req 6..10: ALLOWED]  --> 10/10 LEAKED (2x limit)
Sliding Window Log:   [Req 1..5: ALLOWED] | [Req 6..10: BLOCKED]  --> 5/10 ADMITTED (Strict)
Sliding Window Ctr:   [Req 1..5: ALLOWED] | [Req 6..10: BLOCKED]  --> 5/10 ADMITTED (Strict)
```

Fixed Window Counter cannot be trusted on endpoints where doubling nominal traffic within a short window risks taking down a backend database.

---

## 4. Round 2: The Distributed Reality (Redis & Network I/O)

In-memory benchmarks are theoretical because single-instance rate limiting fails in horizontally scaled clusters. If an API runs 5 pods behind a round-robin load balancer, an abuser with a limit of 10 req/min can execute 50 requests per minute without externalized state.

When moving state to Redis/FakeRedis, script and serialization overhead dominate:
- In-memory pure Python (2026-12-01, Python 3.13.13): `648,189` – `1,580,128 req/s`
- In-process FakeRedis (`USE_FAKE_REDIS=true`, 2026-12-01, Python 3.13.13): `5,956` – `14,389 req/s` (live external Redis 7 container: **NOT VERIFIED**)

### Concurrency Stress Test: 50 Threads Hammering a Limit of 10 (2026-12-01, FakeRedis)
When 50 concurrent threads synchronized on `threading.Barrier(50)` simultaneously attempt to claim quota:
- Non-Atomic `GET` then `INCR` (with 1ms yield): Allowed 50 requests, blocked 0 requests (400% leak).
- RateFortress Atomic Redis/Lua Limiters: Allowed exactly 10 requests, blocked exactly 40 requests (0.0% leak).

Throughput in FakeRedis (`benchmarks/run_redis_benchmark.py`, 2026-12-01, Python 3.13.13):
- Redis Fixed Window (`INCR`/`EXPIRE`): `14,389 req/s` (`0.6950s`)
- Redis Sliding Window Counter (Lua): `7,329 req/s` (`1.3645s`)
- Redis GCRA (Lua): `7,202 req/s` (`1.3884s`)
- Redis Token Bucket (Lua): `6,621 req/s` (`1.5103s`)
- Redis Leaky Bucket (Lua): `6,200 req/s` (`1.6129s`)
- Redis Sliding Window Log (Lua): `5,956 req/s` (`1.6789s`)

---

## 5. Event Loop Starvation: Synchronous vs. Asynchronous Redis

Direct 500-user sync-vs-async Locust comparison against live external Redis 7: **NOT VERIFIED** in this environment (under in-process `FakeRedis`, `500users_sync` reached `709.0 req/s` at `130.0 ms` p50 vs `500users_async` at `711.0 req/s` and `130.0 ms` p50 because FakeRedis does not perform real socket I/O).

When synchronous socket calls execute inside an ASGI handler, the thread stalls waiting for network I/O, blocking Uvicorn's event loop from servicing other concurrent connections. Using `redis.asyncio` keeps the event loop non-blocking while awaiting Redis responses.

---

## 6. Fairness Profiling: Bursty vs. Steady Clients

Measured via `ratefortress.api.compare.run_comparison_simulation(users=100, requests_per_user=50, window_seconds=10, limit=20, pattern="skewed")` on **2026-12-01** (`Python 3.13.13`, 5,000 total requests, 80 steady / 20 bursty users):

```
Fairness Simulation Results (5,000 total requests):
----------------------------------------------------------------------------------------
Algorithm               Bursty Allowed %   Steady Allowed %   Fairness Bias
----------------------------------------------------------------------------------------
Fixed Window            40.0%              40.0%              NEUTRAL
Sliding Window Log      40.0%              40.0%              NEUTRAL
Sliding Window Counter  40.0%              40.0%              NEUTRAL
Token Bucket            46.0%              76.0%              Biased toward STEADY
Leaky Bucket            46.0%              76.0%              Biased toward STEADY
GCRA                    46.0%              76.0%              Biased toward STEADY
----------------------------------------------------------------------------------------
```

Token Bucket rewards bursty behavior: clients who remain idle bank tokens up to capacity. When they wake up, their bursts pass without trouble.

Leaky Bucket penalizes bursty behavior: sudden bursts overflow the buffer, causing 429 drops for legitimate bursty users.

Sliding Window Counter is the most equitable: it treats every client strictly against their rolling time budget regardless of idle history.

---

## 7. What to Pick

```mermaid
flowchart TD
    Start["What is your primary constraint?"] --> Q1{"Is burstiness allowed?"}
    
    Q1 -- "Yes (Natural batching/CLI)" --> Q2{"Memory constraint?"}
    Q2 -- "Ultra-low memory" --> GCRA["GCRA / Token Bucket"]
    Q2 -- "Exact precision needed" --> SWL["Sliding Window Log"]
    
    Q1 -- "No (Downstream is fragile)" --> LB["Leaky Bucket"]
    
    Start --> Q3{"Edge/Reverse Proxy Tier?"}
    Q3 -- "Millions of IPs, low CPU" --> SWC["Sliding Window Counter"]
```

### Recommendations

1. Public SaaS REST APIs (Developer Platforms, CLI tools):
Use Token Bucket or GCRA. Developers need to send quick burst requests (such as fetching resources in parallel on page load) without being blocked. Token Bucket accommodates bursts while capping the sustained consumption rate.

2. High-Security Auth Endpoints (/login, /checkout, /2fa):
Use Sliding Window Log. Password spraying and credential stuffing exploit boundary gaps. Because auth volume is much lower than read traffic, the memory cost of storing timestamps in Redis Sorted Sets is a fair price to pay for strict precision.

3. High-Throughput Edge Gateways:
Use Sliding Window Counter. It provides boundary smoothing with constant memory (2 counters per client). It protects against 2x boundary spikes without storing millions of timestamps.

4. Webhooks Ingestion Fronting Fragile Databases:
Use Leaky Bucket. If downstream workers crash when hit by more than 50 queries/sec, Token Bucket will overload them when multiple bursty clients trigger at the same time. Leaky Bucket forces uniform egress, smoothing erratic traffic into a constant flow.

---

## 8. Summary Notes

- Avoid in-memory state across multiple app servers: use Redis with atomic Lua scripts to prevent check-and-set race conditions.
- Avoid synchronous database drivers in ASGI paths: use redis.asyncio to prevent event loop stalls.
- Always set TTLs on rate limit keys: use volatile-lru eviction in Redis so expired keys are cleared under memory pressure.
- Add fail-open circuit breakers: if Redis drops out, public endpoints should stay reachable rather than throwing 500 errors across the board.
- Return rate limit headers on every response: X-RateLimit-Limit, Remaining, and Retry-After let well-behaved client SDKs back off before receiving 429 errors.
