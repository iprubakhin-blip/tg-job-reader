# TGJob Portfolio Sprint Progress

Release **1.1.0** prepared on branch `sprint/portfolio-readiness` (PR #1; merge and GitHub Release
need owner approval; no `LICENSE` committed).
Started: 2026-11-30

## Status

| Phase | Status |
|---|---|
| 1 Repository audit and security | done |
| 2 Reliability | done (re-done in the pre-merge fixes below) |
| 3 Testing and CI | done (138 tests; coverage 75% complete project, 83% core) |
| 4 Demo Mode | done (P0 import defect fixed; real container runtime verified) |
| 5 Benchmarks | done (measured, unchanged) |
| 6 Portfolio presentation | done (license is a proposal only) |
| Pre-merge review fixes (reviewed commit `c7635ab`) | done — details below |

## Decisions

- Architecture preserved (gateway vs reader, SQLite, no generic RPC). No frontend, no new AI features.
- No `LICENSE` file until the owner picks MIT (proposed) or Apache-2.0.
- Coverage is reported twice. **Complete project** = everything in `src/tgjob`. **Core** = everything
  except the interactive CLI (`cli/*`) and the interactive Telegram login (`telegram/auth.py`). The
  Telethon adapter (`telegram/client.py`) is now INCLUDED in both (earlier sprint omitted it).
- Demo uses `APP_ENV=demo` + in-process `FakePublicTelegramReader`; demo image has no Telethon extra
  and Telethon is not added to it. Demo mode fails closed without service tokens.

## Pre-merge review fixes (reviewed commit `c7635ab33f8a1843046bd5dc00e1d0a8f7eb5fa2`)

### P0 — demo container could not start

- **Reproduced:** `uv sync --frozen --no-dev --no-editable` into a clean venv, then
  `import tgjob.reader_api.app` → `ModuleNotFoundError: No module named 'telethon'`
  (`app.py:33` imported `tgjob.telegram.client` unconditionally).
- **Fix:** `TelethonPublicReader` is imported inside the live (non-demo) branch of `create_app`.
  Dependency isolation unchanged: `Dockerfile.demo` still has no `reader` extra.
- **Regression tests:** `tests/integration/test_demo_isolation.py` (subprocess with `telethon`
  blocked: module import, demo `create_app` builds the fake reader, the live path needs Telethon only
  at runtime). All three failed before the fix and pass after.
- **Runtime proof:** built `Dockerfile.demo`, ran the real compose stack; `find_spec("telethon")` is
  `None` and no `TELEGRAM_*` variable exists in either container; the MCP e2e script passed.

### P1 — sync watermark

Findings reproduced by the new tests against the OLD logic (9 of 11 failed, including the
exhausted-budget case that lost id 1 and the shared-timestamp case that never converged):

1. Finishing a pending backfill with the budget exactly spent set `last_synced_at = now` without
   reading anything newer; posts older than the overlap window were skipped forever.
2. A timestamp-only checkpoint cannot represent albums/ties (many posts share one second), and the
   live adapter's `offset_date` is **exclusive** while the fake reader's `until` was inclusive, so ties
   were either lost (live) or re-read forever (fake).
3. An explicit historical `until` could regress or advance unrelated coverage.

Fix (architecture preserved; per-channel transaction kept, so state and rows commit atomically):

- Coverage is one proven interval `[coverage_start_at, last_synced_at]`. A fully read window
  `[since, until]` merges only if it overlaps/touches it; a disjoint newer window replaces it; a
  disjoint older window is ignored. Nothing is ever claimed over an unread gap.
- A truncated newest-first read stores `backfill_since_at/until_at` + `backfill_cursor_message_id`
  (lowest id ingested). Resume uses the exclusive id cursor, so ties are neither lost nor re-read.
- A run either resumes a relevant cursor or reads one new window (never both), so every run
  progresses. If a finished cursor does not yet satisfy the request, the run reports `partial`.
- `fetch_public_messages(..., before_message_id=None)`; `until` inclusive everywhere. Live adapter
  sends `offset_date = until + 1s` (Telegram dates have 1s resolution) and `offset_id` for resumes.
- FloodWait retry now resumes below the last ingested id instead of restarting the read.
- Alembic **0003**: adds the four columns, drops `history_checkpoint_at`, and forgets EVERY existing
  `last_synced_at` (the pre-0003 code, including 1.0.0, advanced it after truncated reads and
  historical windows too, so no old watermark is trustworthy). Next sync re-reads its window
  (bounded by `MAX_SYNC_DAYS`, idempotent). Tested with data; downgrade also forgets coverage.
- `until` in the future is clamped to "now" for coverage (the demo seed passes `now + 1h`), and
  incremental mode only uses `last_synced_at - overlap` when `coverage_start_at <= since`.
- If a username starts resolving to a different Telegram channel id, coverage/cursor are reset.
- `SYNC_OVERLAP_HOURS` must now be >= 1 (it is what absorbs clock skew and posts landing mid-read).
- The Telethon adapter counts delivered rows itself (`limit=None` + break) so rows dropped by its
  filters cannot make the sync's `limit+1` truncation probe report false completeness.

### Independent review of this change set

A fresh-context reviewer found two real blockers in my first implementation, both reproduced
with tests before fixing: (1) a future `until` pushed the watermark into the future and starved
incremental runs; (2) incremental mode ignored `coverage_start_at` and skipped gaps after a disjoint
window replaced coverage. Also fixed from that review: migration kept over-claimed watermarks;
channel-id reuse kept an old cursor; adapter page shrinkage; CI vacuous-pass risks (Gitleaks
commit count is now asserted equal to `git rev-list --all --no-merges --count`, `exec` failures fail the step,
all Trivy images report before failing); e2e wrong-token check now requires HTTP 401. A mutation
check (removing the `coverage_start_at` guard) makes the new test fail.

Tests: `tests/integration/test_sync_watermarks.py` (exhausted budget with new posts, tied boundary
timestamps, repeated truncated runs to completion, restart + interrupted run, failure mid-backfill,
FloodWait deferral, changing `since`, explicit `until` merge/no-regress/replace, historical window vs
gap, shutdown, mid-stream FloodWait resume), `tests/integration/test_telethon_pagination.py` (mocked
Telethon with exclusive `offset_id`/`offset_date`: inclusive `until`, id-only resume, since cutoff,
end-to-end sync over the live adapter with 7 same-second posts), `tests/integration/test_migration_0003.py`.

### P1 — real Docker + MCP end-to-end in CI

- `scripts/e2e_demo_mcp.py` uses the official `mcp` client (Streamable HTTP): initialize, tools/list
  (exactly the 14 allowed tools), tools/call for health, channels, search, `limit=1` pagination
  (no repeats, same order as the unpaginated query), repost detection, forged cursor rejected,
  private invite link rejected, sync start + status (`completed`, 0 failed). Unauthorised access:
  raw 401 for missing/wrong bearer and a real MCP client that cannot initialize with a wrong token.
- CI job `demo-e2e`: `docker compose up --build -d`, Telethon/`TELEGRAM_*` absence check, bounded
  readiness wait, the script, container logs on failure, `docker compose down -v` (`if: always()`).

### P2 — security and coverage

- Public gateway `/ready` now returns only `{status, service, version}` (503 + same shape when the
  reader is down); the reader's detailed `/ready` is behind the bearer token (tested 401 anonymous).
  Auth middlewares now open only in `development`/`test`; `demo` and `production` fail closed
  (settings validation requires the demo tokens).
- CI job `secret-scan`: Gitleaks v8.30.1 over the full history (`fetch-depth: 0`, `--log-opts=--all`).
  Local run: 2 commits scanned before this commit, no leaks.
- CI job `images`: Trivy 0.76.2, `--severity HIGH,CRITICAL --ignore-unfixed --exit-code 1`, plus an
  informational full inventory. **First local scan found a real HIGH** (`libzstd1`,
  CVE-2026-124851, fixed in `1.5.7+dfsg-1+deb13u1`) in all three images; fixed by
  `apt-get upgrade` in each Dockerfile, rescan: 0 fixable HIGH/CRITICAL. Remaining, not suppressed:
  53 Debian HIGH/CRITICAL with no upstream fix (46 `affected`, 7 `fix_deferred`).
- Meaningful critical-path tests added instead of padding: Telethon trust boundary
  (`tests/unit/test_telethon_boundaries.py`: users/private channels/invites rejected before any
  lookup, error mapping, no raw error leakage), gateway tool routing and server-side clamps
  (`tests/unit/test_gateway_tools.py`), reader client error sanitising
  (`tests/unit/test_reader_client.py`), HTTP surface (`tests/security/test_http_surface.py`).

## Earlier phases (unchanged facts)

- Phase 1: pip-audit findings (certifi, filelock, msgpack, pyasn1, pyjwt) fixed through
  `[tool.uv] constraint-dependencies`; `.dockerignore` hardened; no secrets in history.
- Phase 5: see `BENCHMARKS.md` (i5-9600KF, 15.9 GiB RAM, Windows 10, Python 3.14.3).
- Phase 6: README reworked around **TGJob — Secure MCP Data Connector for AI Agents**.

## Verified results (local, this branch state)

```
ruff check src tests migrations scripts     # pass
ruff format --check ...                     # pass (85 files)
mypy src                                    # pass (57 files)
pytest --cov                                # 138 passed
coverage report (complete project)          # 75%  (gate 70)
coverage report --omit cli,auth (core)      # 83%  (gate 80)
alembic upgrade head / check / downgrade base / upgrade head   # pass (0001 -> 0003)
pip-audit runtime (uv export --extra reader) # No known vulnerabilities found
pip-audit dev                               # No known vulnerabilities found
gitleaks git --log-opts=--all               # no leaks found (2 commits, pre-commit)
trivy image (mcp, reader, demo)             # 0 fixable HIGH/CRITICAL
docker compose demo up --build + scripts/e2e_demo_mcp.py   # passed, then down -v
```

GitHub Actions results for the pushed commit are recorded in the PR, not here.

## Remaining risks

- **High (operational, not a code defect):** the production Telegram session is a full account
  credential. Demo does not change that.
- **Medium:** the live `iter_messages` pagination is verified against a mock that mirrors the documented
  Telethon/Telegram semantics (exclusive `offset_id`/`offset_date`), not against real Telegram. A live,
  opt-in test (`@pytest.mark.live_telegram`) has not been run.
- **Medium:** local clock vs Telegram server time. Coverage never extends past the local "now" at read
  start; posts that land within the skew window are re-read thanks to the overlap (>= 1h enforced).
  Skew larger than `SYNC_OVERLAP_HOURS` could still skip posts, so keep the host clock on NTP.
- **Medium:** the adapter stops at the first message older than `since`, which assumes dates rise
  with ids. True for broadcast channels; imported history in megagroups could violate it.
- **Medium:** a relevant pending cursor is resumed before the current window, so a very large
  backfill delays brand-new posts until it finishes (each run is bounded and reported `partial`).
- **Low:** if a username is re-assigned to another channel, previously stored messages keep the same
  DB channel row; only coverage/cursor are reset.
- **Low:** one contiguous coverage interval per channel; disjoint windows are re-read by design.
- **Low:** 53 Debian base-image HIGH/CRITICAL findings have no upstream fix yet (informational in CI).
- **Low:** `error_code` is shown as `[REDACTED]` in structured logs (log redactor matches `code`);
  cosmetic, not changed here.
- **Low:** the 75% complete-project figure includes untested interactive login/CLI by design.

## Next actions for owner

1. Review PR #1; do **not** merge until you approve.
2. Choose a license (MIT proposed).
3. Optionally run the opt-in live Telegram check against a throwaway public channel.
