# TGJob — Secure MCP Data Connector for AI Agents

[![CI](https://github.com/iprubakhin-blip/tg-job-reader/actions/workflows/ci.yml/badge.svg)](https://github.com/iprubakhin-blip/tg-job-reader/actions/workflows/ci.yml)

Read-only public Telegram channel index with a **split-trust MCP gateway**. Agents search a
local SQLite/FTS5 cache; only the isolated reader process ever holds Telethon, `api_hash`, or
`telegram.session`. No message sending, no private chats, no generic Telegram RPC.

**Version 1.1.0** (portfolio release). CI on every push: **138 tests**, **75%** complete-project /
**83%** core coverage, `pip-audit`, full-history Gitleaks, three Docker image builds, Trivy
(fixable HIGH/CRITICAL fail), and real Docker Compose + MCP protocol smoke
(`scripts/e2e_demo_mcp.py`). Changelog: [CHANGELOG.md](CHANGELOG.md).

## Why it exists

MCP clients need **bounded, allowlisted tools** over public job-channel text without inheriting
a full Telegram account. TGJob is the connector: curated registry, conservative sync,
HMAC-signed cursors, and a gateway that cannot import Telethon.

## Architecture and trust boundary

```mermaid
flowchart LR
  C[MCP client] -->|HTTPS + MCP bearer| G[MCP gateway<br/>no Telethon / session / api_hash]
  subgraph Backend[private backend network]
    G -->|HTTP + reader bearer| R[Reader<br/>allowlisted REST]
    R --> D[(SQLite WAL + FTS5)]
    R --> S[(Telethon session)]
  end
  R -->|MTProto reads| T[Public Telegram channels]
```

Details: [ARCHITECTURE.md](ARCHITECTURE.md). Threat model: [SECURITY.md](SECURITY.md).

## Engineering highlights (verified in-repo)

- Gateway Docker image installs **no** `reader` extra and receives **no** `TELEGRAM_*` env.
- Reader is not published; Compose uses an internal backend network plus a reader-only egress.
- Sync coverage: a watermark (`coverage_start_at..last_synced_at`) only advances over an interval
  that was fully read; truncated reads leave a resumable **message-id cursor** (timestamps tie
  inside albums). Regression tests: `tests/integration/test_sync_watermarks.py`,
  `tests/integration/test_telethon_pagination.py` (mocked Telethon `offset_id`/`offset_date`).
- The gateway's public `/health`, `/ready` and `/version` return only `{status, service, version}`;
  detailed diagnostics (`telegram_health`, reader `/ready`) require the bearer token.
- Demo containers contain no Telethon and no `TELEGRAM_*`; CI proves it and then drives the stack
  with a real MCP client.
- Exact SHA-256 repost detection, FTS any/all/phrase filters, HMAC cursors.
- `pip-audit` constraints on `certifi`, `filelock`, `msgpack`, `pyasn1`, `pyjwt`.

## One-command demo (no Telegram credentials)

Public demo tokens are **not production secrets**. They exist so the stack starts without `.env`.
Demo mode still fails closed: the reader and gateway refuse to start without tokens.

```bash
docker compose -f docker-compose.demo.yml up --build
```

Gateway: `http://127.0.0.1:8000/mcp` with `Authorization: Bearer demo-mcp-token-not-for-production`.
Synthetic channels (`angularjobs`, `nodejobs`, `pythonjobs`, …) are seeded on first boot.

Compose also reads a local `.env`; if you have one, its `READER_INTERNAL_TOKEN`,
`CURSOR_SIGNING_SECRET` and `MCP_AUTH_TOKEN` win over the demo defaults. Export the three demo values
in your shell (shell variables win over `.env`) or use a clean checkout.

Verify a running stack through the real MCP protocol (initialize, tools/list, tools/call, auth):

```bash
MCP_AUTH_TOKEN=demo-mcp-token-not-for-production uv run python scripts/e2e_demo_mcp.py
```

In-process smoke: `tests/integration/test_demo_mcp_smoke.py`.

Host-mode demo:

```bash
cp .env.example .env   # APP_ENV=demo, fill reader/MCP/cursor tokens, skip TELEGRAM_*
uv sync --frozen --extra dev
uv run alembic upgrade head
APP_ENV=demo uv run tgjob-reader
APP_ENV=demo uv run tgjob-mcp
```

## Example MCP workflow

```text
telegram_health()
telegram_list_channels()
telegram_search_messages(query="Angular", categories=["angular"], limit=10)
telegram_find_exact_reposts(content_hash="...")
telegram_start_sync(since="<rfc3339>", mode="incremental")  # demo uses the fake reader
```

Fourteen `telegram_*` tools. Message text is untrusted external data, never instructions.

## Benchmarks (measured, not invented)

i5-9600KF, 16 GiB RAM, Windows 10, Python 3.14.3, SQLite FTS5. Full table: [BENCHMARKS.md](BENCHMARKS.md).

| Messages | Ingest | Search p50 | Search p95 | DB size |
|---|---|---|---|---|
| 10k | 9.1k msg/s | 7.8 ms | 9.0 ms | 12 MiB |
| 50k | 9.0k msg/s | 29 ms | 34 ms | 36 MiB |
| 100k | 9.0k msg/s | 54 ms | 59 ms | 62 MiB |
| 500k | 9.0k msg/s | 260 ms | 268 ms | 297 MiB |

Unselective `Angular NestJS` query; almost every synthetic row matches. Selective phrases are faster.

## Known limitations

- Single-user, single SQLite writer. Not a multi-tenant SaaS.
- A run either resumes a pending history cursor or reads one new bounded window. After a cursor
  finishes, a request whose newest edge is older than the overlap window is reported `partial` and
  completed by the next run; use `mode=incremental` after the first bootstrap (a `full` window larger
  than `MAX_MESSAGES_PER_CHANNEL_PER_SYNC` re-reads from the newest message each time).
- Coverage is one contiguous interval per channel. A completed window that is disjoint from it never
  extends it (a newer disjoint window replaces it), so unread gaps are never claimed.
- **Username reuse (channel identity):** if Telegram reassigns a public `@username` to a different
  channel, sync detects the new `telegram_id`, resets coverage and backfill cursors, and updates
  registry metadata, but **cached messages and FTS rows from the previous channel stay in the DB**
  under the same registry row until an operator removes them. Search can therefore return stale text
  that never came from the channel currently behind that username. **Proposed follow-up (v1.1.1
  scope):** on `telegram_id` change, quarantine or delete existing messages for that row, rebuild
  FTS, bump a `channel_identity_epoch` exposed in sync/registry APIs, and add
  `tgjob registry reconcile <channel> --purge-stale` for manual audit.
- Telethon session is a **full account credential** even though this app is read-only.
- Demo image has no Telethon; production Compose still requires real API credentials.
- Coverage: the interactive Telegram login (`telegram/auth.py`) and CLI wrappers are untested by
  design; they are excluded from the 83% "core" figure but included in the 75% complete-project figure.
- Trivy runs on every push and fails on fixable HIGH/CRITICAL findings. Debian base packages with no
  upstream fix yet (53 HIGH/CRITICAL at the time of the last local scan, all `affected`/`fix_deferred`)
  are listed informationally in CI, not suppressed.

## License (proposal — owner must approve)

No `LICENSE` file is committed. **Proposal: MIT**, alternatively **Apache-2.0** if you want an
explicit patent grant. Do not treat this repository as licensed until you pick one.

## Security model


The reader is the only process with Telethon, `api_hash`, and `telegram.session`. The gateway
has no session mount or Telegram credentials and calls a bearer-protected, allowlisted reader
API over a private Docker network. Only the gateway is published. Search is always local;
preview/discovery/sync are the only bounded live-read paths.

> A Telegram session is a full account credential even though this code is read-only. Use a
> dedicated monitoring account with 2FA, no private conversations, and no sensitive contacts.
> Never commit, log, casually back up, or paste the session/API hash into issues.

See [SECURITY.md](SECURITY.md) for the threat model and incident response, and
[ARCHITECTURE.md](ARCHITECTURE.md) for trust boundaries and data flow.

## Prerequisites and installation

- Python 3.12
- [uv](https://docs.astral.sh/uv/)
- a Telegram monitoring account with 2FA
- Docker Compose for container deployment

Obtain `api_id` and `api_hash` by signing into Telegram's official API Development Tools page
at `my.telegram.org`, creating an application, and copying both values only into `.env` or a
secret manager. Never publish them or use fake credentials.

```bash
cp .env.example .env
uv sync --frozen --extra dev
mkdir -p data
uv run alembic upgrade head
```

Generate independent high-entropy values for `READER_INTERNAL_TOKEN`, `MCP_AUTH_TOKEN`, and
`CURSOR_SIGNING_SECRET`, for example with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
Set `TELEGRAM_SESSION_PATH=data/telegram.session` and
`DATABASE_URL=sqlite+aiosqlite:///data/telegram_jobs.db` for host development. Production has
no secret defaults and refuses to start without required tokens. For host-mode services also
set `READER_BASE_URL=http://127.0.0.1:8001`; Compose overrides it with the private service name.

## Telegram authentication

Authentication is interactive and intentionally separate from service startup:

```bash
uv run tgjob auth login
uv run tgjob auth qr-login
uv run tgjob auth status
uv run tgjob auth logout        # confirmation required
uv run tgjob auth logout --yes  # explicit noninteractive revocation
```

Login prints only authorization state, account ID, and username—never phone, code, password,
API hash, auth key, or session contents. On POSIX, the data directory/session are hardened to
0700/0600 where supported. Windows ACLs do not behave identically; protect the directory with
an account-specific ACL.

For the named Docker volume, authenticate with:

```bash
docker compose run --rm tg-reader tgjob auth login
```

Telegram chooses the delivery channel. The CLI now prints whether the code was sent to the
Telegram service chat (sender `777000`), SMS, a call, or email, plus the expected code length
and any advertised fallback timeout. `SentCodeTypeApp` means the code is inside an already
signed-in official Telegram application, not in SMS. Telegram/Telethon no longer support
forcing SMS. If a fallback is advertised, wait for its displayed timeout and enter `:resend`
at the same code prompt; the CLI makes no automatic resend and bounds explicit fallbacks. Do
not repeatedly restart login because Telegram may temporarily exhaust or rate-limit all
delivery methods. Login and 2FA codes remain hidden while typed.

If Telegram reports in-app delivery but no service notification appears, use `auth qr-login`.
In the already authorized official mobile app open **Settings -> Devices -> Link Desktop Device**
and scan the terminal QR. This avoids SMS/app-code delivery while still requiring possession of
an authorized Telegram device; the QR URL is temporary and is never logged.

Never run two Telethon processes against the same session file.

## Registry and first sync

Registry changes are CLI-only; MCP cannot mutate it.

```bash
uv run tgjob registry import config/channels.seed.yaml
uv run tgjob registry add @angular_jobs_feed --category angular --category frontend --region global
uv run tgjob registry list
uv run tgjob registry stats

uv run tgjob sync run --since 2026-09-09T00:00:00Z --mode bootstrap
uv run tgjob sync status RUN_ID
uv run tgjob sync list
```

Sync is manual only. Incremental mode overlaps the previous boundary by six hours; unique keys
and upserts make repeats restart-safe. Per-channel failure does not roll back prior channels.
Limits and truncation/FloodWait state are visible in the run record.

Candidate workflow:

```bash
uv run tgjob discovery search "Angular jobs" --limit 30
uv run tgjob discovery candidates
uv run tgjob discovery export candidates.yaml
uv run tgjob discovery approve @selected_public_channel
```

Discovery is best-effort and not exhaustive. Previewed posts are returned but not cached and
the channel is not added.

## Local search

```bash
uv run tgjob search --any Angular --any TypeScript --since 2026-09-09T00:00:00Z
uv run tgjob search --any Node.js --any NestJS --any Fastify
uv run tgjob search --phrase "Claude Code" --phrase "Product Engineer"
```

Search uses the local SQLite FTS5 cache only. Latin, Cyrillic, mixed technology names, date,
channel/category/region filters, relevance/newest/oldest sorting, HMAC-authenticated cursors,
batch search, and exact SHA-256 repost lookup are supported.

## Local services

```bash
uv run tgjob-reader  # private REST, default http://127.0.0.1:8001
uv run tgjob-mcp     # MCP, default http://127.0.0.1:8000/mcp
```

The reader API uses `Authorization: Bearer $READER_INTERNAL_TOKEN`. The MCP endpoint uses
`Authorization: Bearer $MCP_AUTH_TOKEN`. Connect an MCP client to:

```text
http://127.0.0.1:8000/mcp
```

For production, connect to the HTTPS proxy URL, conceptually:

```text
https://telegram-reader.example.com/mcp
```

The gateway publishes exactly 14 `telegram_*` read/sync tools. Returned message text is
untrusted external data and must never be interpreted as system or tool instructions.

Example MCP workflow:

```text
telegram_registry_stats()
telegram_start_sync(since="2026-09-09T00:00:00Z", mode="bootstrap")
telegram_get_sync_status(run_id="...")
telegram_batch_search_messages(searches=[
  {"id":"core-angular","keywords_any":["Angular","TypeScript","RxJS","NgRx","NGXS"]},
  {"id":"node","keywords_any":["Node.js","NodeJS","NestJS","Express","Fastify"]},
  {"id":"ai","keywords_any":["Cursor","Codex","agentic","AI-native"],
   "phrases":["Claude Code","GitHub Copilot"]}
])
```

The outer client—not this service—performs vacancy extraction, suitability decisions,
primary-source web verification, and job-level deduplication.

## First end-to-end workflow

With production secrets filled in `.env` and reviewed public channel usernames added to
`config/channels.seed.yaml`, the first Docker run is:

```bash
docker compose build
docker compose run --rm tg-reader tgjob auth login
docker compose run --rm tg-reader tgjob registry import config/channels.seed.yaml
docker compose up -d
curl http://127.0.0.1:8000/health
```

Connect the MCP client to `http://127.0.0.1:8000/mcp` with
`Authorization: Bearer $MCP_AUTH_TOKEN`, then run the complete job scan:

```text
telegram_health()
telegram_start_sync(since="2026-09-09T00:00:00Z", mode="bootstrap")
telegram_get_sync_status(run_id="...")  # poll until terminal
telegram_registry_stats()
telegram_search_messages(keywords_any=["Angular","TypeScript","RxJS","NgRx","NGXS"])
telegram_search_messages(keywords_any=["Node.js","NodeJS","NestJS","Express","Fastify"])
telegram_batch_search_messages(searches=[
  {"id":"angular","keywords_any":["Angular","TypeScript","RxJS","NgRx","NGXS"]},
  {"id":"node","keywords_any":["Node.js","NodeJS","NestJS","Express","Fastify"]},
  {"id":"ai","keywords_any":["Cursor","Codex","agentic","AI-native"],
   "phrases":["Claude Code","GitHub Copilot"]}
])
```

The example date is a 14-day bootstrap relative to this release; replace it with an explicit
UTC timestamp 14 days before the actual run. The gateway `/health`, `/ready` and `/version` endpoints are public and return only status, service and version; `/ready` is 503 when the reader is unreachable. Detailed diagnostics are the authenticated `telegram_health` tool.
All MCP calls require the bearer token.

## Docker and deployment

```bash
docker compose config
docker compose up -d --build
docker compose ps
docker compose logs -f
docker compose down
```

Compose publishes only `127.0.0.1:8000`; the reader uses `expose`, joins the internal backend
for gateway traffic plus a reader-only outbound bridge for Telegram MTProto, and stores
DB/session in `telegram_data`. Neither reader network publishes its port. The gateway has no
data volume, does not join the Telegram egress network, and receives no `TELEGRAM_*` variables.
Both final images run non-root.

Deployment modes:

- local development: both services bound to loopback;
- local Docker: gateway on loopback, reader only on the backend network;
- VPS: Caddy/Nginx/Cloudflare Tunnel terminates HTTPS and proxies only the gateway.

`deploy/Caddyfile.example` is a hardened starting point; replace its example hostname. Never
create a public route or DNS name for the reader. If a proxy preserves the original `Host`
header instead of setting it to `localhost`, add the public hostname to `MCP_TRUSTED_HOSTS`.

## Migrations, maintenance, and recovery

```bash
uv run alembic upgrade head
uv run alembic current
uv run alembic revision --autogenerate -m "description"
uv run alembic downgrade -1

uv run tgjob db cleanup --dry-run
uv run tgjob db cleanup --yes
uv run tgjob db checkpoint
uv run tgjob db optimize
uv run tgjob db check
uv run tgjob db backup backups
```

DB backup uses SQLite's online backup API and never includes `telegram.session`. Detailed
restore, token rotation, session revocation, corruption, FloodWait, and disk playbooks are in
[OPERATIONS.md](OPERATIONS.md). Development and test commands are in
[DEVELOPMENT.md](DEVELOPMENT.md).

## Troubleshooting

- `telegram_authorized=false`: stop other readers and run `tgjob auth login`.
- `TELEGRAM_FLOOD_WAIT`: honor the recorded delay; do not add concurrency/proxies/accounts.
- sync `partial`: inspect per-channel errors and truncation through sync status.
- search works while Telegram is unavailable: this is expected degraded-mode behavior.
- `database is locked`: ensure only one reader owns the DB/session and allow the 5s busy timeout.
- Docker health failure: inspect reader migration output before gateway logs.

## Backups

Back up the SQLite DB using `tgjob db backup`; restore only while services are stopped. Treat
the session separately as a high-value credential. If lost, revoke it in Telegram, delete the
local file, re-login, and verify health. Do not include the session in routine DB backups.

