import asyncio
from datetime import datetime

import typer

from tgjob.cli.runtime import database_runtime
from tgjob.telegram.client import TelethonPublicReader
from tgjob.telegram.sync_service import SyncRequest, SyncService

app = typer.Typer(help="Run and inspect manual Telegram syncs.")


@app.command("run")
def run_sync(
    since: datetime = typer.Option(...),
    until: datetime | None = typer.Option(None),
    mode: str = typer.Option("full"),
    category: list[str] = typer.Option(None, "--category"),
    region: list[str] = typer.Option(None, "--region"),
    channel: list[str] = typer.Option(None, "--channel"),
) -> None:
    async def run() -> None:
        settings, engine, sessions = database_runtime()
        reader = TelethonPublicReader(settings)
        await reader.connect()
        service = SyncService(reader, sessions, settings)
        try:
            result = await service.run_now(
                SyncRequest(
                    since=since,
                    until=until,
                    mode=mode,
                    categories=category or [],
                    regions=region or [],
                    channels=channel or [],
                )
            )
            typer.echo(
                f"run_id: {result.id}\nstatus: {result.status}\nmessages_fetched: {result.messages_fetched}"
            )
        finally:
            await reader.disconnect()
            await engine.dispose()

    asyncio.run(run())


@app.command("status")
def status(run_id: str) -> None:
    async def run() -> None:
        settings, engine, sessions = database_runtime()
        service = SyncService(None, sessions, settings)
        result = await service.get_run(run_id)
        typer.echo(
            f"run_id: {result.id}\nstatus: {result.status}\nmessages_fetched: {result.messages_fetched}"
        )
        await engine.dispose()

    asyncio.run(run())


@app.command("list")
def list_runs() -> None:
    async def run() -> None:
        settings, engine, sessions = database_runtime()
        service = SyncService(None, sessions, settings)
        for item in await service.list_runs():
            typer.echo(f"{item.id}\t{item.status}\t{item.created_at}")
        await engine.dispose()

    asyncio.run(run())
