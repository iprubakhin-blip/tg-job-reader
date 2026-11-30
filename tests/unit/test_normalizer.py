from datetime import UTC, datetime

from tgjob.telegram.entities import PublicMessage
from tgjob.telegram.normalizer import canonicalize_url, normalize_message, normalize_text


def test_text_normalization_preserves_technology_punctuation() -> None:
    assert normalize_text("  Node.js  C++\r\n.NET  C# ") == "node.js c++\n.net c#"


def test_extract_and_canonicalize_metadata() -> None:
    message = PublicMessage(
        message_id=1,
        date_utc=datetime.now(UTC),
        text="See https://EXAMPLE.com/job?a=1&utm_source=tg#x @Recruiter #Angular",
    )
    result = normalize_message(message)
    assert result.urls == ["https://example.com/job?a=1"]
    assert result.mentions == ["@recruiter"]
    assert result.hashtags == ["#angular"]
    assert len(result.content_hash) == 64


def test_hash_is_stable_after_compatible_normalization() -> None:
    first = PublicMessage(1, datetime.now(UTC), "Ａngular  Job")
    second = PublicMessage(2, datetime.now(UTC), "angular job")
    assert normalize_message(first).content_hash == normalize_message(second).content_hash


def test_tracking_params_removed_without_network() -> None:
    assert canonicalize_url("https://x.test/a?gclid=z&ok=1#frag") == "https://x.test/a?ok=1"


def test_non_http_entity_urls_are_not_exposed() -> None:
    message = PublicMessage(
        1,
        datetime.now(UTC),
        "external links",
        entity_urls=("javascript:alert(1)", "file:///etc/passwd", "https://safe.test/job"),
    )
    assert normalize_message(message).urls == ["https://safe.test/job"]
