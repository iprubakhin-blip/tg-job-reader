import asyncio
import sys

import typer

from tgjob.common.errors import AppError
from tgjob.settings import get_reader_settings
from tgjob.telegram import auth as auth_service

app = typer.Typer(help="Manage the sensitive Telegram user session.")


@app.command("login")
def auth_login() -> None:
    """Interactively authorize and persist a local SQLiteSession."""
    settings = get_reader_settings()
    phone = settings.telegram_phone or typer.prompt("Telegram phone", hide_input=True)
    try:
        result = asyncio.run(
            auth_service.login(
                settings,
                phone,
                on_code_sent=_show_code_delivery,
                on_resend_wait=_show_resend_wait,
            )
        )
    except AppError as exc:
        typer.echo(f"Authentication failed [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(1) from None
    typer.echo("Authorized: yes")
    typer.echo(f"Account ID: {result.account_id}")
    typer.echo(f"Username: {result.username or '-'}")


def _show_code_delivery(delivery: auth_service.AuthCodeDelivery) -> None:
    typer.echo("Telegram accepted the login-code request.")
    typer.echo(f"Delivery method: {delivery.method}")
    if delivery.code_length is not None:
        typer.echo(f"Expected code length: {delivery.code_length}")
    if delivery.next_method is not None:
        wait = (
            f" after about {delivery.retry_after_seconds} seconds"
            if delivery.retry_after_seconds is not None
            else " later"
        )
        typer.echo(f"Telegram may offer {delivery.next_method}{wait}.")
        typer.echo("After that timeout, enter :resend at the code prompt to request the fallback.")
    typer.echo(
        "If delivery is Telegram app, check the service chat on every signed-in device, not SMS."
    )


def _show_resend_wait(seconds: int) -> None:
    typer.echo(f"Waiting {seconds} seconds before the Telegram-approved fallback request...")


@app.command("qr-login")
def auth_qr_login() -> None:
    """Authorize by scanning a QR code from an already signed-in official Telegram app."""
    try:
        result = asyncio.run(auth_service.login_with_qr(get_reader_settings(), _show_qr_code))
    except AppError as exc:
        typer.echo(f"Authentication failed [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(1) from None
    typer.echo("Authorized: yes")
    typer.echo(f"Account ID: {result.account_id}")
    typer.echo(f"Username: {result.username or '-'}")


def _show_qr_code(url: str, lifetime_seconds: int) -> None:
    import qrcode

    qr = qrcode.QRCode(border=2)
    qr.add_data(url)
    qr.make(fit=True)
    typer.echo("Scan this QR in Telegram: Settings -> Devices -> Link Desktop Device")
    typer.echo(f"The QR expires in about {lifetime_seconds} seconds.")
    qr.print_ascii(out=sys.stdout, invert=True)
    typer.echo("Waiting for the scan...")


@app.command("status")
def auth_status() -> None:
    result = asyncio.run(auth_service.status(get_reader_settings()))
    typer.echo(f"session_present: {str(result.session_present).lower()}")
    typer.echo(f"authorized: {str(result.authorized).lower()}")
    typer.echo(f"connected: {str(result.connected).lower()}")
    typer.echo(f"account_id: {result.account_id or '-'}")
    typer.echo(f"username: {result.username or '-'}")


@app.command("logout")
def auth_logout(yes: bool = typer.Option(False, "--yes")) -> None:
    if not yes and not typer.confirm("Revoke Telegram authorization and delete the local session?"):
        raise typer.Abort()
    asyncio.run(auth_service.logout(get_reader_settings()))
    typer.echo("Telegram session revoked and local session files removed.")
