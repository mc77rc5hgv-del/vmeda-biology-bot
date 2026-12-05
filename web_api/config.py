import json
import os

BLOCKED_HEADER = "X-VMEDA-Account-Blocked"

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
SESSION_SECRET = os.environ.get("SESSION_SECRET", "")
MINIAPP_ACCESS_MODE = os.environ.get("MINIAPP_ACCESS_MODE", "admin_only").strip().lower()
if MINIAPP_ACCESS_MODE not in {"admin_only", "public"}:
    raise RuntimeError("MINIAPP_ACCESS_MODE должен быть admin_only или public")
# CORS: Mini App is served from Telegram's own webview origin, not a fixed domain we control in
# dev -- см. README.md за тем, как сузить это в проде (Telegram сам передаёт Origin: null для
# webview в некоторых клиентах, поэтому жёсткий allowlist по домену тут не всегда применим).
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("WEB_API_ALLOWED_ORIGINS", "*").split(",") if o.strip()]

# A per-account timestamp invalidates old signed credentials while allowing a fresh login.
_cutoffs = json.loads(os.environ.get("VMEDA_AUTH_REVOKED_BEFORE", "{}"))
if not isinstance(_cutoffs, dict) or any(
    not key.isascii() or not key.isdecimal() or type(value) is not int or value <= 0
    for key, value in _cutoffs.items()
):
    raise RuntimeError("VMEDA_AUTH_REVOKED_BEFORE must map user IDs to UNIX timestamps")
AUTH_REVOKED_BEFORE = _cutoffs


def credentials_revoked(user_id: int, issued_at: float) -> bool:
    return issued_at <= AUTH_REVOKED_BEFORE.get(str(user_id), 0)
