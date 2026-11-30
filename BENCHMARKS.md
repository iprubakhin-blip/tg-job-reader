# Benchmarks

Measured 2026-11-30 on a single developer workstation. Numbers are not estimates.

## Hardware

| Item | Value |
|---|---|
| CPU | Intel Core i5-9600KF @ 3.70 GHz (6 cores) |
| RAM | 15.9 GiB |
| OS | Windows 10, AMD64 |
| Python | 3.14.3 |
| Database | SQLite WAL + FTS5 `unicode61` (same schema as production) |

Reproduce:

```bash
uv run python scripts/benchmark_search.py --json-out .tmp/benchmarks.json
```

The script builds a throwaway SQLite file per size, bulk-inserts synthetic job posts (with FTS
triggers), then runs 40 FTS queries for `Angular NestJS` at `limit=20`.

## Results

| Messages | Ingest | Ingest rate | Search p50 | Search p95 | SQLite size |
|---|---|---|---|---|---|
| 10,000 | 1.10 s | 9,062 msg/s | 7.8 ms | 9.0 ms | 12.0 MiB |
| 50,000 | 5.58 s | 8,953 msg/s | 29.0 ms | 34.4 ms | 35.8 MiB |
| 100,000 | 11.15 s | 8,972 msg/s | 54.0 ms | 58.9 ms | 61.9 MiB |
| 500,000 | 55.38 s | 9,028 msg/s | 260.3 ms | 268.4 ms | 297.4 MiB |

Search latency grows roughly linearly with corpus size for this unselective term (almost every
row matches `Angular`). Selective phrases in the integration tests are faster. Ingest rate stayed
near 9k messages/s across sizes, including FTS index maintenance.

## What this does not measure

- Live Telegram MTProto fetch (network/FloodWait bound).
- Concurrent MCP clients.
- Disk on Linux/ext4 vs this NTFS workstation.
- Cold cache after process restart (SQLite page cache is hot within each size run).
