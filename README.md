# RateFortress — Distributed Rate Limiting Engine

[![Test Suite & Quality](https://github.com/koi-bito/RateFortress/actions/workflows/test.yml/badge.svg)](https://github.com/koi-bito/RateFortress/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Python: 3.11+](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](https://www.python.org/)
[![Redis: 7.2](https://img.shields.io/badge/redis-7.2--alpine-red.svg)](https://redis.io/)
[![Docker](https://img.shields.io/badge/docker-compose%20ready-blue.svg)](https://www.docker.com/)

I built RateFortress to understand how rate limiting works at the systems level, from basic Python logic up to distributed Redis backends. I wanted to see the race conditions, memory footprints, and latency differences by writing and testing each algorithm myself. It provides rate limiting algorithms with FastAPI middleware, Redis Lua scripts, and observability tools.

---

## 🏛️ System Architecture

![RateFortress Architecture](docs/architecture.svg)

---

## 💡 What It Does & Key Capabilities

- I implemented six algorithms from scratch in Python and Redis Lua: Fixed Window Counter, Sliding Window Log, Sliding Window Counter, Token Bucket, Leaky Bucket, and GCRA.
- I wrote atomic Redis Lua scripts for the distributed versions so concurrent requests cannot race between reading and writing counters.
- I exposed the logic through both FastAPI ASGI middleware and a gRPC microservice.
- I added a route trie for prefix matching, API key tiers with multipliers, compound keys combining IP and path, and standard HTTP rate limit headers.
- I built a priority queue with load shedding to drop free traffic early with HTTP 503 when the server gets saturated, protecting paid requests.
- I set up health check endpoints, a circuit breaker that fails open when Redis is down, and signal handling for SIGTERM and SIGINT to drain active requests.
- I created an admin dashboard at /admin to manage keys and a comparison endpoint at /compare to evaluate all algorithms side by side.
- I wired up Prometheus metrics, Loki logging, and OpenTelemetry tracing so I can inspect latency attribution.

---

## 📊 Empirical Benchmarks & Performance Matrix

Measured on **2026-12-01** on `Windows-11-10.0.26300-SP0 (AMD64)`, `Python 3.13.13`, `Docker Desktop 29.9.3`, against **live Redis `7.2.17` (`redis:7.2-alpine`) via Docker Compose** (`benchmarks/run_redis_benchmark.py` with `USE_FAKE_REDIS=false` over the Linux Docker bridge `redis:6379`, plus a 50-thread `ThreadPoolExecutor` concurrency stress harness against `127.0.0.1:6379`, limit = 10):

> Note: From the Windows host across Docker Desktop's WSL2 TCP port-forwarding (`127.0.0.1:6379`), sequential 10,000-request throughput measured `1,315`–`1,418 req/s`; inside the container bridge (`ratefortress-app` $\to$ `redis:6379`) it measured `4,331`–`4,729 req/s` (`~0.21 ms` RTT, still higher than in-process FakeRedis's `5,956`–`14,389 req/s` because FakeRedis has zero kernel TCP syscall or AOF persistence overhead). See [BENCHMARKS.md](BENCHMARKS.md) for both datasets.

| Algorithm Implementation | Storage Backend | Atomicity Model | Throughput (Live Redis Bridge) | 50-Thread Concurrent Stress (Limit=10) | Over-Admission Leak? | Memory Footprint (Per User) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Sliding Window Counter | Live Redis 7.2 Key-Value | Atomic Lua Script | 4,729 req/s | 10 Allowed / 40 Blocked | 0% (Zero) | O(1) (2 counters) |
| Fixed Window Counter | Live Redis 7.2 (`INCR` + `EXPIRE`) | Redis Atomic `INCR` | 4,664 req/s | 10 Allowed / 40 Blocked | 0% (Zero) | O(1) (1 counter) |
| GCRA (Cell Rate) | Live Redis 7.2 String | Atomic Lua Script | 4,640 req/s | 10 Allowed / 40 Blocked | 0% (Zero) | O(1) (single TAT value) |
| Leaky Bucket | Live Redis 7.2 Hash (`HMGET`/`HSET`) | Atomic Lua Script | 4,634 req/s | 10 Allowed / 40 Blocked | 0% (Zero) | O(1) (queue depth) |
| Token Bucket | Live Redis 7.2 Hash (`HMGET`/`HSET`) | Atomic Lua Script | 4,556 req/s | 10 Allowed / 40 Blocked | 0% (Zero) | O(1) (tokens + time) |
| Sliding Window Log | Live Redis 7.2 Sorted Set (`ZSET`) | Atomic Lua Script | 4,331 req/s | 10 Allowed / 40 Blocked | 0% (Zero) | O(N) (timestamps) |

Full benchmark and load test results (live Redis via Docker Compose + secondary FakeRedis baseline) are in [BENCHMARKS.md](BENCHMARKS.md).

---

## 📁 Repository Structure

```
ratefortress/
├── ratefortress/
│   ├── algorithms/     # Core algorithms (Fixed, Sliding Log, Sliding Counter, Token, Leaky, GCRA)
│   ├── middleware/     # FastAPI middleware, EndpointTrie, CircuitBreaker, key management
│   ├── api/            # Gateway routes, admin endpoints, and /compare engine
│   ├── grpc_service/   # gRPC service implementation
│   ├── monitoring/     # Prometheus metrics, JSON logging, OpenTelemetry tracing
│   └── storage/        # Redis connection pools and atomic Lua scripts
├── proto/              # Protocol Buffers definitions
├── templates/          # HTML templates for comparison and admin dashboard
├── tests/              # 218 automated tests covering algorithms, concurrency, and routes
├── benchmarks/         # Benchmark scripts and boundary reproducers
├── loadtests/          # Locust and k6 load testing scripts
├── monitoring/         # Grafana dashboard provisioning, Prometheus, and Promtail configs
├── docs/               # System design notes, runbooks, and architectural docs
├── render.yaml         # Render deployment config
├── railway.json        # Railway deployment config
├── docker-compose.yml  # Local stack orchestration
├── Dockerfile          # Python 3.13 image definition
├── requirements.txt    # Project dependencies
├── LEARNINGS.md        # Daily engineering log
├── BENCHMARKS.md       # Benchmark results and analysis
└── building_plan.md    # Development plan and milestone log
```

---

## 🚦 Status & Milestones

- Current Status: Complete — Days 1 to 143.
- Test Suite Status: 218 automated tests passing (`pytest -v --tb=short` on 2026-12-01, Python 3.13.13, live Redis `7.2.17` via Docker Compose with `USE_FAKE_REDIS=false`).

---

## ⚡ Quickstart

### 1. Run Complete Observability Stack (Docker Compose)

```bash
docker-compose up -d
```
- RateFortress API Gateway: `http://localhost:8000`
- Algorithm Comparison Dashboard: `http://localhost:8000/compare`
- Prometheus Telemetry: `http://localhost:9090`
- Grafana Live Dashboards: `http://localhost:3000` (User: `admin` / Password: `admin`)
- Loki Log Aggregation: `http://localhost:3100`

### 2. Local Python Environment Setup

```bash
# Clone repository
git clone https://github.com/koi-bito/RateFortress.git
cd RateFortress

# Setup virtual environment
python -m venv ratefortress_env
source ratefortress_env/bin/activate  # Windows: ratefortress_env\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 3. Run Automated Test Suite (218 Tests)

```bash
pytest -v
```

### 4. Run Live Algorithm Comparison Engine

```bash
# Start gateway
uvicorn ratefortress.api.main:app --port 8000

# JSON API
curl "http://localhost:8000/compare?users=100&requests_per_user=50&window=10&pattern=skewed"

# Web Browser Interactive Dashboard
# Open http://localhost:8000/compare in any browser to view comparative charts and tables.
```

### 5. Run Live Deployment Smoke Test

```bash
python scripts/smoke_test_deployment.py --url http://localhost:8000
```

### 6. Run Zero-Downtime Blue-Green Cutover Simulation

```bash
python scripts/blue_green_deploy.py --requests 100
```

---

## 🎯 What This Project Demonstrates (Resume Bullet Points)

This project shows that I can design and build backend systems from first principles without relying on high-level abstractions. I wrote the core data structures and rate limiters myself, diagnosed and fixed multi-threaded race conditions using Redis Lua scripts, and wired everything into an ASGI gateway with load shedding and circuit breaking. I also set up metrics, tracing, structured logs, and Docker environments, so I know how these pieces behave under real load.

---

## ⚠️ Known Limitations

This implementation is intentionally scoped to a single-region deployment. Multi-datacenter quota synchronization across global regions and production traffic replay datasets were kept out of scope to focus on core rate-limiting algorithms, Redis Lua atomicity, and local gateway latency.

---

## 📜 Documentation Links

- [System Architecture Diagram](docs/architecture.svg)
- [Algorithmic Tradeoffs Matrix](docs/tradeoffs.md)
- [System Design Mock Interview Guide & Defense](docs/interview_prep_and_defense.md)
- [Demo Video Script & Public Launch Walkthrough](docs/demo_script_and_walkthrough.md)
- [Production Cloud Deployment Guide](docs/cloud_deployment_guide.md)
- [Incident Response & Rollback Runbook](docs/runbook.md)
- [Empirical Benchmarks & Concurrency Analysis](BENCHMARKS.md)
- [Daily Engineering Log](LEARNINGS.md)
