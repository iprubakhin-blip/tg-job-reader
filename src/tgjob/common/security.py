import hashlib
import secrets
from pathlib import Path

from pydantic import SecretStr


def constant_time_token_match(expected: SecretStr | str | None, supplied: str | None) -> bool:
    if expected is None or supplied is None:
        return False
    expected_value = expected.get_secret_value() if isinstance(expected, SecretStr) else expected
    return secrets.compare_digest(
        hashlib.sha256(expected_value.encode()).digest(),
        hashlib.sha256(supplied.encode()).digest(),
    )


def harden_file_permissions(path: Path, *, directory: bool = False) -> bool:
    if not path.exists():
        return False
    try:
        path.chmod(0o700 if directory else 0o600)
    except OSError:
        return False
    return True
