# RateFortress — Benchmark Results & Analysis

These primary distributed benchmark results were measured on **2026-12-01** on `Windows-11-10.0.26300-SP0 (AMD64)`, `Python 3.13.13`, `Docker Desktop 29.9.3` (WSL2 Linux kernel `6.6.87.2`), against **live Redis `7.2.17` (`redis:7.2-alpine`) via Docker Compose** (`USE_FAKE_REDIS=false`, AOF persistence enabled). Earlier in-process **FakeRedis** (`USE_FAKE_REDIS=true`) results from the same day are retained as a secondary comparison baseline.

---

## Test Environment

- Date: 2026-12-01
- OS: Windows-11-10.0.26300-SP0 (AMD64) + Docker Desktop `29.9.3` (WSL2 `6.6.87.2`)
- Python Version: 3.13.13 (16 logical CPUs, 15.19 GB RAM host)
- ASGI Server: Uvicorn (FastAPI, single host worker on port `8001` for Locust/k6 sweeps; 2 Linux container workers verified on port `8000`)
- Load Generation Tools: Locust 2.47.0, k6
- Redis Backend: **Live Redis `7.2.17` via Docker Compose** (`redis:7.2-alpine`, `--appendonly yes`), `USE_FAKE_REDIS=false`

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

Tested via `python loadtests/manual_load_burst.py` against FastAPI `TestClient`:
- Target Endpoint: `/api/test` (Limit: 10 requests / 60 seconds, Token Bucket)
- Client Identity: Anonymous IP (`203.0.113.195`)
- Result: **10 Allowed (HTTP 200)** (`X-RateLimit-Remaining`: `9` down to `0`), **20 Blocked (HTTP 429)** starting at Request `#11` (`Retry-After: 6`), total burst duration `0.1064s` (`282 req/s`).

---

## Round 3: Live Redis 7.2.17 via Docker Compose & 50-Thread Concurrency (2026-12-01)

Tested via `python benchmarks/run_redis_benchmark.py` (`USE_FAKE_REDIS=false`, `db=2`, 10,000 sequential requests, 100 users) across both the **Linux Docker bridge (`ratefortress-app` -> `redis:6379`)** and **Windows host -> WSL2 port-forwarding (`127.0.0.1:6379`)**, plus a 50-thread `ThreadPoolExecutor` + `threading.Barrier(50)` stress harness (`db=3`, limit = 10):

| Algorithm Implementation | Atomicity Model | Live Redis (`redis:6379` Bridge) | Live Redis (`127.0.0.1:6379` Host) | Secondary FakeRedis Baseline | 50-Thread Stress (Live Redis, Limit=10) | Leak? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Sliding Window Counter (Lua)** | **Atomic Lua** | **4,729 req/s** (`2.1147s`) | 1,417 req/s (`7.0582s`) | 7,329 req/s (`1.3645s`) | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Fixed Window Counter** | Redis `INCR` | **4,664 req/s** (`2.1442s`) | 1,366 req/s (`7.3219s`) | 14,389 req/s (`0.6950s`) | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **GCRA (Lua)** | **Atomic Lua** | **4,640 req/s** (`2.1552s`) | 1,418 req/s (`7.0532s`) | 7,202 req/s (`1.3884s`) | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Leaky Bucket (Lua)** | **Atomic Lua** | **4,634 req/s** (`2.1578s`) | 1,407 req/s (`7.1071s`) | 6,200 req/s (`1.6129s`) | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Token Bucket (Lua)** | **Atomic Lua** | **4,556 req/s** (`2.1951s`) | 1,384 req/s (`7.2232s`) | 6,621 req/s (`1.5103s`) | 10 Allowed / 40 Blocked | **Zero (0%)** |
| **Sliding Window Log (Lua)** | **Atomic Lua** | **4,331 req/s** (`2.3091s`) | 1,315 req/s (`7.6071s`) | 5,956 req/s (`1.6789s`) | 10 Allowed / 40 Blocked | **Zero (0%)** |

*(Pure-Python baseline in the same container `run_redis_benchmark.py` run: Fixed Window `1,286,716 req/s`, Sliding Window Counter `860,810 req/s`, Sliding Window Log `1,203,045 req/s`, Token Bucket `658,873 req/s`, Leaky Bucket `936,394 req/s`, GCRA `1,660,893 req/s`.)*

**Why sequential single-threaded live Redis is slower than in-process FakeRedis:** `run_redis_benchmark.py` executes 10,000 requests serially in a single thread. In-process FakeRedis pays **zero TCP/kernel syscall overhead**, whereas real Redis pays real loopback TCP RTT (~`0.21–0.23 ms` inside the Docker Linux bridge = `4,331`–`4,729 req/s`; ~`0.71–0.76 ms` over the Windows-to-WSL2 port forward = `1,315`–`1,418 req/s`, ~3.3x slower than the Linux bridge) plus AOF disk logging (`--appendonly yes`). On the 7-second host run with 10s windows (`5/s` refill), fixed windows rolled over (`5,349`/`6,702` allowed) and buckets refilled (`8,400`–`8,500` allowed).

### Non-Atomic vs. Atomic Lua Concurrency Stress Test (2026-12-01, Live Redis 7.2.17)

50 concurrent threads synchronized on `threading.Barrier(50)` against `limit = 10` on live Redis (`127.0.0.1:6379/db3`):
- **Non-atomic `GET` then `INCR`:** **22 Allowed / 28 Blocked** (**120% over-admission race-condition leak**).
- **All 6 atomic Redis / Lua limiters:** **10 Allowed / 40 Blocked** (0% leak).

---

## Round 4: Multi-Tier Locust Matrix (`loadtests/run_load_tests.py`, 2026-12-01, Live Redis 7.2.17)

Executed via `python loadtests/run_load_tests.py` (`RATEFORTRESS_LOADTEST_PORT=8001`, `USE_FAKE_REDIS=false`, `REDIS_HOST=127.0.0.1`, `REDIS_PORT=6379` against **live Redis `7.2.17` via Docker Compose** after `FLUSHDB`):

| Concurrency Tier | Backend | Throughput (req/s) | p50 Median (ms) | p95 Latency (ms) | p99 Latency (ms) | Fail Rate & Failure Breakdown |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **10 Users** | Memory | **26.2 req/s** | 2.0 ms | 4.0 ms | 7.0 ms | 0.0% |
| **100 Users** | Memory | **230.2 req/s** | 2.0 ms | 5.0 ms | 15.0 ms | 0.0% |
| **500 Users** | `redis_sync` (Live Redis) | **270.2 req/s** | 330.0 ms | 2,000.0 ms | 5,400.0 ms | 5.2% (`196` `status 0` event-loop stalls) |
| **500 Users** | `redis_async` (Live Redis) | **447.6 req/s** | 230.0 ms | 930.0 ms | 3,400.0 ms | 26.7% (`1,681` intentional `HTTP 503` shedding, `0` `status 0`) |
| **1,000 Users** | `redis_async` (Live Redis) | **910.2 req/s** | 180.0 ms | 2,000.0 ms | 4,400.0 ms | 36.8% (`4,179` `HTTP 503` + `575` `status 0` drops) |
| **1,500 Users** | `redis_async` (Live Redis) | **1,201.4 req/s** | 220.0 ms | 2,300.0 ms | 5,400.0 ms | 55.7% (`7,293` `HTTP 503` + `2,358` `status 0` drops) |

**Sync vs. Async Proof Under Live Redis:** Under FakeRedis (secondary baseline), `redis_sync` (`709.0 req/s`, `130.0 ms` p50) and `redis_async` (`711.0 req/s`, `130.0 ms` p50) appeared identical because FakeRedis performed no socket I/O. Against **live Redis over TCP**, synchronous Redis blocked Uvicorn's single event loop thread (`270.2 req/s`, `330 ms` p50, `196` `status 0` accept timeouts), while **`redis_async` delivered `447.6 req/s` (+65.7% throughput) and lower p50/p95 (`230 ms` / `930 ms`) with zero socket drops**. Furthermore, live Redis TCP latency pushed concurrent in-flight requests past `saturation_threshold=100`, exercising real `HTTP 503` Priority Request Queue shedding (`1,681` shed requests cleanly protected gateway responsiveness).

*(Secondary FakeRedis baseline: `10u: 26.1 req/s, 0% fail`; `100u: 224.0 req/s, 0% fail`; `500u sync: 709.0 req/s, 0% fail`; `500u async: 711.0 req/s, 0% fail`; `1000u: 825.0 req/s, 7.9%`; `1500u: 1,018.4 req/s, 23.3%`.)*

---

## Round 5: Week 9 Load Testing with k6, Locust, Spike & Soak Testing (2026-12-01, Live Redis 7.2.17)

Executed via `python loadtests/run_week9_tests.py` (`RATEFORTRESS_LOADTEST_PORT=8001`, `USE_FAKE_REDIS=false` against **live Redis `7.2.17` via Docker Compose**):

| Test Scenario / Load Pattern | Load Engine | Concurrency Profile | Throughput (req/s) | p50 Median (ms) | p95 Latency (ms) | p99 Latency (ms) | Fail Rate (%) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Ramping Comparison** | **k6 (Go Engine)** | 100 $\to$ 500 VUs ramp | **567.2 req/s** | **132.4 ms** | **419.0 ms** | **1,095.7 ms** | **26.9%** (`12,515` pass / `4,599` non-200/429 fails) |
| **Ramping Comparison** | **Locust (Python/Gevent)** | 100 $\to$ 500 users ramp | **767.1 req/s** | **110.0 ms** | **330.0 ms** | **480.0 ms** | **20.7%** (`4,620` intentional `HTTP 503` shedding, `0` `status 0`) |
| **Instant Spike Shock** | **k6 (Go Engine)** | 10 $\to$ 1,500 VUs instant | **4,752.4 req/s** | 0.0 ms* | 320.3 ms | 774.5 ms | **95.0%** (`7,083` pass / `135,969` fail) |
| **Sustained Soak Test** | **k6 (Go Engine)** | 120 VUs steady-state (`30s`) | **943.9 req/s** | **20.5 ms** | **64.4 ms** | **109.7 ms** | **0.0%** (`28,434`/`28,434` checks) |

\* *In k6, failed TCP connections (`status == 0`) record `0.0 ms` duration. In the Locust 100->500 ramp (`22,296` total requests), all `4,620` failures (`20.7%`) were intentional `HTTP 503` Priority Request Queue load-shedding responses (`462` `/health` + `952` `/api/expensive-endpoint` + `3,206` `/api/test`), with `0` socket errors.*
*(Secondary FakeRedis Week 9 baseline: k6 ramp `613.6 req/s, 0.0%`; Locust ramp `699.6 req/s, 0.0%`; k6 spike `5,750.3 req/s, 90.9%`; k6 soak `893.2 req/s, 0.0%`.)*

### Soak Testing Memory (`loadtests/results/soak_test_memory_timeline.csv`, 2026-12-01, Live Redis 7.2.17)

Tracking the full server process tree (parent venv launcher + child Uvicorn Python worker) with `psutil` over 29.5s at 120 VUs against live Redis:
- **RSS Start (`0.0s`)**: `84.94 MB` (`27` threads)
- **RSS Plateau (`2.0s`–`29.5s`)**: `101.54 MB` to `103.43 MB`, ending at `103.42 MB` (`26` threads) — bounded with zero memory leak (`+1.88 MB` across `27.5s` of steady 943.9 req/s load).

---

## Visual Benchmark Artifacts

1. Locust Concurrency Matrix (10 to 1,500 Users): `loadtests/results/load_test_latency_comparison.png`
2. Week 9 k6 vs. Locust Comparison: `loadtests/results/k6_vs_locust_comparison.png`
3. Week 9 Soak Test Memory Stability: `loadtests/results/soak_test_memory_stability.png`
