"""Short-lived browser sign-in challenges completed by the Telegram bot."""
import hmac
import os
import re
import secrets
import time
from dataclasses import dataclass

TTL = 300
ADMIN_SESSION_TTL = 30 * 60
MAX_PENDING = 1024
PAYLOAD_PREFIX = 'web_login_'
KEY = re.compile(r'[A-Za-z0-9_-]{22}')


@dataclass
class Challenge:
    browser_key: str
    deadline: float
    user_id: int | None = None
    code: str | None = None
    attempts: int = 0


pending: dict[str, Challenge] = {}
admin_sessions: dict[str, tuple[int, float]] = {}


def origin() -> str:
    return os.environ.get('VMEDA_STOREFRONT_ORIGIN', '').rstrip('/')


def begin() -> tuple[str, str] | None:
    now = time.monotonic()
    for key in [key for key, entry in pending.items() if entry.deadline <= now]:
        pending.pop(key)
    if len(pending) >= MAX_PENDING:
        return None
    key, browser_key = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    pending[key] = Challenge(browser_key, now + TTL)
    return key, browser_key


def issue(key: str, user_id: int) -> str | None:
    entry = pending.get(key) if KEY.fullmatch(key) else None
    if not entry or entry.deadline <= time.monotonic() or entry.user_id not in (None, user_id):
        return None
    if entry.code is None:
        entry.user_id = user_id
        entry.code = f'{secrets.randbelow(100_000_000):08d}'
    return entry.code


def redeem(cookie: str, code: str) -> int | None:
    key, _, browser_key = cookie.partition('.')
    entry = pending.get(key)
    if not entry or entry.deadline <= time.monotonic() or not KEY.fullmatch(browser_key):
        return None
    if not hmac.compare_digest(entry.browser_key, browser_key):
        return None
    entry.attempts += 1
    if entry.code and hmac.compare_digest(entry.code, code):
        pending.pop(key)
        return entry.user_id
    if entry.attempts >= 5:
        pending.pop(key)
    return None


def new_admin_session(user_id: int) -> str:
    now = time.monotonic()
    for token, (_, deadline) in list(admin_sessions.items()):
        if deadline <= now:
            admin_sessions.pop(token)
    token = secrets.token_urlsafe(32)
    admin_sessions[token] = (user_id, now + ADMIN_SESSION_TTL)
    return token


def admin_session_active(token: str, user_id: int) -> bool:
    entry = admin_sessions.get(token)
    if not entry:
        return False
    owner, deadline = entry
    if deadline <= time.monotonic():
        admin_sessions.pop(token)
        return False
    return owner == user_id


def revoke_admin_session(token: str) -> None:
    admin_sessions.pop(token, None)
