# Changelog

All notable changes follow Semantic Versioning.

## Unreleased

- Demo Compose stack (`docker-compose.demo.yml`, `Dockerfile.demo`) with synthetic data and no Telegram credentials.
- Safer sync watermarks: `history_checkpoint_at` for truncated newest-first fetches; historical `until` no longer advances `last_synced_at` to now.
- Reader `/health` vs `/ready`; gateway `/ready` probes the reader.
- CI: Docker image builds, secret grep, split runtime/dev `pip-audit`, Dependabot.
- Dependency constraints for certifi, filelock, msgpack, pyasn1, pyjwt.
- Measured search/ingest benchmarks in `BENCHMARKS.md`.

## 1.0.0 - 2026-09-23

- Initial secure read-only Telegram reader, local FTS index, REST API, CLI, and MCP gateway.

