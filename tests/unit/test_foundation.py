from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon import types

from tgjob.common.datetime_utils import ensure_utc
from tgjob.common.errors import AppError
from tgjob.common.pagination import decode_cursor, encode_cursor
from tgjob.reader_api.schemas import PreviewRequest
from tgjob.search.models import SearchQuery
from tgjob.settings import GatewaySettings, ReaderSettings
from tgjob.telegram import auth as auth_module
from tgjob.telegram.auth import AuthCodeDelivery, describe_code_delivery
from tgjob.telegram.sync_service import SyncRequest


def test_cursor_round_trip_and_tampering() -> None:
    encoded = encode_cursor({"id": 3, "sort": "newest"}, b"secret")
    assert decode_cursor(encoded, b"secret")["id"] == 3
    with pytest.raises(AppError, match="invalid"):
        decode_cursor(encoded[:-2] + "aa", b"secret")
    with pytest.raises(AppError, match="invalid"):
        decode_cursor("a", b"secret")
    with pytest.raises(AppError, match="invalid"):
        decode_cursor("a" * 4097, b"secret")


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValueError, match="Naive"):
        ensure_utc(datetime(2026, 1, 1))
    assert ensure_utc(datetime(2026, 1, 1, tzinfo=UTC)).tzinfo is UTC


def test_gateway_settings_have_no_telegram_credentials() -> None:
    assert "telegram_phone" not in GatewaySettings.model_fields
    assert "telegram_api_hash" not in GatewaySettings.model_fields
    assert "telegram_session_path" not in GatewaySettings.model_fields


def test_production_reader_requires_secrets() -> None:
    with pytest.raises(ValueError, match="Missing production"):
        ReaderSettings(app_env="production", _env_file=None)


def test_batch_result_budget_must_cover_each_group() -> None:
    with pytest.raises(ValueError, match="at least"):
        GatewaySettings(mcp_max_search_results=5, mcp_max_batch_searches=20, _env_file=None)


def test_gateway_trusted_hosts_parse_from_compose_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_TRUSTED_HOSTS", "localhost,127.0.0.1,mcp-gateway")
    assert GatewaySettings(_env_file=None).mcp_trusted_hosts == [
        "localhost",
        "127.0.0.1",
        "mcp-gateway",
    ]


def test_sync_request_accepts_null_filters_from_api_contract() -> None:
    request = SyncRequest.model_validate(
        {
            "since": "2026-09-01T00:00:00Z",
            "categories": None,
            "regions": None,
            "channels": None,
        }
    )
    assert request.categories == []
    assert request.regions == []
    assert request.channels == []


def test_preview_requires_timezone_aware_dates() -> None:
    with pytest.raises(ValueError, match="Timezone-aware"):
        PreviewRequest(since=datetime(2026, 1, 1))


def test_search_array_items_are_bounded_and_channels_normalized() -> None:
    query = SearchQuery(keywords_any=[" Angular "], channels=["@PublicFeed"])
    assert query.keywords_any == ["Angular"]
    assert query.channels == ["publicfeed"]
    with pytest.raises(ValueError, match="1-256"):
        SearchQuery(keywords_any=["x" * 257])
    with pytest.raises(ValueError, match="blank"):
        SearchQuery(query="   ")


def test_auth_code_delivery_explains_telegram_app_and_fallback() -> None:
    sent = types.auth.SentCode(
        type=types.auth.SentCodeTypeApp(length=5),
        phone_code_hash="not-exposed",
        next_type=types.auth.CodeTypeSms(),
        timeout=60,
    )
    delivery = describe_code_delivery(sent)
    assert "777000" in delivery.method
    assert delivery.code_length == 5
    assert delivery.next_method == "SMS"
    assert delivery.retry_after_seconds == 60


@pytest.mark.asyncio
async def test_auth_login_explicit_resend_uses_advertised_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class FakeAuthClient:
        def __init__(self) -> None:
            self.authorized = False
            self.send_count = 0

        async def connect(self) -> None:
            return None

        async def disconnect(self) -> None:
            return None

        async def is_user_authorized(self) -> bool:
            return self.authorized

        async def send_code_request(self, phone: str) -> object:
            self.send_count += 1
            if self.send_count == 1:
                return types.auth.SentCode(
                    types.auth.SentCodeTypeApp(5),
                    "first-hash",
                    types.auth.CodeTypeSms(),
                )
            return types.auth.SentCode(types.auth.SentCodeTypeSms(5), "second-hash")

        async def sign_in(self, **kwargs: object) -> object:
            self.authorized = True
            return SimpleNamespace(id=1)

        async def get_me(self) -> object:
            return SimpleNamespace(id=1, username="monitor")

    fake = FakeAuthClient()
    replies = iter([":resend", "12345"])
    deliveries: list[AuthCodeDelivery] = []
    monkeypatch.setattr(auth_module, "build_auth_client", lambda settings: fake)
    monkeypatch.setattr(auth_module, "getpass", lambda prompt: next(replies))
    settings = ReaderSettings(
        app_env="test",
        telegram_session_path=tmp_path / "auth.session",
        _env_file=None,
    )

    result = await auth_module.login(
        settings,
        "+375291234567",
        on_code_sent=deliveries.append,
    )

    assert result.authorized is True
    assert fake.send_count == 2
    assert [item.method for item in deliveries] == [
        "Telegram app (service chat 'Telegram', sender 777000)",
        "SMS",
    ]


@pytest.mark.asyncio
async def test_qr_login_uses_update_capable_auth_client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class FakeQrChallenge:
        url = "tg://login?token=temporary"
        expires = datetime.now(UTC) + timedelta(seconds=30)

        def __init__(self, client: "FakeQrClient") -> None:
            self.client = client

        async def wait(self) -> None:
            self.client.authorized = True

    class FakeQrClient:
        def __init__(self) -> None:
            self.authorized = False

        async def connect(self) -> None:
            return None

        async def disconnect(self) -> None:
            return None

        async def is_user_authorized(self) -> bool:
            return self.authorized

        async def qr_login(self) -> FakeQrChallenge:
            return FakeQrChallenge(self)

        async def get_me(self) -> object:
            return SimpleNamespace(id=2, username="qr-monitor")

    fake = FakeQrClient()

    def build(settings: ReaderSettings, *, receive_updates: bool = False) -> FakeQrClient:
        assert receive_updates is True
        return fake

    monkeypatch.setattr(auth_module, "build_auth_client", build)
    rendered: list[tuple[str, int]] = []
    settings = ReaderSettings(
        app_env="test",
        telegram_session_path=tmp_path / "qr.session",
        _env_file=None,
    )

    result = await auth_module.login_with_qr(
        settings, lambda url, lifetime: rendered.append((url, lifetime))
    )

    assert result.authorized is True
    assert rendered and rendered[0][0].startswith("tg://login?token=")
