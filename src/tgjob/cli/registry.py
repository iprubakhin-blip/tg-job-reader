import asyncio
from pathlib import Path

import typer

from tgjob.cli.runtime import database_runtime
from tgjob.registry.models import ChannelInput
from tgjob.registry.service import RegistryService

app = typer.Typer(help="Administer the curated public-channel registry.")


async def _service() -> tuple[RegistryService, object]:
    _, engine, sessions = database_runtime()
    return RegistryService(sessions), engine


@app.command("add")
def add(
    channel: str,
    category: list[str] = typer.Option(None, "--category"),
    region: list[str] = typer.Option(None, "--region"),
    source_type: str = "other",
    trust_label: str = "unknown",
) -> None:
    async def run() -> None:
        service, engine = await _service()
        item = ChannelInput(
            username=channel,
            categories=category or [],
            regions=region or [],
            source_type=source_type,
            trust_label=trust_label,
        )
        stored = await service.add(item)
        typer.echo(f"Added @{stored.username}")
        await engine.dispose()  # type: ignore[attr-defined]

    asyncio.run(run())


@app.command("list")
def list_channels(enabled: bool | None = typer.Option(None)) -> None:
    async def run() -> None:
        service, engine = await _service()
        for item in await service.list(enabled=enabled, limit=200):
            typer.echo(
                f"@{item.username}\t{'enabled' if item.enabled else 'disabled'}\t{item.title or '-'}"
            )
        await engine.dispose()  # type: ignore[attr-defined]

    asyncio.run(run())


@app.command("show")
def show(channel: str) -> None:
    async def run() -> None:
        service, engine = await _service()
        item = await service.get(channel)
        typer.echo(
            f"@{item.username}\nenabled: {item.enabled}\ncategories: {', '.join(item.categories)}\nregions: {', '.join(item.regions)}"
        )
        await engine.dispose()  # type: ignore[attr-defined]

    asyncio.run(run())


def _toggle(channel: str, enabled: bool) -> None:
    async def run() -> None:
        service, engine = await _service()
        item = await service.set_enabled(channel, enabled)
        typer.echo(f"@{item.username}: {'enabled' if enabled else 'disabled'}")
        await engine.dispose()  # type: ignore[attr-defined]

    asyncio.run(run())


@app.command("enable")
def enable(channel: str) -> None:
    _toggle(channel, True)


@app.command("disable")
def disable(channel: str) -> None:
    _toggle(channel, False)


@app.command("remove")
def remove(channel: str) -> None:
    _toggle(channel, False)


@app.command("purge")
def purge(channel: str, yes: bool = typer.Option(False, "--yes")) -> None:
    if not yes and not typer.confirm(
        "Permanently delete all cached messages for this channel? The registry row is retained."
    ):
        raise typer.Abort()

    async def run() -> None:
        service, engine = await _service()
        count = await service.purge(channel)
        typer.echo(f"Purged {count} cached messages.")
        await engine.dispose()  # type: ignore[attr-defined]

    asyncio.run(run())


@app.command("import")
def import_seed(path: Path) -> None:
    async def run() -> None:
        service, engine = await _service()
        typer.echo(f"Imported {await service.import_yaml(path)} channels.")
        await engine.dispose()  # type: ignore[attr-defined]

    asyncio.run(run())


@app.command("export")
def export_seed(path: Path) -> None:
    async def run() -> None:
        service, engine = await _service()
        typer.echo(f"Exported {await service.export_yaml(path)} channels to {path}.")
        await engine.dispose()  # type: ignore[attr-defined]

    asyncio.run(run())


@app.command("stats")
def stats() -> None:
    async def run() -> None:
        service, engine = await _service()
        for key, value in (await service.stats()).items():
            typer.echo(f"{key}: {value}")
        await engine.dispose()  # type: ignore[attr-defined]

    asyncio.run(run())
