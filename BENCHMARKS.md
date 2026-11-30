# RateFortress — Benchmark Results & Analysis

These benchmark results were measured on **2026-12-01** on `Windows-11-10.0.26300-SP0 (AMD64)` running `Python 3.13.13` with in-process **FakeRedis** (`USE_FAKE_REDIS=true`), because Docker Desktop (`npipe:////./pipe/dockerDesktopLinuxEngine`) and native/WSL `redis-server` were unavailable in this environment.

---

## Test Environment

- Date: 2026-12-01
- OS: Windows-11-10.0.26300-SP0 (AMD64)
- Python Version: 3.13.13 (16 logical CPUs, 15.19 GB RAM)
- ASGI Server: Uvicorn (FastAPI, single worker)
- Load Generation Tools: Locust 2.47.0, k6
- Redis Backend: In-process FakeRedis (`USE_FAKE_REDIS=true`, `lupa` Lua engine). Live external Redis 7 container benchmarks: **NOT VERIFIED** in this environment.

---

## Round 1: In-Memory Pure Python Implementations (2026-12-01)

Harness: `python benchmarks/run_benchmark.py` (10,000 requests, 100 simulated clients, limit = 50 reqs / 10s, pure Python, no Redis):

| Algorithm | Throughput (req/s) | Allowed | Blocked | Elapsed (s) | Memory / User | Burst Tolerance | Boundary Leak? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Fixed Window Counter** | **1,249,297 req/s** | 5,000 | 5,000 | 0.0080s | $O(1)$ (estimated; NOT VERIFIED per-byte) | None | **Yes (up to 2x limit)** |
| **Sliding Window Log** | **1,316,829 req/s** | 5,000 | 5,000 | 0.0076s | $O(N)$ (timestamps) | None | **No (Strict Guarantee)** |
| **Sliding Window Counter** | **791,027 req/s** | 5,000 | 5,000 | 0.0126s | $O(1)$ (2 counters) | None | **No (Smooth Approximation)** |
| **Token Bucket** | **648,189 req/s** | 5,000 | 5,000 | 0.0154s | $O(1)$ (tokens + timestamp) | Configurable burst | **No** |
| **Leaky Bucket** | **857,846 req/s** | 5,000 | 5,000 | 0.0117s | $O(1)$ (virtual queue depth + timestamp) | Strict queue outflow | **No** |
| **GCRA (Cell Rate)** | **1,580,128 req/s** | 5,000 | 5,000 | 0.0063s | $O(1)$ (single TAT timestamp) | Configurable tolerance $\tau$ | **No** |

### Window Boundary Behavior (`python benchmarks/compare_window_boundary.py`, 2026-12-01)

Configuration: limit = 5 requests / 10s window, 5 requests at `t=8.0..9.9` and 5 requests at `t=10.1..10.5`:
- **Fixed Window Counter Allowed**: `10 / 10` requests (2x boundary burst leak detected).
- **Sliding Window Log Allowed**: `5 / 10` requests (blocked requests `#6` through `#10`).

---

## Round 2: Middleware Integration & HTTP Burst Throttling (2026-12-01)

Tested via `python loadtests/manual_load_burst.py` against FastAPI `TestClient` (`RateLimitMiddleware`, FakeRedis fallback):
- Target Endpoint: `/api/test` (Limit: 10 requests / 60 seconds, Token Bucket)
- Client Identity: Anonymous IP (`203.0.113.195`)
- Result: **10 Allowed (HTTP 200)** (`X-RateLimit-Remaining`: `9` down to `0`), **20 Blocked (HTTP 429)** starting at Request `#11` (`Retry-After: 6`), total burst duration `0.1064s` (`282 req/s`).

---

## Round 3: FakeRedis Backend & 50-Thread Concurrency (2026-12-01)

Tested via `python benchmarks/run_redis_benchmark.py` (`USE_FAKE_REDIS=true`, 10,000 requests, 100 users) and a 50-thread `ThreadPoolExecutor` + `threading.Barrier(50)` stress harness (limit = 10):

| Algorithm Implementation | Storage Backend | Atomicity Model | Throughput (req/s) | Elapsed (s) | 50-Thread Concurrent Stress (Limit=10) | Over-Admission Leak? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Fixed Window Counter** | FakeRedis (`INCR` + `EXPIRE`) | Redis Atomic `INCR` | **14,389 req/s** | 0.6950s | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Sliding Window Counter (Lua)** | FakeRedis Key-Value | **Atomic Lua Script** | **7,329 req/s** | 1.3645s | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Sliding Window Log (Lua)** | FakeRedis Sorted Set (`ZSET`) | **Atomic Lua Script** | **5,956 req/s** | 1.6789s | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Token Bucket (Lua)** | FakeRedis Hash (`HMGET`/`HSET`) | **Atomic Lua Script** | **6,621 req/s** | 1.5103s | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Leaky Bucket (Lua)** | FakeRedis Hash (`HMGET`/`HSET`) | **Atomic Lua Script** | **6,200 req/s** | 1.6129s | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **GCRA (Lua)** | FakeRedis String (`GET`/`SET`) | **Atomic Lua Script** | **7,202 req/s** | 1.3884s | 10 Allowed / 40 Blocked | **Zero (0%)** |

*(Pure-Python baseline measured in the same `run_redis_benchmark.py` run: Fixed Window `1,262,897 req/s`, Sliding Window Counter `795,900 req/s`, Sliding Window Log `1,332,942 req/s`, Token Bucket `669,366 req/s`, Leaky Bucket `864,334 req/s`, GCRA `1,626,043 req/s`. Live Redis 7 container throughput: **NOT VERIFIED**.)*

### Non-Atomic vs. Atomic Lua Concurrency Stress Test (2026-12-01, FakeRedis)

50 concurrent threads synchronized on `threading.Barrier(50)` against `limit = 10`:
- **Non-atomic `GET` then `INCR` (with 1ms yield)**: **50 Allowed / 0 Blocked** (400% over-admission leak).
- **All 6 atomic Redis / Lua limiters**: **10 Allowed / 40 Blocked** (0% leak).

---

## Round 4: Multi-Tier Locust Matrix (`loadtests/run_load_tests.py`, 2026-12-01, FakeRedis)

Executed via `python loadtests/run_load_tests.py` against single-worker Windows Uvicorn with `USE_FAKE_REDIS=true` (after fixing the `sleep_time=0.0` GIL busy-wait in `RedisKeyStore.subscribe_invalidation`):

| Concurrency Tier | Backend (`USE_FAKE_REDIS=true`) | Throughput (req/s) | p50 Median (ms) | p95 Latency (ms) | p99 Latency (ms) | Fail Rate (%) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **10 Users** | Memory | **26.1 req/s** | 3.0 ms | 4.0 ms | 10.0 ms | 0.0% |
| **100 Users** | Memory | **224.0 req/s** | 3.0 ms | 8.0 ms | 12.0 ms | 0.0% |
| **500 Users** | `redis_sync` (FakeRedis) | **709.0 req/s** | 130.0 ms | 320.0 ms | 1,000.0 ms | 0.0% |
| **500 Users** | `redis_async` (FakeRedis) | **711.0 req/s** | 130.0 ms | 320.0 ms | 1,100.0 ms | 0.0% |
| **1,000 Users** | `redis_async` (FakeRedis) | **825.0 req/s** | 200.0 ms | 2,100.0 ms | 2,400.0 ms | 7.9% (920 `status 0` TCP drops) |
| **1,500 Users** | `redis_async` (FakeRedis) | **1,018.4 req/s** | 270.0 ms | 2,200.0 ms | 2,400.0 ms | 23.3% (3,347 `status 0` TCP drops) |

*(Note: Under `USE_FAKE_REDIS=true`, `redis_sync` and `redis_async` perform nearly identically because FakeRedis executes in-process without real TCP socket I/O blocking; live external Redis 7 sync-vs-async latency delta is **NOT VERIFIED**.)*

---

## Round 5: Week 9 Load Testing with k6, Locust, Spike & Soak Testing (2026-12-01, FakeRedis)

Executed via `python loadtests/run_week9_tests.py` against a single-worker Windows Uvicorn server (`USE_FAKE_REDIS=true`):

| Test Scenario / Load Pattern | Load Engine | Concurrency Profile | Throughput (req/s) | p50 Median (ms) | p95 Latency (ms) | p99 Latency (ms) | Fail Rate (%) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Ramping Comparison** | **k6 (Go Engine)** | 100 $\to$ 500 VUs ramp | **613.6 req/s** | **107.8 ms** | **287.2 ms** | **622.8 ms** | **0.0%** (`18,510` reqs) |
| **Ramping Comparison** | **Locust (Python/Gevent)** | 100 $\to$ 500 users ramp | **699.6 req/s** | **170.0 ms** | **360.0 ms** | **910.0 ms** | **0.0%** (`20,289` reqs) |
| **Instant Spike Shock** | **k6 (Go Engine)** | 10 $\to$ 1,500 VUs instant | **5,750.3 req/s** | 0.0 ms* | 273.1 ms | 354.1 ms | **90.9%** (`15,769` pass / `157,252` fail) |
| **Sustained Soak Test** | **k6 (Go Engine)** | 120 VUs steady-state (`30s`) | **893.2 req/s** | **30.1 ms** | **60.0 ms** | **85.1 ms** | **0.0%** (`26,896`/`26,896` checks) |

\* *In k6, failed TCP connections (`status == 0`) record `0.0 ms` duration. In a dedicated 1,500-VU spike status probe (`83,242` total requests), the exact HTTP status breakdown was: `12` HTTP `200`, `7,632` HTTP `429` (rate-limited as designed), `0` HTTP `503` (load shedding), and `75,598` `status 0` TCP connection drops/resets at the single-worker Windows socket backlog.*

### Soak Testing Memory (`loadtests/results/soak_test_memory_timeline.csv`, 2026-12-01)

Tracking the full server process tree (parent venv launcher + child Uvicorn Python worker) with `psutil` over 29.5s at 120 VUs:
- **RSS Start (`0.0s`)**: `85.55 MB` (`27` threads)
- **RSS Steady-State (`2.0s`–`29.5s`)**: `96.21 MB` to `96.52 MB`, ending at `96.43 MB` (`26` threads) — bounded with zero ongoing drift.

---

## Visual Benchmark Artifacts

1. Locust Concurrency Matrix (10 to 1,500 Users): `loadtests/results/load_test_latency_comparison.png`
2. Week 9 k6 vs. Locust Comparison: `loadtests/results/k6_vs_locust_comparison.png`
3. Week 9 Soak Test Memory Stability: `loadtests/results/soak_test_memory_stability.png`
