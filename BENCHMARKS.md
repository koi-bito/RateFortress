# RateFortress — Benchmark Results & Analysis

These benchmark results were re-measured on **2026-12-01** on `Windows-11-10.0.26300-SP0 (AMD64)` running `Python 3.13.13` with **FakeRedis** (`USE_FAKE_REDIS=true`, in-process) because Docker / live Redis 7 was unavailable in this environment.

---

## Test Environment

- Date: 2026-12-01
- OS: Windows-11-10.0.26300-SP0 (AMD64)
- Python Version: 3.13.13
- ASGI Server: Uvicorn (FastAPI, single worker)
- Load Generation Tools: Locust 2.47.0, k6
- Redis Backend: In-process FakeRedis (`USE_FAKE_REDIS=true`, `lupa` Lua engine). Live external Redis 7 container benchmarks: **NOT RE-VERIFIED** in this environment.

---

## Round 1: In-Memory Pure Python Implementations (2026-12-01)

Harness: `python benchmarks/run_benchmark.py` (10,000 requests, 100 simulated clients, limit = 50 reqs / 10s, pure Python, no Redis):

| Algorithm | Throughput (req/s) | Allowed | Blocked | Elapsed (s) | Memory / User | Burst Tolerance | Boundary Leak? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Fixed Window Counter** | **1,137,074 req/s** | 5,000 | 5,000 | 0.0088s | $O(1)$ (estimated; NOT RE-VERIFIED per-byte) | None | **Yes (up to 2x limit)** |
| **Sliding Window Log** | **1,294,733 req/s** | 5,000 | 5,000 | 0.0077s | $O(N)$ (timestamps) | None | **No (Strict Guarantee)** |
| **Sliding Window Counter** | **741,510 req/s** | 5,000 | 5,000 | 0.0135s | $O(1)$ (2 counters) | None | **No (Smooth Approximation)** |
| **Token Bucket** | **625,677 req/s** | 5,000 | 5,000 | 0.0160s | $O(1)$ (tokens + timestamp) | Configurable burst | **No** |
| **Leaky Bucket** | **820,695 req/s** | 5,000 | 5,000 | 0.0122s | $O(1)$ (virtual queue depth + timestamp) | Strict queue outflow | **No** |
| **GCRA (Cell Rate)** | **1,524,111 req/s** | 5,000 | 5,000 | 0.0066s | $O(1)$ (single TAT timestamp) | Configurable tolerance $\tau$ | **No** |

### Window Boundary Behavior (`python benchmarks/compare_window_boundary.py`, 2026-12-01)

Configuration: limit = 5 requests / 10s window, 5 requests at `t=8.0..9.9` and 5 requests at `t=10.1..10.5`:
- **Fixed Window Counter Allowed**: `10 / 10` requests (2x boundary burst leak detected).
- **Sliding Window Log Allowed**: `5 / 10` requests (blocked requests `#6` through `#10`).

---

## Round 2: Middleware Integration & HTTP Burst Throttling (2026-12-01)

Tested via `python loadtests/manual_load_burst.py` against FastAPI `TestClient` (`RateLimitMiddleware`, FakeRedis fallback):
- Target Endpoint: `/api/test` (Limit: 10 requests / 60 seconds, Token Bucket)
- Client Identity: Anonymous IP (`203.0.113.195`)
- Result: **10 Allowed (HTTP 200)** (`X-RateLimit-Remaining`: `9` down to `0`), **20 Blocked (HTTP 429)** starting at Request `#11` (`Retry-After: 6`), total burst duration `0.1078s` (`278 req/s`).

---

## Round 3: FakeRedis Backend & 50-Thread Concurrency (2026-12-01)

Tested via `python benchmarks/run_redis_benchmark.py` (`USE_FAKE_REDIS=true`, 10,000 requests, 100 users) and a 50-thread `ThreadPoolExecutor` + `threading.Barrier(50)` stress harness (limit = 10):

| Algorithm Implementation | Storage Backend | Atomicity Model | Throughput (req/s) | Elapsed (s) | 50-Thread Concurrent Stress (Limit=10) | Over-Admission Leak? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Fixed Window Counter** | FakeRedis (`INCR` + `EXPIRE`) | Redis Atomic `INCR` | **13,959 req/s** | 0.7164s | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Sliding Window Counter (Lua)** | FakeRedis Key-Value | **Atomic Lua Script** | **7,004 req/s** | 1.4277s | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Sliding Window Log (Lua)** | FakeRedis Sorted Set (`ZSET`) | **Atomic Lua Script** | **5,687 req/s** | 1.7585s | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Token Bucket (Lua)** | FakeRedis Hash (`HMGET`/`HSET`) | **Atomic Lua Script** | **6,335 req/s** | 1.5784s | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Leaky Bucket (Lua)** | FakeRedis Hash (`HMGET`/`HSET`) | **Atomic Lua Script** | **6,046 req/s** | 1.6540s | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **GCRA (Lua)** | FakeRedis String (`GET`/`SET`) | **Atomic Lua Script** | **6,943 req/s** | 1.4404s | 10 Allowed / 40 Blocked | **Zero (0%)** |

*(Note: `run_redis_benchmark.py` also measures the pure-Python baseline in the same run: Fixed Window `1,239,219 req/s`, Sliding Window Counter `766,119 req/s`, Sliding Window Log `1,295,001 req/s`, Token Bucket `646,626 req/s`, Leaky Bucket `846,977 req/s`, GCRA `1,613,137 req/s`. Live Redis 7 container throughput: **NOT RE-VERIFIED**.)*

### Non-Atomic vs. Atomic Lua Concurrency Stress Test (2026-12-01, FakeRedis)

50 concurrent threads synchronized on a `threading.Barrier(50)` against `limit = 10`:
- **Non-atomic `GET` then `INCR` (with 1ms yield)**: **49 Allowed / 1 Blocked** (390% over-admission leak).
- **All 6 atomic Redis / Lua limiters**: **10 Allowed / 40 Blocked** (0% leak).

---

## Round 4: Multi-Tier Locust Matrix (`loadtests/run_load_tests.py`)

**NOT RE-VERIFIED** — `loadtests/run_load_tests.py` (10 / 100 / 500-sync / 500-async / 1,000 / 1,500 user matrix and live sync-vs-async Redis comparison) was not re-executed in this session.

---

## Round 5: Week 9 Load Testing with k6, Locust, Spike & Soak Testing (2026-12-01)

Executed via `python loadtests/run_week9_tests.py` against a single-worker Windows Uvicorn server backed by **FakeRedis** (`USE_FAKE_REDIS=true`):

| Test Scenario / Load Pattern | Load Engine | Concurrency Profile | Throughput (req/s) | p50 Median (ms) | p95 Latency (ms) | p99 Latency (ms) | Fail Rate (%) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Ramping Comparison** | **k6 (Go Engine)** | 100 $\to$ 500 VUs ramp | **154.1 req/s** | 0.0 ms* | 0.0 ms* | 33,429.7 ms | **95.0%** (`503`/reset) |
| **Ramping Comparison** | **Locust (Python/Gevent)** | 100 $\to$ 500 users ramp | **66.7 req/s** | 2,000.0 ms | 4,900.0 ms | 16,000.0 ms | **86.9%** (`status 0`/shed) |
| **Instant Spike Shock** | **k6 (Go Engine)** | 10 $\to$ 1,500 VUs instant | **3,620.3 req/s** | 0.0 ms* | 0.0 ms* | 0.0 ms* | **99.8%** (succeeded subset: p50 299.1 ms, p95 39,056.2 ms, p99 43,106.0 ms) |
| **Sustained Soak Test** | **k6 (Go Engine)** | 120 VUs steady-state (`30s`) | **10.0 req/s** | **3,663.0 ms** | **39,810.5 ms** | **42,087.7 ms** | **0.0%** (423/423 checks passed) |

\* *In k6, requests that fail at TCP connection/reset record `0.0 ms` duration, pulling aggregate percentiles down when failure rates exceed 50%. Under 500–1,500 VUs on a single Windows Uvicorn process, `RateLimitMiddleware` also intentionally sheds free/anonymous requests with HTTP `503` above `saturation_threshold=100`, while `k6_test.js` and `locustfile.py` only count `200` and `429` as passes.*

### Soak Testing Memory (`loadtests/results/soak_test_memory_timeline.csv`, 2026-12-01)

Tracking the full server process tree (parent venv launcher + child Uvicorn Python worker) with `psutil` over 41.6s at 120 VUs:
- **RSS Start (`0.0s`)**: `85.34 MB` (`27` threads)
- **RSS End (`41.6s`)**: `95.36 MB` (`30` threads, `+10.02 MB` growth during active request queueing)

---

## Visual Benchmark Artifacts

1. Week 9 k6 vs. Locust Comparison: `loadtests/results/k6_vs_locust_comparison.png`
2. Week 9 Soak Test Memory Stability: `loadtests/results/soak_test_memory_stability.png`
3. Round 4 Locust Concurrency Matrix: `loadtests/results/load_test_latency_comparison.png` (**NOT RE-VERIFIED** in this session)
