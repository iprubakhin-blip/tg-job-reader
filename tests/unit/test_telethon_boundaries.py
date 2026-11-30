"""Telethon adapter trust boundary: only PUBLIC channels, errors mapped, nothing leaks."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from telethon import types
from telethon.errors import (
    ChannelPrivateError,
    FloodWaitError,
    UsernameNotOccupiedError,
)

from tgjob.common.errors import AppError, AuthenticationRequired
from tgjob.settings import ReaderSettings
from tgjob.telegram.client import TelethonPublicReader, _public_channel, _public_message
from tgjob.telegram.errors import FloodWaitDeferred


def _channel(**overrides: Any) -> types.Channel:
    values: dict[str, Any] = {
        "id": 42,
        "title": "Jobs",
        "photo": types.ChatPhotoEmpty(),
        "date": datetime(2026, 1, 1, tzinfo=UTC),
        "username": "jobfeed",
        "broadcast": True,
    }
    values.update(overrides)
    return types.Channel(**values)


class FakeClient:
    def __init__(self, entity: object | None = None, error: Exception | None = None) -> None:
        self.entity = entity
        self.error = error
        self.lookups: list[str] = []

    async def get_entity(self, username: str) -> object:
        self.lookups.append(username)
        if self.error is not None:
            raise self.error
        return self.entity


def _reader(client: FakeClient | None, *, authorized: bool = True) -> TelethonPublicReader:
    reader = TelethonPublicReader(ReaderSettings(app_env="test", _env_file=None))
    reader._client = client  # type: ignore[assignment]
    reader._authorized = authorized
    return reader


def test_public_channel_is_accepted() -> None:
    channel = _public_channel(_channel())
    assert (channel.username, channel.telegram_id, channel.broadcast) == ("jobfeed", 42, True)


@pytest.mark.parametrize(
    ("entity", "code"),
    [
        (types.User(id=7), "USER_ENTITY_NOT_ALLOWED"),
        (_channel(username=None), "PRIVATE_CHANNEL_NOT_ALLOWED"),
        (_channel(broadcast=None, megagroup=None), "PRIVATE_CHANNEL_NOT_ALLOWED"),
    ],
)
def test_users_and_private_channels_are_rejected(entity: object, code: str) -> None:
    with pytest.raises(AppError) as caught:
        _public_channel(entity)
    assert caught.value.code == code


@pytest.mark.asyncio
@pytest.mark.parametrize("ref", ["https://t.me/+AbCdEf123", "t.me/joinchat/xyz", "123456789"])
async def test_invite_links_and_user_ids_never_reach_telegram(ref: str) -> None:
    client = FakeClient(_channel())
    with pytest.raises(AppError):
        await _reader(client).resolve_public_channel(ref)
    assert client.lookups == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "code"),
    [
        (UsernameNotOccupiedError(request=None), "CHANNEL_NOT_FOUND"),
        (ChannelPrivateError(request=None), "PRIVATE_CHANNEL_NOT_ALLOWED"),
        (ConnectionError("10.1.2.3 refused"), "CHANNEL_INACCESSIBLE"),
    ],
)
async def test_resolution_errors_are_mapped_to_safe_codes(error: Exception, code: str) -> None:
    with pytest.raises(AppError) as caught:
        await _reader(FakeClient(error=error)).resolve_public_channel("jobfeed")
    assert caught.value.code == code
    assert "10.1.2.3" not in caught.value.message


@pytest.mark.asyncio
async def test_flood_wait_is_deferred_with_the_server_delay() -> None:
    error = FloodWaitError(request=None, capture=37)
    with pytest.raises(FloodWaitDeferred) as caught:
        await _reader(FakeClient(error=error)).resolve_public_channel("jobfeed")
    assert caught.value.seconds == 37


@pytest.mark.asyncio
async def test_unauthorised_reader_refuses_without_touching_telegram() -> None:
    client = FakeClient(_channel())
    with pytest.raises(AuthenticationRequired):
        await _reader(client, authorized=False).resolve_public_channel("jobfeed")
    assert client.lookups == []
    with pytest.raises(AuthenticationRequired):
        await _reader(None).resolve_public_channel("jobfeed")


@pytest.mark.asyncio
async def test_connect_failure_reports_temporary_unavailability() -> None:
    reader = _reader(FakeClient(_channel()))
    reader._connect_failed = True
    with pytest.raises(AppError) as caught:
        await reader.resolve_public_channel("jobfeed")
    assert (caught.value.code, caught.value.status_code) == ("TELEGRAM_UNAVAILABLE", 503)


def _raw(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": 5,
        "date": datetime(2026, 11, 1, 12, tzinfo=UTC),
        "edit_date": datetime(2026, 11, 1, 13, tzinfo=UTC),
        "message": "Python role https://example.com #jobs @recruiter",
        "views": 10,
        "forwards": 2,
        "post_author": "hr",
        "grouped_id": 99,
        "media": None,
        "replies": SimpleNamespace(replies=3),
        "fwd_from": SimpleNamespace(from_name="Origin", from_id=SimpleNamespace(channel_id=77)),
        "get_entities_text": lambda: [
            (types.MessageEntityTextUrl(0, 1, "https://hidden.example"), "x"),
            (types.MessageEntityUrl(0, 1), "https://example.com"),
            (types.MessageEntityMention(0, 1), "@recruiter"),
            (types.MessageEntityHashtag(0, 1), "#jobs"),
        ],
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_message_mapping_extracts_entities_forward_origin_and_utc_dates() -> None:
    message = _public_message(_raw())
    assert message.message_id == 5
    assert message.edit_date_utc is not None and message.edit_date_utc.tzinfo is not None
    assert message.entity_urls == ("https://hidden.example", "https://example.com")
    assert message.entity_mentions == ("@recruiter",)
    assert message.entity_hashtags == ("#jobs",)
    assert (message.forward_origin_name, message.forward_origin_channel_id) == ("Origin", 77)
    assert (message.replies_count, message.grouped_id, message.has_media) == (3, 99, False)


def test_media_kind_is_classified_without_downloading_anything() -> None:
    class MessageMediaPhoto: ...

    class MessageMediaUnknownThing: ...

    assert _public_message(_raw(media=MessageMediaPhoto())).media_type == "photo"
    assert _public_message(_raw(media=MessageMediaUnknownThing())).media_type == "other"
