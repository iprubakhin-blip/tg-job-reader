from tgjob.common.errors import AppError


class FloodWaitDeferred(AppError):
    def __init__(self, seconds: int) -> None:
        self.seconds = seconds
        super().__init__("TELEGRAM_FLOOD_WAIT", f"Telegram requested a {seconds}s wait.", 503)
