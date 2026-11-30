from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tgjob.common.datetime_utils import ensure_utc
from tgjob.common.errors import AppError
from tgjob.common.pagination import decode_cursor, encode_cursor
from tgjob.search.models import SearchQuery
from tgjob.search.query_builder import build_fts_expression


@dataclass(slots=True)
class SearchPage:
    items: list[dict[str, Any]]
    next_cursor: str | None
    has_more: bool


class SearchService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], cursor_secret: bytes) -> None:
        self._sessions = sessions
        self._secret = cursor_secret

    async def search(self, request: SearchQuery) -> SearchPage:
        try:
            expression = build_fts_expression(
                request.query, request.keywords_any, request.keywords_all, request.phrases
            )
        except ValueError as exc:
            raise AppError("INVALID_SEARCH_QUERY", "Search terms must not be empty.") from exc
        params: dict[str, Any] = {"limit": request.limit + 1}
        select_score = ", bm25(messages_fts) AS rank" if expression else ", 0.0 AS rank"
        from_sql = (
            "messages_fts JOIN messages m ON m.id=messages_fts.rowid "
            if expression
            else "messages m "
        )
        clauses = ["m.deleted_at IS NULL"]
        if expression:
            clauses.append("messages_fts MATCH :fts")
            params["fts"] = expression
        self._add_list_filter(clauses, params, "c.username", "channel", request.channels)
        self._add_json_filter(clauses, params, "c.categories", "category", request.categories)
        self._add_json_filter(clauses, params, "c.regions", "region", request.regions)
        if request.since:
            clauses.append("m.date_utc >= :since")
            params["since"] = _sqlite_datetime(request.since)
        if request.until:
            clauses.append("m.date_utc <= :until")
            params["until"] = _sqlite_datetime(request.until)
        cursor_data = decode_cursor(request.cursor, self._secret) if request.cursor else None
        order = self._pagination(request, cursor_data, clauses, params)
        sql = text(
            "SELECT m.*, c.telegram_id AS channel_telegram_id, c.username AS channel_username, "
            "c.title AS channel_title, c.categories AS channel_categories, "
            f"c.regions AS channel_regions {select_score} FROM {from_sql} "
            "JOIN channels c ON c.id=m.channel_id WHERE "
            + " AND ".join(clauses)
            + f" ORDER BY {order} LIMIT :limit"
        )
        async with self._sessions() as session:
            rows = list((await session.execute(sql, params)).mappings())
        has_more = len(rows) > request.limit
        rows = rows[: request.limit]
        items = [_row_to_item(dict(row)) for row in rows]
        next_cursor = None
        if has_more and rows:
            last = rows[-1]
            payload: dict[str, Any] = {
                "sort": request.sort,
                "id": last["id"],
                "date": str(last["date_utc"]),
            }
            if request.sort == "relevance":
                payload["rank"] = float(last["rank"])
            next_cursor = encode_cursor(payload, self._secret)
        return SearchPage(items, next_cursor, has_more)

    @staticmethod
    def _add_list_filter(
        clauses: list[str], params: dict[str, Any], column: str, prefix: str, values: list[str]
    ) -> None:
        if not values:
            return
        placeholders = []
        for index, value in enumerate(values):
            key = f"{prefix}_{index}"
            placeholders.append(f":{key}")
            params[key] = value.casefold().lstrip("@")
        clauses.append(f"{column} IN ({', '.join(placeholders)})")

    @staticmethod
    def _add_json_filter(
        clauses: list[str], params: dict[str, Any], column: str, prefix: str, values: list[str]
    ) -> None:
        if not values:
            return
        placeholders = []
        for index, value in enumerate(values):
            key = f"{prefix}_{index}"
            placeholders.append(f":{key}")
            params[key] = value.casefold()
        clauses.append(
            f"EXISTS (SELECT 1 FROM json_each({column}) WHERE value IN ({', '.join(placeholders)}))"
        )

    @staticmethod
    def _pagination(
        request: SearchQuery,
        cursor: dict[str, Any] | None,
        clauses: list[str],
        params: dict[str, Any],
    ) -> str:
        cursor_id: int | None = None
        cursor_date: str | None = None
        cursor_rank: float | None = None
        if cursor:
            try:
                if cursor.get("sort") != request.sort:
                    raise ValueError
                raw_id = cursor["id"]
                raw_date = cursor["date"]
                if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id < 1:
                    raise ValueError
                if not isinstance(raw_date, str):
                    raise ValueError
                datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
                cursor_id = raw_id
                cursor_date = raw_date
                if request.sort == "relevance":
                    raw_rank = cursor["rank"]
                    if isinstance(raw_rank, bool) or not isinstance(raw_rank, (int, float)):
                        raise ValueError
                    cursor_rank = float(raw_rank)
                    if not isfinite(cursor_rank):
                        raise ValueError
            except (KeyError, TypeError, ValueError) as exc:
                raise AppError("MALFORMED_CURSOR", "The pagination cursor is invalid.") from exc
        if request.sort == "relevance":
            if cursor:
                clauses.append(
                    "(bm25(messages_fts) > :cursor_rank OR "
                    "(bm25(messages_fts) = :cursor_rank AND m.id > :cursor_id))"
                )
                params.update(cursor_rank=cursor_rank, cursor_id=cursor_id)
            return "rank ASC, m.id ASC"
        direction = "DESC" if request.sort == "newest" else "ASC"
        operator = "<" if request.sort == "newest" else ">"
        if cursor:
            clauses.append(
                f"(m.date_utc {operator} :cursor_date OR "
                f"(m.date_utc = :cursor_date AND m.id {operator} :cursor_id))"
            )
            params.update(cursor_date=cursor_date, cursor_id=cursor_id)
        return f"m.date_utc {direction}, m.id {direction}"

    async def exact_reposts(self, content_hash: str, limit: int = 50) -> list[dict[str, Any]]:
        if len(content_hash) != 64 or any(c not in "0123456789abcdef" for c in content_hash):
            raise AppError("INVALID_CONTENT_HASH", "content_hash must be lowercase SHA-256.")
        sql = text(
            "SELECT c.username, m.telegram_message_id, m.date_utc, m.permalink "
            "FROM messages m JOIN channels c ON c.id=m.channel_id "
            "WHERE m.content_hash=:hash AND m.deleted_at IS NULL "
            "ORDER BY m.date_utc DESC LIMIT :limit"
        )
        async with self._sessions() as session:
            rows = (
                await session.execute(sql, {"hash": content_hash, "limit": min(limit, 200)})
            ).mappings()
            return [{**dict(row), "date_utc": _rfc3339_sqlite(row["date_utc"])} for row in rows]


def _sqlite_datetime(value: datetime) -> str:
    return ensure_utc(value).replace(tzinfo=None).isoformat(sep=" ")


def _row_to_item(row: dict[str, Any]) -> dict[str, Any]:
    import json

    return {
        "channel": {
            "telegram_id": row.pop("channel_telegram_id"),
            "username": row.pop("channel_username"),
            "title": row.pop("channel_title"),
            "categories": json.loads(row.pop("channel_categories")),
            "regions": json.loads(row.pop("channel_regions")),
        },
        "message_id": row["telegram_message_id"],
        "date_utc": _rfc3339_sqlite(row["date_utc"]),
        "edit_date_utc": _rfc3339_sqlite(row["edit_date_utc"]),
        "text": row["text"],
        "permalink": row["permalink"],
        "views": row["views"],
        "forwards": row["forwards"],
        "replies_count": row["replies_count"],
        "post_author": row["post_author"],
        "forward_origin": {
            "name": row["forward_origin_name"],
            "channel_id": row["forward_origin_channel_id"],
        },
        "urls": json.loads(row["urls"]),
        "mentions": json.loads(row["mentions"]),
        "hashtags": json.loads(row["hashtags"]),
        "has_media": bool(row["has_media"]),
        "media_type": row["media_type"],
        "content_hash": row["content_hash"],
    }


def _rfc3339_sqlite(value: Any) -> str | None:
    if value is None:
        return None
    rendered = str(value).replace(" ", "T")
    return rendered if rendered.endswith("Z") or "+" in rendered[10:] else rendered + "Z"
