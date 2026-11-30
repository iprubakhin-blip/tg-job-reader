from dataclasses import dataclass


@dataclass(slots=True)
class AppError(Exception):
    code: str
    message: str
    status_code: int = 400

    def __str__(self) -> str:
        return self.message


class AuthenticationRequired(AppError):
    def __init__(self) -> None:
        super().__init__("AUTH_REQUIRED", "Telegram authentication is required.", 503)


class NotFoundError(AppError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message, 404)
