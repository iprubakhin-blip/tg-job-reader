from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import String, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tgjob.common.channel_ref import normalize_channel_ref
from tgjob.common.errors import AppError, NotFoundError
from tgjob.db.models import Channel, ChannelCandidate, Message
from tgjob.registry.models import ChannelInput, RegistrySeed


class RegistryService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def add(self, item: ChannelInput) -> Channel:
        async with self._sessions() as session:
            existing = await session.scalar(
                select(Channel).where(Channel.username == item.username)
            )
            if existing:
                existing.enabled = item.enabled
                existing.categories = item.categories
                existing.regions = item.regions
                existing.source_type = item.source_type
                existing.trust_label = item.trust_label
                existing.notes = item.notes
                channel = existing
            else:
                channel = Channel(**item.model_dump())
                session.add(channel)
            await session.commit()
            await session.refresh(channel)
            return channel

    async def get(self, ref: str) -> Channel:
        username = normalize_channel_ref(ref)
        async with self._sessions() as session:
            channel = await session.scalar(select(Channel).where(Channel.username == username))
            if channel is None:
                raise NotFoundError("CHANNEL_NOT_FOUND", "Channel is not in the registry.")
            return channel

    async def list(
        self,
        *,
        category: str | None = None,
        region: str | None = None,
        enabled: bool | None = None,
        limit: int = 100,
        after_id: int | None = None,
    ) -> list[Channel]:
        statement = select(Channel).order_by(Channel.id).limit(min(limit, 200) + 1)
        if enabled is not None:
            statement = statement.where(Channel.enabled == enabled)
        if category:
            statement = statement.where(
                Channel.categories.cast(String).contains(f'"{category.casefold()}"')
            )
        if region:
            statement = statement.where(
                Channel.regions.cast(String).contains(f'"{region.casefold()}"')
            )
        if after_id:
            statement = statement.where(Channel.id > after_id)
        async with self._sessions() as session:
            return list((await session.scalars(statement)).all())

    async def set_enabled(self, ref: str, enabled: bool) -> Channel:
        async with self._sessions() as session:
            username = normalize_channel_ref(ref)
            channel = await session.scalar(select(Channel).where(Channel.username == username))
            if channel is None:
                raise NotFoundError("CHANNEL_NOT_FOUND", "Channel is not in the registry.")
            channel.enabled = enabled
            await session.commit()
            await session.refresh(channel)
            return channel

    async def remove(self, ref: str) -> None:
        await self.set_enabled(ref, False)

    async def purge(self, ref: str) -> int:
        username = normalize_channel_ref(ref)
        async with self._sessions() as session:
            channel = await session.scalar(select(Channel).where(Channel.username == username))
            if channel is None:
                raise NotFoundError("CHANNEL_NOT_FOUND", "Channel is not in the registry.")
            count = await session.scalar(
                select(func.count(Message.id)).where(Message.channel_id == channel.id)
            )
            await session.execute(delete(Message).where(Message.channel_id == channel.id))
            await session.commit()
            return int(count or 0)

    async def import_yaml(self, path: Path) -> int:
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            seed = RegistrySeed.model_validate(raw)
        except (OSError, yaml.YAMLError, ValueError) as exc:
            raise AppError("INVALID_SEED", "Registry seed file is invalid.") from exc
        for item in seed.channels:
            await self.add(item)
        return len(seed.channels)

    async def export_yaml(self, path: Path) -> int:
        async with self._sessions() as session:
            channels = list((await session.scalars(select(Channel).order_by(Channel.id))).all())
        payload: dict[str, Any] = {
            "version": 1,
            "channels": [
                {
                    "username": channel.username,
                    "enabled": channel.enabled,
                    "categories": channel.categories,
                    "regions": channel.regions,
                    "source_type": channel.source_type,
                    "trust_label": channel.trust_label,
                    "notes": channel.notes,
                }
                for channel in channels
            ],
        }
        path.write_text(
            yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
        return len(channels)

    async def stats(self) -> dict[str, Any]:
        async with self._sessions() as session:
            channels = list((await session.scalars(select(Channel))).all())
            messages_total = int(await session.scalar(select(func.count(Message.id))) or 0)
            candidates = int(await session.scalar(select(func.count(ChannelCandidate.id))) or 0)
            dates = (
                await session.execute(
                    select(func.min(Message.date_utc), func.max(Message.date_utc))
                )
            ).one()
        categories: dict[str, int] = {}
        regions: dict[str, int] = {}
        for channel in channels:
            for tag in channel.categories:
                categories[tag] = categories.get(tag, 0) + 1
            for tag in channel.regions:
                regions[tag] = regions.get(tag, 0) + 1
        return {
            "enabled_channels": sum(channel.enabled for channel in channels),
            "disabled_channels": sum(not channel.enabled for channel in channels),
            "candidate_channels": candidates,
            "categories": categories,
            "regions": regions,
            "channels_never_synced": sum(channel.last_synced_at is None for channel in channels),
            "channels_with_errors": sum(channel.sync_error is not None for channel in channels),
            "messages_total": messages_total,
            "oldest_message_date": dates[0],
            "newest_message_date": dates[1],
        }
