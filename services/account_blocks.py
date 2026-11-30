"""Account-wide admission shared by Telegram and Mini App."""
import asyncio
import time

from aiogram.exceptions import TelegramForbiddenError

BLOCKED_MESSAGE = "Доступ к VMEDA заблокирован администратором."
BLOCKED_HEADER = "X-VMEDA-Account-Blocked"
_lock = asyncio.Lock()


class AccountDeliveryBlocked(TelegramForbiddenError):
    """The account was blocked by a VMEDA administrator."""


def is_blocked(stats, user_id):
    return str(user_id) in stats.get("blocked_users", {})


async def update_block(tb, admin_id, user_id, blocked):
    if not tb.is_admin(admin_id) or tb.is_admin(user_id):
        raise PermissionError("Администраторов нельзя заблокировать или разблокировать.")
    async with _lock:
        rows = tb.stats.setdefault("blocked_users", {})
        key = str(user_id)
        previous = rows.get(key)
        if blocked == (key in rows):
            return False
        if blocked:
            rows[key] = {"admin_id": admin_id, "blocked_at": int(time.time())}
        else:
            del rows[key]
        try:
            await asyncio.wrap_future(tb.save_stats())
        except OSError:
            if previous is None:
                rows.pop(key, None)
            else:
                rows[key] = previous
            raise
        return True
