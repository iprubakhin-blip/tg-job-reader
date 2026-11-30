# Changelog

All notable changes follow Semantic Versioning.

## Unreleased

- Demo Compose stack (`docker-compose.demo.yml`, `Dockerfile.demo`) with synthetic data and no Telegram credentials.
- Fixed: the demo reader crashed at startup without the `reader` extra because `reader_api.app` imported Telethon at module level; the adapter is now imported only on the live path.
- Sync: a coverage interval (`coverage_start_at..last_synced_at`) that never advances over unread history, plus a resumable message-id cursor (Alembic 0003 replaces the timestamp `history_checkpoint_at`). `fetch_public_messages` gained `before_message_id`; `until` is inclusive in the live adapter (Telethon's `offset_date` is exclusive).
- Gateway `/ready` is minimal and public; reader diagnostics require authentication. Demo mode now fails closed without service tokens.
- Container images apply Debian security updates at build time (Trivy found a fixable `libzstd1` HIGH).
- CI: real Docker + MCP end-to-end job, Gitleaks over full history, Trivy image scans, complete-project and core coverage gates, Docker image builds, split runtime/dev `pip-audit`, Dependabot.
- Dependency constraints for certifi, filelock, msgpack, pyasn1, pyjwt.
- Measured search/ingest benchmarks in `BENCHMARKS.md`.

## 1.0.0 - 2026-09-23

- Initial secure read-only Telegram reader, local FTS index, REST API, CLI, and MCP gateway.

