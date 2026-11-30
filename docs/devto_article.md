---
title: "Which Rate Limiting Algorithm Should You Actually Use? Empirical Python & Live Redis 7.2 Benchmarks"
published: true
description: "Empirical benchmarks comparing Fixed Window, Sliding Window Log, Sliding Window Counter, Token Bucket, Leaky Bucket, and GCRA in Python 3.13 and live Redis 7.2.17."
tags: python, architecture, redis, performance
series: "Distributed Systems from First Principles"
canonical_url: "https://koi-bito.github.io/posts/rate-limiting-algorithms-benchmark"
---

# Which Rate Limiting Algorithm Should You Actually Use? Empirical Python & Live Redis 7.2 Benchmarks

Every backend engineer eventually implements rate limiting. Most start with a simple Redis GET and INCR.

When traffic surges, three problems emerge:
1. Race conditions: Concurrent requests slip through between checking the counter and incrementing it, admitting twice the allowed quota.
2. Boundary spikes: Users send their full quota at 11:59:59 and another full quota at 12:00:01, hitting the database with double the expected traffic.
3. Event loop stalls: In async Python frameworks like FastAPI, synchronous Redis socket operations block the single event loop thread.

To test these tradeoffs with real numbers, I spent several weeks building RateFortress, a distributed rate limiting engine in Python, Redis, and Lua, tested with Locust and k6.

Here are the concrete findings.

---

## The Contenders at a Glance

I implemented and benchmarked five foundational algorithms plus GCRA:
1. Fixed Window Counter: Counts requests per time window (such as 1 minute). Allows 2x traffic spikes right at the window boundary.
2. Sliding Window Log: Stores an exact timestamp for every request in a deque or Redis Sorted Set. High memory consumption (O(N) timestamps per client).
3. Sliding Window Counter: Blends previous and current window counts to approximate a rolling window. Smooths boundaries with constant O(1) memory.
4. Token Bucket: Holds tokens and refills at a constant rate; requests consume tokens. Allows short, controlled bursts while capping sustained throughput.
5. Leaky Bucket: Requests enter a buffer and leak out at a uniform rate. Eliminates downstream spikes, but completely rejects client bursts.
6. GCRA (Generic Cell Rate Algorithm): Calculates a single Theoretical Arrival Time instead of tracking floating-point tokens.

---

## 1. Pure In-Memory Speed

Measured on **2026-12-01** (`Windows-11-10.0.26300-SP0 AMD64`, `Python 3.13.13`, pure Python) via `benchmarks/run_benchmark.py` (10,000 requests across 100 clients):

```
Algorithm                 Throughput (req/s)   Elapsed (s)   Per-User Memory
GCRA (Cell Rate)          1,580,128 req/s      0.0063s       O(1) (Single TAT timestamp)
Sliding Window Log        1,316,829 req/s      0.0076s       O(N) (Timestamps)
Fixed Window Counter      1,249,297 req/s      0.0080s       O(1) (Counter + epoch)
Leaky Bucket              857,846 req/s        0.0117s       O(1) (Virtual math)
Sliding Window Counter    791,027 req/s        0.0126s       O(1) (2 counters)
Token Bucket              648,189 req/s        0.0154s       O(1) (Tokens + timestamp)
```

In memory, every algorithm runs in microseconds. However, in-memory state cannot scale across multiple API containers behind a load balancer.

---

## 2. Distributed Redis: Why Lua Scripting Matters

Measured on **2026-12-01** (`Windows-11-10.0.26300-SP0 AMD64`, `Python 3.13.13`, `Docker Desktop 29.9.3`, **live Redis `7.2.17` via Docker Compose** over the Linux Docker bridge `redis:6379` with `USE_FAKE_REDIS=false` via `benchmarks/run_redis_benchmark.py`; secondary FakeRedis baseline in parentheses):
- Redis Sliding Window Counter (Lua): `4,729 req/s` (`2.1147s`; FakeRedis `7,329 req/s`)
- Redis Fixed Window (`INCR`/`EXPIRE`): `4,664 req/s` (`2.1442s`; FakeRedis `14,389 req/s`)
- Redis GCRA (Lua): `4,640 req/s` (`2.1552s`; FakeRedis `7,202 req/s`)
- Redis Leaky Bucket (Lua): `4,634 req/s` (`2.1578s`; FakeRedis `6,200 req/s`)
- Redis Token Bucket (Lua): `4,556 req/s` (`2.1951s`; FakeRedis `6,621 req/s`)
- Redis Sliding Window Log (Lua): `4,331 req/s` (`2.3091s`; FakeRedis `5,956 req/s`)

### The 50-Thread Race Condition Test (2026-12-01, Live Redis 7.2.17)
When 50 concurrent threads synchronized on `threading.Barrier(50)` simultaneously claimed quota against a limit of 10 on live Redis (`127.0.0.1:6379/db3`):
- Non-atomic Redis `GET` then `INCR`: Admitted 22 requests, blocked 28 (120% over-admission leak; FakeRedis with 1ms yield: 50 allowed).
- Atomic Lua scripts (`EVALSHA`): Admitted exactly 10 requests and blocked 40 (0% leak).

Because Redis processes Lua scripts atomically within its single execution loop, token checks, refills, and decrements occur in an isolated step.

---

## 3. The Async Win: Preventing Event-Loop Starvation

Direct 500-user Locust comparison against **live Redis `7.2.17` via Docker Compose** (`loadtests/run_load_tests.py`, 2026-12-01):
- `500users_sync`: `270.2 req/s`, `330.0 ms` p50, `2,000.0 ms` p95, `5.2%` fail (`196` `status 0` stalls)
- `500users_async`: `447.6 req/s` (**+65.7% throughput**), `230.0 ms` p50, `930.0 ms` p95, `26.7%` fail (`1,681` intentional `HTTP 503` shedding responses, `0` socket drops)

Using `redis.asyncio` prevents synchronous Redis socket I/O from blocking Uvicorn's async event loop thread under concurrent load.

---

## 4. The Decision Cheat Sheet

- Building a Developer API or CLI? Pick Token Bucket or GCRA. Developers fire requests in bursts when loading dashboard widgets, so they should not be penalized for idle intervals.
- Protecting Login or Payment Endpoints? Pick Sliding Window Log. Eliminates boundary gaps completely. The memory cost is small for low-frequency sensitive endpoints.
- Running a High-Volume Public Gateway? Pick Sliding Window Counter. Delivers smooth boundary protection with constant O(1) RAM.
- Fronting a Fragile Legacy Database? Pick Leaky Bucket. Forces incoming bursts into a predictable, constant outflow.

---

## Source Code & Benchmarks

- GitHub Repository: https://github.com/koi-bito/RateFortress
- Full Benchmark Report: https://github.com/koi-bito/RateFortress/blob/main/BENCHMARKS.md
