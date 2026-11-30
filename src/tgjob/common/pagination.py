import base64
import binascii
import hashlib
import hmac
import json
from typing import Any

from tgjob.common.errors import AppError


def encode_cursor(payload: dict[str, Any], secret: bytes) -> str:
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    signature = hmac.new(secret, body, hashlib.sha256).digest()
    encoded_body = base64.urlsafe_b64encode(body).rstrip(b"=").decode()
    encoded_signature = base64.urlsafe_b64encode(signature).rstrip(b"=").decode()
    return f"{encoded_body}.{encoded_signature}"


def decode_cursor(cursor: str, secret: bytes) -> dict[str, Any]:
    try:
        if not cursor or len(cursor) > 4096:
            raise ValueError
        encoded_body, encoded_signature = cursor.split(".")
        body = base64.urlsafe_b64decode(encoded_body + "=" * (-len(encoded_body) % 4))
        signature = base64.urlsafe_b64decode(
            encoded_signature + "=" * (-len(encoded_signature) % 4)
        )
        expected = hmac.new(secret, body, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        result = json.loads(body)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (binascii.Error, UnicodeError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise AppError("MALFORMED_CURSOR", "The pagination cursor is invalid.") from exc
