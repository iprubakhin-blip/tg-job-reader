import asyncio
from pathlib import Path

import typer
import yaml
from sqlalchemy import select

from tgjob.cli.runtime import database_runtime
from tgjob.db.models import ChannelCandidate
from tgjob.registry.models import ChannelInput
from tgjob.registry.service import RegistryService
from tgjob.telegram.client import TelethonPublicReader
from tgjob.telegram.discovery import DiscoveryService

app = typer.Typer(help="Discover candidates and explicitly approve them into the registry.")


@app.command("search")
def search(query: str, limit: int = typer.Option(20, min=1, max=50)) -> None:
    async def run() -> None:
        settings, engine, sessions = database_runtime()
        reader = TelethonPublicReader(settings)
        await reader.connect()
        try:
            service = DiscoveryService(reader, sessions)
            for item in await service.search(query, limit):
                typer.echo(f"@{item.username}\t{item.title}")
        finally:
            await reader.disconnect()
            await engine.dispose()

    asyncio.run(run())


@app.command("candidates")
def candidates() -> None:
    async def run() -> None:
        _, engine, sessions = database_runtime()
        async with sessions() as session:
            rows = list(
                (
                    await session.scalars(
                        select(ChannelCandidate).order_by(ChannelCandidate.found_at.desc())
                    )
                ).all()
            )
        for item in rows:
            typer.echo(f"@{item.username}\t{item.status}\t{item.discovery_query}\t{item.title}")
        await engine.dispose()

    asyncio.run(run())


@app.command("approve")
def approve(channel: str) -> None:
    async def run() -> None:
        _, engine, sessions = database_runtime()
        username = channel.casefold().lstrip("@")
        async with sessions() as session:
            candidate = await session.scalar(
                select(ChannelCandidate)
                .where(ChannelCandidate.username == username)
                .order_by(ChannelCandidate.found_at.desc())
            )
            if candidate is None:
                raise typer.BadParameter("Candidate not found")
            candidate.status = "approved"
            await session.commit()
        await RegistryService(sessions).add(
            ChannelInput(username=username, trust_label="discovered")
        )
        typer.echo(f"Approved @{username}")
        await engine.dispose()

    asyncio.run(run())


@app.command("export")
def export_candidates(path: Path) -> None:
    async def run() -> None:
        _, engine, sessions = database_runtime()
        async with sessions() as session:
            rows = list(
                (
                    await session.scalars(
                        select(ChannelCandidate).order_by(ChannelCandidate.found_at.desc())
                    )
                ).all()
            )
        payload = {
            "version": 1,
            "candidates": [
                {
                    "username": item.username,
                    "title": item.title,
                    "telegram_id": item.telegram_id,
                    "discovery_query": item.discovery_query,
                    "status": item.status,
                    "verified": item.verified,
                    "scam": item.scam,
                    "fake": item.fake,
                }
                for item in rows
            ],
        }
        path.write_text(
            yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
        typer.echo(f"Exported {len(rows)} candidates to {path}.")
        await engine.dispose()

    asyncio.run(run())
