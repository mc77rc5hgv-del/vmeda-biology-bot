import pytest
from fastapi import HTTPException

from services.account_blocks import BLOCKED_HEADER
from web_api import bot_state, config
from web_api.deps import ensure_miniapp_access


class FakeBot:
    def __init__(self, admins=(), blocked=()):
        self.admins = set(admins)
        self.stats = {"blocked_users": {str(user_id): {} for user_id in blocked}}

    def is_admin(self, user_id):
        return user_id in self.admins


def test_public_mode_checks_blocks(monkeypatch):
    monkeypatch.setattr(config, "MINIAPP_ACCESS_MODE", "public")
    monkeypatch.setattr(bot_state, "refresh_stats", lambda: None)
    monkeypatch.setattr(bot_state, "get_bot_module", lambda: FakeBot(blocked={456}))
    ensure_miniapp_access(123)
    with pytest.raises(HTTPException) as exc_info:
        ensure_miniapp_access(456)
    assert exc_info.value.status_code == 403
    assert exc_info.value.headers[BLOCKED_HEADER] == "1"


def test_admin_only_mode_allows_real_admin(monkeypatch):
    monkeypatch.setattr(config, "MINIAPP_ACCESS_MODE", "admin_only")
    monkeypatch.setattr(bot_state, "refresh_stats", lambda: None)
    monkeypatch.setattr(bot_state, "get_bot_module", lambda: FakeBot({123}))
    ensure_miniapp_access(123)


def test_admin_only_mode_rejects_other_users(monkeypatch):
    monkeypatch.setattr(config, "MINIAPP_ACCESS_MODE", "admin_only")
    monkeypatch.setattr(bot_state, "refresh_stats", lambda: None)
    monkeypatch.setattr(bot_state, "get_bot_module", lambda: FakeBot({123}))
    with pytest.raises(HTTPException) as exc_info:
        ensure_miniapp_access(456)
    assert exc_info.value.status_code == 403
    assert "только администратору" in exc_info.value.detail
