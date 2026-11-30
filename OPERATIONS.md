# Operations

## Start and stop

Host: migrate, start `tgjob-reader`, then `tgjob-mcp`. Docker: `docker compose up -d --build`.
Check `docker compose ps`. Reader `/health` is process liveness; `/ready` (Bearer) requires SQLite.
Gateway `/health`, `/ready` and `/version` are public and minimal (`status`, `service`, `version`);
`/ready` returns 503 when the reader is unreachable. Use the authenticated `telegram_health` tool for details. Stop with `docker compose down`; Compose
allows two minutes for the reader to finish its current channel, disconnect, and checkpoint WAL.

## Telegram re-login / revocation

1. Stop the reader and ensure no process owns the session.
2. Revoke the old authorization in Telegram if compromise is possible.
3. Delete the session only via `tgjob auth logout --yes` (or remove it while stopped).
4. Run `tgjob auth login` (or the Compose one-off command from README).
5. Restart and verify `telegram_authorized=true` without exposing phone/session.

## Token rotation

Generate a new random token. For MCP token, change gateway/proxy client config and restart the
gateway. For reader token, change both reader and gateway atomically and restart both. Changing
the cursor secret invalidates outstanding cursors by design.

## Backup and restore

Run `tgjob db backup backups`; it checkpoints consistently via SQLite's backup API and excludes
the session. Stop services before restore, retain the damaged DB, place the selected backup at
the configured DB path, set 0600 where supported, run `alembic upgrade head` and `tgjob db check`,
then start. Never blindly copy an active DB without its WAL.

The session is not part of normal backups. If explicitly backed up, encrypt it, tightly restrict
access, and restore only while reader is stopped.

## Migration and rebuild

Back up first. Run `alembic current`, then `alembic upgrade head`; rollback only when the
migration documents downgrade safety. Container entrypoint migrates before serving. Rebuild with
`docker compose build --pull && docker compose up -d` and verify gateway has no data mount.

## FloodWait and authorization failures

Small FloodWait values are slept once; large values mark a channel deferred. Do not bypass them
with proxies, extra accounts, or concurrency. Retry later manually. For auth errors, stop all
other Telethon processes, check the session volume and credentials, run auth status/login, and
never paste diagnostics containing secrets. During login, follow the delivery method printed by
the CLI: “Telegram app” means the service chat from sender `777000`, not SMS. If Telegram reports
`LOGIN_CODE_UNAVAILABLE` or `LOGIN_RATE_LIMITED`, stop retrying and honor the stated/cooldown
period; forced SMS is not supported by current Telegram/Telethon authentication. When Telegram
claims in-app delivery but the `777000` notification is absent, stop the phone-code attempt and
run `tgjob auth qr-login`, then scan it from Settings -> Devices in an authorized mobile app.

## DB corruption, disk, and retention

Run `tgjob db check`. If corrupt, stop services, preserve the DB/WAL/SHM, restore a verified
backup, migrate, and re-sync the missing public period. Inspect disk usage; use
`tgjob db cleanup --dry-run`, then `--yes`, followed by `db checkpoint` and `db optimize`.
Cleanup is never scheduled and never deletes registry rows. VACUUM is intentionally manual/not
automatic to avoid surprise disk and lock costs.

## Monitoring

Use `/health`, sync records, JSON logs, and private reader `/metrics`. Monitor sync totals,
channel errors/deferred/truncation, FloodWait seconds, database health, disk space, and last
successful run. Do not expose reader metrics publicly or add channel usernames as high-cardinality
metric labels.
