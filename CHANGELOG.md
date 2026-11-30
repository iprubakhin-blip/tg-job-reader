# Changelog

All notable changes follow [Semantic Versioning](https://semver.org/).

## 1.1.0 - 2026-11-30

### Added

- Credential-free demo stack (`docker-compose.demo.yml`, `Dockerfile.demo`, synthetic dataset).
- Alembic `0003`: coverage interval plus resumable message-id sync cursor (replaces
  `history_checkpoint_at`).
- `scripts/e2e_demo_mcp.py` and CI job that exercises the demo stack through a real MCP client
  (Streamable HTTP).
- CI jobs: full-history Gitleaks, Trivy image scans, complete-project and core coverage gates.

### Fixed

- Demo reader startup without the Telethon `reader` extra (lazy Telethon adapter import).
- Sync watermarks: coverage never advances over unread history; `until` in the future is clamped;
  incremental honours `coverage_start_at`; FloodWait resumes below the last ingested id.
- Live adapter: inclusive `until`, exclusive `offset_id`, self-counted pagination pages.
- Public gateway `/ready` exposes minimal status only; demo mode fails closed without tokens.
- Debian base images: security upgrade (`libzstd1` HIGH) at image build time.

### Changed

- Dependency constraints for certifi, filelock, msgpack, pyasn1, pyjwt (transitive CVEs).
- Measured search/ingest benchmarks documented in `BENCHMARKS.md`.

## 1.0.0 - 2026-09-23

- Initial secure read-only Telegram reader, local FTS index, REST API, CLI, and MCP gateway.