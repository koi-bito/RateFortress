# ADR-001: Choosing Token Bucket and GCRA as Default Algorithms

- **Status:** Accepted
- Date: 2026-10-30
- Author: Solo Developer

---

## 1. Context and Problem Statement

An API gateway needs to protect downstream services from spikes and abusive scrapers without punishing legitimate users who load a page and trigger several requests at once.

I evaluated the algorithms against four requirements:
1. Low evaluation latency: under 1.5 ms on Redis and under 1 microsecond in local memory.
2. Low memory usage: O(1) space per client, keeping key sizes around 150 bytes so Redis memory does not explode under millions of active keys.
3. Burst tolerance: allowing brief bursts for page loads while holding the long-term consumption to a steady rate.
4. Variable request costs: supporting heavier endpoints that consume multiple units of quota in one call.

---

## 2. Decision

I chose Token Bucket as the default rate limiting algorithm for RateFortress routes, with GCRA (Generic Cell Rate Algorithm) as the alternative when Redis memory is at a premium.

All routes use Token Bucket unless specifically configured otherwise in the endpoint trie.

---

## 3. Alternatives Considered

### Alternative 1: Fixed Window Counter
Fixed Window divides time into fixed blocks (such as 00:00 to 00:59) and increments a counter. I rejected it because of the 2x boundary spike problem: a user can send their full limit right at 00:59 and another full limit at 01:00, allowing double the allowed quota in two seconds.

### Alternative 2: Sliding Window Log
Sliding Window Log stores every request timestamp in a Redis sorted set (ZSET) and trims old timestamps. I rejected it as a default because of high memory usage. At 100 requests per minute per user, each user takes over 7 KB of RAM. Across millions of keys, that turns into tens of gigabytes of Redis memory, and sorting operations scale with window size rather than running in constant time.

### Alternative 3: Sliding Window Counter
Sliding Window Counter estimates current volume by blending the current window count with a weighted slice of the previous window. It only takes around 150 bytes per user, but it is an approximation that assumes requests in the previous window were evenly spread.

### Alternative 4: Leaky Bucket
Leaky Bucket processes requests at a constant leak rate. I decided against it as the default because it allows zero bursts. If an idle client opens several parallel connections to fetch page assets, Leaky Bucket throttles them immediately even though they used no prior bandwidth.

---

## 4. Benchmark Results

Measured on **2026-12-01** (`Windows-11-10.0.26300-SP0 AMD64`, `Python 3.13.13`, `Docker Desktop 29.9.3`, **live Redis `7.2.17` via Docker Compose** over the Linux Docker bridge `redis:6379` via `benchmarks/run_benchmark.py` and `benchmarks/run_redis_benchmark.py`; per-key byte sizing remains theoretical — **NOT VERIFIED** via Redis `MEMORY USAGE`):

| Algorithm | Local Python Throughput | Live Redis Throughput (Bridge / Host) | Memory / Key | Exactness | Bursts Allowed? |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **GCRA** | **1,580,128 req/s** | **4,640 req/s** (`1,418` host) | ~124 B (est., NOT VERIFIED) | Exact | Yes (Bounded) |
| **Token Bucket** | **648,189 req/s** | **4,556 req/s** (`1,384` host) | ~144 B (est., NOT VERIFIED) | Exact | Yes (Bounded) |
| **Sliding Window Counter** | 791,027 req/s | **4,729 req/s** (`1,417` host) | ~150 B (est., NOT VERIFIED) | Approx (±5%) | Yes (Smoothed) |
| **Fixed Window** | 1,249,297 req/s | **4,664 req/s** (`1,366` host) | ~112 B (est., NOT VERIFIED) | Exact | Flawed ($2\times$) |
| **Sliding Window Log** | 1,316,829 req/s | **4,331 req/s** (`1,315` host) | ~7,300 B (est., NOT VERIFIED) | Exact | Strict |

GCRA executes slightly faster than Token Bucket (`4,640` vs `4,556 req/s` in live Redis; `1,580,128` vs `648,189 req/s` in local Python) because it updates only a single timestamp (the theoretical arrival time) instead of refilling and decrementing token counts. Token Bucket remains the default for developer usability, since remaining tokens directly map to the `X-RateLimit-Remaining` header. *(Secondary FakeRedis baseline: GCRA `7,202`, SWC `7,329`, Fixed `14,389`, Token `6,621`, Leaky `6,200`, SWL `5,956 req/s`.)*

---

## 5. Consequences & Operational Notes

- Predictable memory: Theoretical Redis object sizing is ~144 bytes per key for Token Bucket (~2.16 GB for 10M keys with 50% fragmentation buffer; **NOT RE-VERIFIED** on live Redis 7).
- Constant time evaluation: Both Token Bucket and GCRA run in O(1) arithmetic operations inside single Redis Lua executions.
- Variable costs: Deducting multiple tokens for an expensive route requires only a single decrement parameter.
- Downstream protection: If a bucket has a capacity of 100, a client can dump 100 calls in milliseconds. To protect fragile downstream services, I recommend using shorter refill intervals (such as 10 tokens per second with a burst of 15) rather than large minute-long windows.
- Clock synchronization: Both algorithms currently pass Python `time.time()` from the gateway into `ARGV[3]` (`ratefortress/algorithms/redis_gcra.py`, `ratefortress/algorithms/redis_token_bucket.py`) rather than calling `redis.call('TIME')`, so gateway hosts must keep NTP synchronized (or switch Lua timestamps to `redis.call('TIME')` if strict single-clock authority is needed).
