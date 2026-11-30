# Release notes — TGJob 1.1.0

Use this text when creating the GitHub release (after owner approval). Do not publish until the
`LICENSE` choice is approved and `main` contains this tag.

## Summary

Portfolio-ready **1.1.0**: credential-free demo, hardened sync coverage semantics, minimal public
readiness endpoints, and CI that builds images, scans secrets and vulnerabilities, and drives the
real MCP protocol against Docker Compose.

## Highlights

- **Demo without Telegram:** `docker compose -f docker-compose.demo.yml up --build` — no Telethon,
  no `TELEGRAM_*`, fourteen MCP tools over Streamable HTTP.
- **Sync reliability:** proven coverage interval + message-id resume cursor (migration `0003`).
- **Security posture:** split gateway/reader trust, fail-closed demo auth, Gitleaks + Trivy in CI.

## Verified (GitHub Actions on `702aa2c` / follow-up CI)

| Check | Result |
|---|---|
| Tests | 138 passed |
| Coverage (complete / core) | 75% / 83% |
| `pip-audit` (runtime + dev) | clean |
| Gitleaks (full history) | no leaks |
| Docker images (mcp, reader, demo) | built |
| Trivy (fixable HIGH/CRITICAL) | none |
| Demo MCP end-to-end | passed |

## Upgrade

1. `uv sync --frozen --extra dev` (or rebuild images).
2. `uv run alembic upgrade head` (**0003** resets all pre-existing per-channel watermarks; bounded
   re-read is expected and idempotent).
3. Rotate tokens if you used demo defaults in production.

## Known limitations

See README. **Channel username reuse:** if `@username` is reassigned to another Telegram channel,
sync resets coverage/cursors when `telegram_id` changes but **does not purge** cached messages or
FTS rows from the previous channel. Planned follow-up: purge-or-quarantine on identity change plus
an operator-facing reconcile command (details in README).

## License

No license file in this release until the owner approves MIT or Apache-2.0.