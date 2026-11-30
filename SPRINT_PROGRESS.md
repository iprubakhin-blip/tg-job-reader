# TGJob Portfolio Sprint Progress

Branch: `sprint/portfolio-readiness` (not merged, no GitHub release).
Started: 2026-11-30

## Status

| Phase | Status |
|---|---|
| 1 Repository audit and security | done |
| 2 Reliability | done |
| 3 Testing and CI | done (coverage 81% on core modules) |
| 4 Demo Mode | done |
| 5 Benchmarks | done (measured) |
| 6 Portfolio presentation | done (license is a proposal only) |
| Independent review | done — remaining risks below |

## Decisions

- Architecture preserved (gateway vs reader, SQLite, no generic RPC).
- No `LICENSE` file until the owner picks MIT (proposed) or Apache-2.0.
- Coverage denominator omits CLI, interactive `telegram/auth.py`, and Telethon `client.py`.
- Truncated sync does **not** advance `last_synced_at`; it stores `history_checkpoint_at` (Alembic 0002) and resumes older history on the next run.
- Demo uses `APP_ENV=demo` + in-process `FakePublicTelegramReader`; demo image has no Telethon extra.

## Phase 1 — findings

- Git history is a single initial commit; no `.env` / `*.session` / `*.db` tracked.
- Baseline: ruff/mypy clean; 53 tests passing; overall coverage 62% before sprint tests.
- `pip-audit` (full env): certifi, filelock, msgpack, pyasn1, pyjwt. All transitive.
  - Runtime: certifi (httpx), pyasn1 (telethon/rsa), pyjwt (mcp).
  - Dev-only: filelock, msgpack (pip-audit/cachecontrol).
- Constraints in `pyproject.toml` `[tool.uv] constraint-dependencies`; lock updated.
- Re-audit after lock: **no known vulnerabilities** on runtime and dev requirement graphs.
- `.dockerignore` now also excludes `*.session-journal`, `*.sqlite3`, WAL/SHM.

## Phase 2 — sync

**Defect:** `_sync_channel` set `last_synced_at = utc_now()` after any completed channel fetch, including truncated newest-first runs and historical windows with explicit `until`. Incremental `effective_since = last_synced_at - overlap` then skipped unfetched older posts and the gap `(until, now-overlap]`.

**Fix:** `history_checkpoint_at` + resume fetch with `until=checkpoint`. Complete windows set `last_synced_at` to `request.until or utc_now()`.

**Tests:** `tests/integration/test_sync_watermarks.py` (truncation continuation, historical until, incremental new posts, interrupted recovery, short FloodWait sleep/retry). Fake reader now yields **newest-first** like Telethon.

**Liveness:** reader `/health` vs `/ready` (503 if SQLite fails). Docker HEALTHCHECK uses `/ready`. Gateway `/ready` probes the reader; `/health` stays public.

## Phase 3

- 63 tests passing.
- Core coverage 81% (`--cov-fail-under=80`).
- CI: image builds (mcp/reader/demo), secret grep on tracked files, split pip-audit, Dependabot.
- MCP smoke: `tests/integration/test_demo_mcp_smoke.py` (synthetic, no Telegram).

## Phase 4

- `docker-compose.demo.yml`, `Dockerfile.demo`, `src/tgjob/demo/*`.
- Default demo tokens are labeled not-for-production.

## Phase 5

See `BENCHMARKS.md`. Hardware: i5-9600KF, 15.9 GiB RAM, Windows 10, Python 3.14.3.

## Phase 6

README reworked around **TGJob — Secure MCP Data Connector for AI Agents**. Operational sections kept.

## Independent review (remaining risks)

- **High (operational, not a code defect):** production Telegram session remains a full account credential. Demo does not change that.
- **Medium:** during truncated backfill, brand-new posts wait until the checkpoint is cleared (documented limitation). Dual-phase fetch in one run was avoided to prevent checkpoint corruption.
- **Medium:** `telegram/client.py` and interactive auth still have low test coverage (live/network). AST security tests still ban write/dialog APIs.
- **Low:** gateway `/ready` uses a broad `except Exception` if the reader is down.
- **Low:** `mcp.call_tool` is only lightly exercised; REST+ASGI smoke covers search/reposts/tools list.
- Docker image builds were not executed on this Windows workspace (CI job added).

## Tests executed (local)

```
uv run ruff check src tests migrations   # pass
uv run ruff format --check src tests migrations
uv run mypy src                          # pass
uv run pytest --cov --cov-fail-under=80  # 63 passed, 81.06%
uv run alembic upgrade/downgrade/upgrade # 0001+0002
uv export … && pip-audit -r runtime/dev  # no vulns
uv run python scripts/benchmark_search.py
```

## Next actions for owner

1. Review this branch; do **not** merge until you approve.
2. Choose a license (MIT proposed).
3. Optional: run `docker compose -f docker-compose.demo.yml up --build` on a machine with Docker.
4. Push the branch and open a PR when you want CI on GitHub.
