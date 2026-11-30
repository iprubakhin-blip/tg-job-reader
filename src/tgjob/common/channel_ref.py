import re
from urllib.parse import unquote, urlsplit

from tgjob.common.errors import AppError

USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$")
REJECTED_NAMES = {"me", "self", "joinchat"}


def normalize_channel_ref(value: str) -> str:
    """Normalize a public username without making a network request."""
    raw = value.strip()
    if not raw or len(raw) > 256:
        raise _invalid()
    candidate = raw[1:] if raw.startswith("@") else raw
    if "://" in candidate:
        try:
            parsed = urlsplit(candidate)
        except ValueError as exc:
            raise _invalid() from exc
        if parsed.scheme.lower() != "https" or parsed.hostname not in {"t.me", "telegram.me"}:
            raise _invalid()
        if (
            parsed.port is not None
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise _invalid()
        parts = [unquote(part) for part in parsed.path.split("/") if part]
        if parts and parts[0].lower() == "s":
            parts = parts[1:]
        if len(parts) == 2 and parts[1].isdigit():
            parts = parts[:1]
        if len(parts) != 1:
            raise _invalid()
        candidate = parts[0]
    candidate = candidate.strip("/")
    if (
        candidate.lower() in REJECTED_NAMES
        or candidate.startswith("+")
        or candidate.isdigit()
        or not USERNAME_RE.fullmatch(candidate)
    ):
        raise _invalid()
    return candidate.lower()


def _invalid() -> AppError:
    return AppError(
        "INVALID_CHANNEL_REF",
        "Only public Telegram channel usernames are allowed; invite links and user IDs are rejected.",
    )
