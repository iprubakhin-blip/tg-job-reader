import pytest
from telethon import types

from tgjob.common.errors import AppError
from tgjob.telegram.channel_ref import normalize_channel_ref
from tgjob.telegram.client import _public_channel


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("PublicJobs", "publicjobs"),
        ("@PublicJobs", "publicjobs"),
        ("https://t.me/PublicJobs", "publicjobs"),
        ("https://telegram.me/PublicJobs", "publicjobs"),
        ("https://t.me/s/PublicJobs", "publicjobs"),
        ("https://t.me/PublicJobs/123", "publicjobs"),
    ],
)
def test_normalize_valid_refs(value: str, expected: str) -> None:
    assert normalize_channel_ref(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://t.me/+invite",
        "https://t.me/joinchat/secret",
        "12345678",
        "+375291234567",
        "me",
        "self",
        "http://t.me/PublicJobs",
        "https://evil.example/PublicJobs",
        "https://t.me@evil.example/PublicJobs",
        "https://t.me/PublicJobs?next=http://internal",
    ],
)
def test_reject_unsafe_refs(value: str) -> None:
    with pytest.raises(AppError):
        normalize_channel_ref(value)


def test_resolved_user_entity_is_rejected() -> None:
    with pytest.raises(AppError, match="Only public"):
        _public_channel(types.User(id=1))
