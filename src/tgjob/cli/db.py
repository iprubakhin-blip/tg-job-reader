import asyncio
from pathlib import Path

import typer

from tgjob.cli.runtime import database_runtime
from tgjob.db.maintenance import (
    backup_database,
    check_integrity,
    cleanup_messages,
    sqlite_path_from_url,
)
from tgjob.db.maintenance import (
    checkpoint as checkpoint_database,
)
from tgjob.db.maintenance import (
    optimize as optimize_database,
)
from tgjob.settings import get_reader_settings

app = typer.Typer(help="Maintain, verify and back up the SQLite database.")


@app.command("cleanup")
def cleanup(
    dry_run: bool = typer.Option(False, "--dry-run"), yes: bool = typer.Option(False, "--yes")
) -> None:
    if (
        not dry_run
        and not yes
        and not typer.confirm("Delete cached messages older than retention?")
    ):
        raise typer.Abort()

    async def run() -> None:
        settings, engine, sessions = database_runtime()
        count = await cleanup_messages(sessions, settings.message_retention_days, dry_run=dry_run)
        typer.echo(f"{'Would delete' if dry_run else 'Deleted'} {count} messages.")
        await engine.dispose()

    asyncio.run(run())


@app.command("checkpoint")
def checkpoint() -> None:
    async def run() -> None:
        _, engine, _ = database_runtime()
        typer.echo(str(await checkpoint_database(engine)))
        await engine.dispose()

    asyncio.run(run())


@app.command("optimize")
def optimize() -> None:
    async def run() -> None:
        _, engine, _ = database_runtime()
        await optimize_database(engine)
        await engine.dispose()
        typer.echo("ok")

    asyncio.run(run())


@app.command("check")
def check() -> None:
    async def run() -> None:
        _, engine, sessions = database_runtime()
        failures = await check_integrity(sessions)
        await engine.dispose()
        if failures:
            typer.echo("FAILED: " + "; ".join(failures), err=True)
            raise typer.Exit(1)
        typer.echo("Database integrity: ok")

    asyncio.run(run())


@app.command("backup")
def backup(directory: Path) -> None:
    settings = get_reader_settings()
    try:
        info = backup_database(sqlite_path_from_url(settings.database_url), directory)
    except (ValueError, FileNotFoundError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"backup: {info.path}\ntimestamp: {info.timestamp}\nsize: {info.size}")
