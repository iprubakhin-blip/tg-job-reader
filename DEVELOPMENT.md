# Development

Install Python 3.12 and `uv` using the official instructions at
<https://docs.astral.sh/uv/getting-started/installation/>, then run:

```bash
uv sync --frozen --extra dev
uv run alembic upgrade head
uv run pytest
uv run ruff check src tests migrations scripts
uv run ruff format --check src tests migrations scripts
uv run mypy src
```

Coverage is reported twice. The default report is the **complete project**; the **core** figure
leaves out only the interactive CLI and the interactive Telegram login:

```bash
uv run pytest --cov --cov-report=
uv run coverage report --skip-covered --fail-under=70
uv run coverage report --omit='*/tgjob/cli/*,*/tgjob/telegram/auth.py' --fail-under=80
```

Credential-free demo stack: `make demo` / `docker compose -f docker-compose.demo.yml up --build`.
With the stack running, `MCP_AUTH_TOKEN=... uv run python scripts/e2e_demo_mcp.py` exercises it
through a real MCP client (CI job `demo-e2e`). Compose gives a local `.env` precedence over the demo
defaults, so export the three demo tokens in your shell first if you keep a real `.env`.

Sync invariant: a coverage watermark never advances over an unread interval, and truncated reads
resume by message id (`fetch_public_messages(..., before_message_id=...)`; `until` is inclusive,
the cursor is exclusive). Change `sync_service.py` only together with
`tests/integration/test_sync_watermarks.py` and `tests/integration/test_telethon_pagination.py`.

Tests inject `FakePublicTelegramReader`; no Telegram credentials or network are used in CI.
Live Telegram tests, if added, must use `@pytest.mark.live_telegram` and explicit opt-in.
The integration suite seeds 50,000 messages and runs a bounded FTS query to catch obvious
indexing/N+1 regressions without relying on a fragile microbenchmark. The production design
target remains 100–200 channels and 100k–500k cached messages.

## Migrations

Change typed SQLAlchemy models, then run
`uv run alembic revision --autogenerate -m "description"`. Review SQLite batch behavior and FTS
triggers manually. Test both `upgrade head` from empty DB and `downgrade -1`, then document the
operational impact. Add a DB field to its model, migration, DTO, upsert path, and tests together.

## Adding an MCP tool

Prefer extending an existing bounded tool. If a tool is genuinely required, add a reader REST
operation first, validate all arrays/ranges, implement the gateway proxy without importing reader
Telegram modules, add a precise safety/untrusted-data description, update the exact allowlist
security test, docs, and response-size tests. Never add generic RPC or registry mutation to MCP.

The dependency directions are `HTTP/CLI -> domain services -> PublicTelegramReader protocol and
storage`; only `telegram/client.py` and authentication own Telethon objects. Keep transactions
per channel and do not introduce a scheduler, auto-join, URL fetcher, or distributed queue.
