import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from getpass import getpass
from math import ceil
from pathlib import Path
from time import monotonic
from typing import Protocol, cast

from telethon import TelegramClient, utils
from telethon.errors import (
    ApiIdInvalidError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeEmptyError,
    PhoneCodeExpiredError,
    PhoneCodeHashEmptyError,
    PhoneCodeInvalidError,
    PhoneNumberBannedError,
    PhoneNumberFloodError,
    PhoneNumberInvalidError,
    PhoneNumberUnoccupiedError,
    RPCError,
    SendCodeUnavailableError,
    SessionPasswordNeededError,
)

from tgjob.common.errors import AppError
from tgjob.common.security import harden_file_permissions
from tgjob.settings import ReaderSettings


@dataclass(slots=True)
class AuthStatus:
    session_present: bool
    authorized: bool
    connected: bool
    account_id: int | None = None
    username: str | None = None


@dataclass(frozen=True, slots=True)
class AuthCodeDelivery:
    method: str
    code_length: int | None
    next_method: str | None
    retry_after_seconds: int | None


class SentCodeResponse(Protocol):
    type: object
    phone_code_hash: str
    next_type: object | None
    timeout: int | None


_CODE_METHODS = {
    "SentCodeTypeApp": "Telegram app (service chat 'Telegram', sender 777000)",
    "SentCodeTypeSms": "SMS",
    "SentCodeTypeFirebaseSms": "SMS",
    "SentCodeTypeFragmentSms": "Fragment SMS",
    "SentCodeTypeCall": "voice call",
    "SentCodeTypeFlashCall": "flash call",
    "SentCodeTypeMissedCall": "missed call",
    "SentCodeTypeEmailCode": "email configured in Telegram",
    "SentCodeTypeSmsWord": "SMS word",
    "SentCodeTypeSmsPhrase": "SMS phrase",
    "SentCodeTypeSetUpEmailRequired": "email setup in an official Telegram client",
    "CodeTypeSms": "SMS",
    "CodeTypeCall": "voice call",
    "CodeTypeFlashCall": "flash call",
    "CodeTypeMissedCall": "missed call",
    "CodeTypeFragmentSms": "Fragment SMS",
}


def build_auth_client(settings: ReaderSettings, *, receive_updates: bool = False) -> TelegramClient:
    if settings.telegram_api_id is None or settings.telegram_api_hash is None:
        raise AppError("CONFIG_ERROR", "TELEGRAM_API_ID and TELEGRAM_API_HASH are required.")
    settings.telegram_session_path.parent.mkdir(parents=True, exist_ok=True)
    harden_file_permissions(settings.telegram_session_path.parent, directory=True)
    return TelegramClient(
        str(settings.telegram_session_path),
        settings.telegram_api_id,
        settings.telegram_api_hash.get_secret_value(),
        receive_updates=receive_updates,
    )


async def login(
    settings: ReaderSettings,
    phone: str,
    code: str | None = None,
    on_code_sent: Callable[[AuthCodeDelivery], None] | None = None,
    on_resend_wait: Callable[[int], None] | None = None,
) -> AuthStatus:
    normalized_phone = utils.parse_phone(phone)
    if normalized_phone is None:
        raise AppError(
            "INVALID_PHONE_NUMBER",
            "Enter the phone in international format, for example +375291234567.",
        )
    client = build_auth_client(settings)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            sent = await _request_login_code(client, normalized_phone)
            sent_at = monotonic()
            resend_count = 0
            while True:
                delivery = describe_code_delivery(sent)
                if on_code_sent is not None:
                    on_code_sent(delivery)
                supplied_code = code or getpass(
                    "Telegram login code (or :resend after the shown timeout): "
                )
                if code is None and supplied_code.strip().casefold() == ":resend":
                    if delivery.next_method is None:
                        raise AppError(
                            "LOGIN_RESEND_UNAVAILABLE",
                            "Telegram did not advertise another delivery method.",
                        )
                    if resend_count >= 2:
                        raise AppError(
                            "LOGIN_RESEND_LIMIT",
                            "This login command allows at most two explicit fallback requests.",
                            429,
                        )
                    remaining = max(
                        0,
                        ceil((delivery.retry_after_seconds or 0) - (monotonic() - sent_at)),
                    )
                    if remaining and on_resend_wait is not None:
                        on_resend_wait(remaining)
                    if remaining:
                        await asyncio.sleep(remaining)
                    sent = await _request_login_code(client, normalized_phone)
                    sent_at = monotonic()
                    resend_count += 1
                    continue
                break
            if not supplied_code.strip():
                raise AppError("EMPTY_LOGIN_CODE", "Telegram login code must not be empty.")
            try:
                await client.sign_in(
                    phone=normalized_phone,
                    code=supplied_code.strip(),
                    phone_code_hash=sent.phone_code_hash,
                )
            except SessionPasswordNeededError:
                password = getpass("Telegram 2FA password: ")
                if not password:
                    raise AppError(
                        "EMPTY_2FA_PASSWORD", "Telegram 2FA password must not be empty."
                    ) from None
                try:
                    await client.sign_in(password=password)
                except PasswordHashInvalidError as exc:
                    raise AppError(
                        "INVALID_2FA_PASSWORD", "Telegram rejected the 2FA password."
                    ) from exc
            except (PhoneCodeInvalidError, PhoneCodeEmptyError, PhoneCodeHashEmptyError) as exc:
                raise AppError("INVALID_LOGIN_CODE", "Telegram rejected the login code.") from exc
            except PhoneCodeExpiredError as exc:
                raise AppError(
                    "LOGIN_CODE_EXPIRED",
                    "The Telegram login code expired; request a new one later.",
                ) from exc
            except PhoneNumberUnoccupiedError as exc:
                raise AppError(
                    "PHONE_NOT_REGISTERED",
                    "This phone number has no existing Telegram account; sign-up is not supported.",
                ) from exc
            except FloodWaitError as exc:
                raise AppError(
                    "LOGIN_RATE_LIMITED",
                    f"Telegram requires waiting {int(exc.seconds)} seconds before another login attempt.",
                    429,
                ) from exc
            except (RPCError, TimeoutError, ConnectionError, OSError) as exc:
                raise AppError(
                    "TELEGRAM_AUTH_UNAVAILABLE",
                    "Telegram authentication is temporarily unavailable.",
                    503,
                ) from exc
        if not await client.is_user_authorized():
            raise AppError("AUTH_REQUIRED", "Telegram authorization did not complete.")
        account = await client.get_me()
        harden_file_permissions(settings.telegram_session_path)
        return AuthStatus(
            session_present=settings.telegram_session_path.exists(),
            authorized=True,
            connected=True,
            account_id=int(account.id),
            username=getattr(account, "username", None),
        )
    finally:
        await client.disconnect()


async def login_with_qr(
    settings: ReaderSettings,
    on_qr_ready: Callable[[str, int], None],
) -> AuthStatus:
    client = build_auth_client(settings, receive_updates=True)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            try:
                challenge = await client.qr_login()
                lifetime = max(
                    1,
                    int((challenge.expires - datetime.now(UTC)).total_seconds()),
                )
                on_qr_ready(challenge.url, lifetime)
                await challenge.wait()
            except SessionPasswordNeededError:
                password = getpass("Telegram 2FA password: ")
                if not password:
                    raise AppError(
                        "EMPTY_2FA_PASSWORD", "Telegram 2FA password must not be empty."
                    ) from None
                try:
                    await client.sign_in(password=password)
                except PasswordHashInvalidError as exc:
                    raise AppError(
                        "INVALID_2FA_PASSWORD", "Telegram rejected the 2FA password."
                    ) from exc
            except TimeoutError as exc:
                raise AppError(
                    "QR_LOGIN_EXPIRED", "The Telegram QR login code expired; run the command again."
                ) from exc
            except ApiIdInvalidError as exc:
                raise AppError(
                    "INVALID_TELEGRAM_API_CREDENTIALS",
                    "Telegram rejected TELEGRAM_API_ID or TELEGRAM_API_HASH.",
                ) from exc
            except (RPCError, ConnectionError, OSError) as exc:
                raise AppError(
                    "TELEGRAM_AUTH_UNAVAILABLE",
                    "Telegram QR authentication is temporarily unavailable.",
                    503,
                ) from exc
        if not await client.is_user_authorized():
            raise AppError("AUTH_REQUIRED", "Telegram QR authorization did not complete.")
        account = await client.get_me()
        harden_file_permissions(settings.telegram_session_path)
        return AuthStatus(
            session_present=settings.telegram_session_path.exists(),
            authorized=True,
            connected=True,
            account_id=int(account.id),
            username=getattr(account, "username", None),
        )
    finally:
        await client.disconnect()


def describe_code_delivery(sent: object) -> AuthCodeDelivery:
    delivery = getattr(sent, "type", None)
    next_delivery = getattr(sent, "next_type", None)
    raw_length = getattr(delivery, "length", None)
    raw_timeout = getattr(sent, "timeout", None)
    return AuthCodeDelivery(
        method=_CODE_METHODS.get(type(delivery).__name__, "Telegram-selected method"),
        code_length=raw_length if isinstance(raw_length, int) and raw_length > 0 else None,
        next_method=_CODE_METHODS.get(type(next_delivery).__name__)
        if next_delivery is not None
        else None,
        retry_after_seconds=raw_timeout
        if isinstance(raw_timeout, int) and raw_timeout > 0
        else None,
    )


async def _request_login_code(client: TelegramClient, phone: str) -> SentCodeResponse:
    try:
        return cast(SentCodeResponse, await client.send_code_request(phone))
    except PhoneNumberInvalidError as exc:
        raise AppError(
            "INVALID_PHONE_NUMBER",
            "Telegram rejected the phone number; use full international format.",
        ) from exc
    except PhoneNumberBannedError as exc:
        raise AppError(
            "PHONE_NUMBER_BANNED", "Telegram reports that this phone number is banned."
        ) from exc
    except (PhoneNumberFloodError, SendCodeUnavailableError) as exc:
        raise AppError(
            "LOGIN_CODE_UNAVAILABLE",
            "Telegram temporarily exhausted the available delivery methods. Do not retry "
            "repeatedly; wait before trying again and check the Telegram service chat "
            "(sender 777000) on an already signed-in device.",
            429,
        ) from exc
    except ApiIdInvalidError as exc:
        raise AppError(
            "INVALID_TELEGRAM_API_CREDENTIALS",
            "Telegram rejected TELEGRAM_API_ID or TELEGRAM_API_HASH.",
        ) from exc
    except FloodWaitError as exc:
        raise AppError(
            "LOGIN_RATE_LIMITED",
            f"Telegram requires waiting {int(exc.seconds)} seconds before another login attempt.",
            429,
        ) from exc
    except (RPCError, TimeoutError, ConnectionError, OSError) as exc:
        raise AppError(
            "TELEGRAM_AUTH_UNAVAILABLE",
            "Telegram authentication is temporarily unavailable.",
            503,
        ) from exc


async def status(settings: ReaderSettings) -> AuthStatus:
    session_present = settings.telegram_session_path.is_file()
    if not session_present:
        return AuthStatus(False, False, False)
    client = build_auth_client(settings)
    try:
        await client.connect()
        authorized = await client.is_user_authorized()
        account = await client.get_me() if authorized else None
        return AuthStatus(
            session_present=True,
            authorized=authorized,
            connected=client.is_connected(),
            account_id=int(account.id) if account else None,
            username=getattr(account, "username", None) if account else None,
        )
    finally:
        await client.disconnect()


async def logout(settings: ReaderSettings) -> None:
    client: TelegramClient | None = None
    try:
        if settings.telegram_session_path.is_file():
            client = build_auth_client(settings)
            await client.connect()
            if await client.is_user_authorized():
                await client.log_out()
    finally:
        try:
            if client is not None and client.is_connected():
                await client.disconnect()
        finally:
            for suffix in ("", "-journal", "-wal", "-shm"):
                target = Path(str(settings.telegram_session_path) + suffix)
                if target.is_file():
                    target.unlink()
