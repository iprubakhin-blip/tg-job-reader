"""0002 -> 0003 must never turn an unproven coverage claim into a skipped interval."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from tgjob.settings import get_reader_settings

STAMP = "2026-11-01 12:00:00.000000"
COLUMNS = (
    "username, broadcast, megagroup, verified, scam, fake, enabled, categories, regions, "
    "source_type, trust_label, notes, created_at, updated_at, last_synced_at, history_checkpoint_at"
)


def _insert(
    db: sqlite3.Connection, username: str, synced: str | None, checkpoint: str | None
) -> None:
    db.execute(
        f"INSERT INTO channels ({COLUMNS}) VALUES "  # noqa: S608 - constant column list, test only
        "(?, 1, 0, 0, 0, 0, 1, '[]', '[]', 'other', 'unknown', '', ?, ?, ?, ?)",
        (username, STAMP, STAMP, synced, checkpoint),
    )


def _row(db: sqlite3.Connection, username: str) -> dict[str, object]:
    cursor = db.execute("SELECT * FROM channels WHERE username = ?", (username,))
    names = [column[0] for column in cursor.description]
    return dict(zip(names, cursor.fetchone(), strict=True))


@pytest.fixture
def alembic_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Config, Path]:
    db_path = tmp_path / "migrate.db"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    get_reader_settings.cache_clear()
    yield Config("alembic.ini"), db_path  # type: ignore[misc]
    get_reader_settings.cache_clear()


def test_upgrade_forgets_every_pre_0003_watermark(
    alembic_config: tuple[Config, Path],
) -> None:
    config, db_path = alembic_config
    command.upgrade(config, "0002")
    with closing(sqlite3.connect(db_path)) as db, db:
        _insert(db, "pendingch", "2026-11-01 10:00:00.000000", "2026-10-31 10:00:00.000000")
        # Old code also advanced the watermark after truncated reads and historical windows
        # while clearing the checkpoint, so a settled-looking row is not trustworthy either.
        _insert(db, "settledch", "2026-11-01 10:00:00.000000", None)
        _insert(db, "futurech", "2026-12-20 10:00:00.000000", None)
        _insert(db, "freshchan", None, None)

    command.upgrade(config, "0003")
    with closing(sqlite3.connect(db_path)) as db:
        rows = [_row(db, name) for name in ("pendingch", "settledch", "futurech", "freshchan")]
    for row in rows:
        assert "history_checkpoint_at" not in row
        assert row["last_synced_at"] is None
        assert row["coverage_start_at"] is None
        assert row["backfill_cursor_message_id"] is None


def test_downgrade_forgets_coverage_that_a_cursor_still_qualifies(
    alembic_config: tuple[Config, Path],
) -> None:
    config, db_path = alembic_config
    command.upgrade(config, "0003")
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            f"INSERT INTO channels ({COLUMNS.replace(', history_checkpoint_at', '')}, "  # noqa: S608
            "backfill_cursor_message_id) VALUES "
            "('cursorch', 1, 0, 0, 0, 0, 1, '[]', '[]', 'other', 'unknown', '', ?, ?, ?, 7)",
            (STAMP, STAMP, "2026-11-01 10:00:00.000000"),
        )
    command.downgrade(config, "0002")
    with closing(sqlite3.connect(db_path)) as db, db:
        row = _row(db, "cursorch")
    assert row["last_synced_at"] is None
    assert "backfill_cursor_message_id" not in row
    command.upgrade(config, "head")
