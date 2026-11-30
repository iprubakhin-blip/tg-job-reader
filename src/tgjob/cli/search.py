import asyncio
import json
from datetime import datetime

import typer

from tgjob.cli.runtime import database_runtime
from tgjob.search.models import SearchQuery
from tgjob.search.service import SearchService


def search(
    query: str | None = typer.Argument(None),
    any_keyword: list[str] = typer.Option(None, "--any"),
    all_keyword: list[str] = typer.Option(None, "--all"),
    phrase: list[str] = typer.Option(None, "--phrase"),
    since: datetime | None = typer.Option(None),
    until: datetime | None = typer.Option(None),
    limit: int = typer.Option(50, min=1, max=200),
) -> None:
    async def run() -> None:
        settings, engine, sessions = database_runtime()
        service = SearchService(sessions, settings.cursor_secret())
        page = await service.search(
            SearchQuery(
                query=query,
                keywords_any=any_keyword or [],
                keywords_all=all_keyword or [],
                phrases=phrase or [],
                since=since,
                until=until,
                limit=limit,
            )
        )
        typer.echo(
            json.dumps(
                {"items": page.items, "next_cursor": page.next_cursor},
                ensure_ascii=False,
                default=str,
            )
        )
        await engine.dispose()

    asyncio.run(run())
