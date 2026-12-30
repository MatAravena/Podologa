"""
Emails the developer about serious failures.

Anything logged at ERROR (ours or a library's) is emailed to DEV_ALERT_EMAIL, so
reporting a new kind of failure only takes a `log.error(...)`. Unhandled request
errors get there through `ErrorAlertMiddleware`.

Tracebacks leave our servers by email, so `_redact` strips patient data and tokens.
Still, never log names, notes or phones.
"""
import html
import logging
import re
import threading
import time

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse

from config import settings
from notifications.mailer import _send_html

log = logging.getLogger(__name__)

REPEAT_AFTER = 3600      # same error again: at most one email per hour
MAX_PER_HOUR = 10        # per logger, so noisy browser reports can't silence backend errors


def redact_path(path: str) -> str:
    """Hide the private tokens in patient links."""
    parts = path.split("?")[0].split("/")
    return "/".join("[token]" if len(p) >= 20 else p for p in parts)


_PRIVATE = [
    (re.compile(r"[^\s@<>'\"(){}=:,]+@[^\s@<>'\"(){},]+\.\w+"), "[email]"),
    (re.compile(r"(access_token=)[^&\s'\"]+"), r"\1[token]"),
    (re.compile(r"(DETAIL:).*"), r"\1 [datos ocultos]"),            # Postgres prints the row
    (re.compile(r"('input': |input_value=).*"), r"\1[datos ocultos]"),  # Pydantic prints the value
]


def _redact(text: str) -> str:
    for pattern, replacement in _PRIVATE:
        text = pattern.sub(replacement, text)
    return text


def send_alert(subject: str, body: str) -> None:
    """HTTPS API first: Railway blocks SMTP below its Pro plan."""
    content = f"<pre style='white-space:pre-wrap'>{html.escape(body)}</pre>"
    if settings.RESEND_API_KEY:
        httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {settings.RESEND_API_KEY}"},
            json={
                "from": settings.ALERT_FROM,
                "to": [settings.DEV_ALERT_EMAIL],
                "subject": subject,
                "html": content,
            },
            timeout=15,
        ).raise_for_status()
    else:
        _send_html(settings.DEV_ALERT_EMAIL, subject, content, "ALERT")


def _send_quietly(subject: str, body: str) -> None:
    try:
        send_alert(subject, body)
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not email the alert: %s", exc)  # WARNING: must not trigger another alert


class EmailAlertHandler(logging.Handler):
    # ponytail: counters live in memory, so they reset on restart and aren't shared between workers
    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.setFormatter(logging.Formatter("%(asctime)s %(name)s\n\n%(message)s"))
        self._last_sent: dict[tuple, float] = {}

    def _should_send(self, record: logging.LogRecord) -> bool:
        now = time.monotonic()
        self._last_sent = {k: t for k, t in self._last_sent.items() if now - t < REPEAT_AFTER}
        key = (record.name, record.lineno, record.getMessage())
        if key in self._last_sent or sum(k[0] == record.name for k in self._last_sent) >= MAX_PER_HOUR:
            return False
        self._last_sent[key] = now
        return True

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if not self._should_send(record):
                return
            first_line = (record.getMessage().splitlines() or [""])[0]
            subject = f"[Libélula {settings.APP_ENV}] {first_line[:120]}"
            # In a thread: a slow mail server must not hold up the request.
            threading.Thread(target=_send_quietly, args=(_redact(subject), _redact(self.format(record))), daemon=True).start()
        except Exception:  # noqa: BLE001
            self.handleError(record)


def setup_alerts() -> None:
    logging.basicConfig()  # keep printing to the Railway logs too
    root = logging.getLogger()
    if not settings.DEV_ALERT_EMAIL:
        log.warning("DEV_ALERT_EMAIL is empty: errors will not be emailed")
    elif not any(isinstance(h, EmailAlertHandler) for h in root.handlers):
        root.addHandler(EmailAlertHandler())


class ErrorAlertMiddleware:
    """Logs unhandled errors and answers a clean 500.

    Must sit inside CORSMiddleware: otherwise the browser can't read the 500.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        started = False

        async def tracked_send(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, tracked_send)
        except Exception as exc:  # noqa: BLE001
            path = redact_path(Request(scope).url.path)
            log.error("%s %s failed: %s", scope["method"], path, type(exc).__name__, exc_info=exc)
            if started:  # e.g. a background task: the client already has its response
                raise
            response = JSONResponse({"detail": "Error interno. Intenta nuevamente."}, status_code=500)
            await response(scope, receive, send)
