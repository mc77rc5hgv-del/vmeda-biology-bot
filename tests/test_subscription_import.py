"""Telegram checkout handlers can be imported before the bot is initialized."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from handlers import subscription_sbp  # noqa: E402

assert callable(subscription_sbp.cb_buy_sub_sbp)
assert "telegram_bot" not in sys.modules
