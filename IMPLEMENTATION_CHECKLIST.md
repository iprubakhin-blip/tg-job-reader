# Implementation checklist

- [x] Phase 1: package, settings, logging, DB models, Alembic, test configuration
- [x] Phase 2: Telegram authentication, public-only facade, normalization, security tests
- [x] Phase 3: registry services and CLI, seed import/export
- [x] Phase 4: history sync, queue, FloodWait and restart recovery
- [x] Phase 5: local FTS search, cursor pagination, batch/repost search
- [x] Phase 6: authenticated reader REST API, metrics and errors
- [x] Phase 7: isolated MCP gateway and fourteen allowlisted tools
- [x] Phase 8: non-root containers, private reader network, health checks
- [x] Phase 9: backup, cleanup, integrity tooling and operations docs
- [x] Phase 10: security review, full tests, lint, types, dependency lock

The detailed requirements are tracked against sections 1–130 of `spec.md`; any known
deviation is recorded in `ARCHITECTURE.md` and the final hand-off.

