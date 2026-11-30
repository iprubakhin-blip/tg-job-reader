# Development

Install Python 3.12 and `uv` using the official instructions at
<https://docs.astral.sh/uv/getting-started/installation/>, then run:

```bash
uv sync --frozen --extra dev
uv run alembic upgrade head
uv run pytest
uv run ruff check src tests migrations
uv run ruff format --check src tests migrations
uv run mypy src
```

Credential-free demo stack: `make demo` / `docker compose -f docker-compose.demo.yml up --build`.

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
