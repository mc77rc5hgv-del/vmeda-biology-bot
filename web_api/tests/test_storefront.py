from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock

import pytest

from fastapi.testclient import TestClient

from services import storefront_login
from web_api.deps import get_fresh_bot_module
from web_api.main import app
from web_api.routers import storefront

ORIGIN = 'https://store.example.com'
ROOT = storefront.PREFIX


def test_browser_checkout_uses_only_the_telegram_account_that_redeemed_the_code(monkeypatch):
    monkeypatch.setenv('VMEDA_STOREFRONT_ORIGIN', ORIGIN)
    monkeypatch.setattr(storefront_login, 'pending', {})
    calls = []

    class Billing:
        async def checkout(self, *args, expected_price):
            calls.append((*args, expected_price))
            return dict(id='sbp_123', tier_id=2, state='pending', amount_minor=44900, created=1)

        def checkout_url(self, row):
            return 'https://codeepay.xyz/checkout'

    bot = SimpleNamespace(stats={}, is_admin=lambda _: False, _billing_runtime=Billing())
    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, get_fresh_bot_module, lambda: bot)
        with TestClient(app, base_url=ORIGIN) as browser, TestClient(app, base_url=ORIGIN) as other:
            page = browser.get(ROOT)
            assert page.status_code == 200 and page.headers['x-frame-options'] == 'DENY'
            assert browser.get(ROOT + '/assets/store.js').status_code == 200
            checkout = {'tier_id': 2, 'subject': None, 'request_key': 'a' * 32, 'expected_price': 449}
            assert browser.post(ROOT + '/checkout', headers={'Origin': ORIGIN}, json=checkout).status_code == 401
            assert browser.post(ROOT + '/login/start', headers={'Origin': 'https://other.example.com'}).status_code == 403
            login = browser.post(ROOT + '/login/start', headers={'Origin': ORIGIN}).json()
            payload = parse_qs(urlsplit(login['url']).query)['start'][0]
            key = payload.removeprefix(storefront_login.PAYLOAD_PREFIX)
            code = storefront_login.issue(key, 12345)
            assert storefront_login.issue(key, 23456) is None
            assert other.post(ROOT + '/login/finish', headers={'Origin': ORIGIN}, json={'code': code}).status_code == 401
            assert browser.post(ROOT + '/login/finish', headers={'Origin': ORIGIN}, json={'code': code}).status_code == 200
            assert storefront_login.issue(key, 12345) is None
            result = browser.post(ROOT + '/checkout', headers={'Origin': ORIGIN}, json=checkout)
            assert result.status_code == 200 and result.json()['amount_minor'] == 44900
            assert calls == [(12345, 2, None, 'a' * 32, 'web_store', 449)]
            assert browser.post(ROOT + '/logout', headers={'Origin': ORIGIN}).status_code == 200
            assert browser.post(ROOT + '/checkout', headers={'Origin': ORIGIN}, json=checkout).status_code == 401


def test_storefront_is_disabled_without_origin(monkeypatch):
    monkeypatch.delenv('VMEDA_STOREFRONT_ORIGIN', raising=False)
    with TestClient(app) as browser:
        assert browser.get(ROOT).status_code == 404


def test_manual_invoice_routes_require_admin_and_keep_creator_history_separate(monkeypatch):
    from web_api.session import create_session_token

    monkeypatch.setenv('VMEDA_STOREFRONT_ORIGIN', ORIGIN)
    monkeypatch.setattr(storefront_login, 'admin_sessions', {})
    calls = []

    class Billing:
        def public_status(self):
            return {'available': True}

        def manual_history(self, user_id, *, limit, offset):
            calls.append((user_id, limit, offset))
            return []

    ledger = Billing()
    bot = SimpleNamespace(stats={}, is_admin=lambda user_id: user_id == 12345,
                          _billing_runtime=SimpleNamespace(provider=ledger, ledger=ledger))
    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, get_fresh_bot_module, lambda: bot)
        with TestClient(app, base_url=ORIGIN) as browser:
            assert browser.get(ROOT + '/admin').status_code == 200
            assert browser.get(ROOT + '/admin/orders').status_code == 401
            browser.cookies.set(storefront.SESSION, create_session_token(67890, storefront.session_secret()))
            assert browser.get(ROOT + '/admin/orders').status_code == 403
            browser.cookies.set(storefront.SESSION, create_session_token(12345, storefront.session_secret()))
            assert browser.get(ROOT + '/admin/orders').status_code == 401
            login = browser.post(ROOT + '/login/start', headers={'Origin': ORIGIN}).json()
            payload = parse_qs(urlsplit(login['url']).query)['start'][0]
            key = payload.removeprefix(storefront_login.PAYLOAD_PREFIX)
            code = storefront_login.issue(key, 12345)
            assert browser.post(ROOT + '/login/finish', headers={'Origin': ORIGIN}, json={'code': code}).status_code == 200
            assert browser.get(ROOT + '/admin/orders?offset=30').json()['available']
            assert calls == [(12345, 31, 30)]
            with TestClient(app, base_url=ORIGIN) as old_browser:
                old_browser.cookies.update(browser.cookies)
                assert browser.post(ROOT + '/logout', headers={'Origin': ORIGIN}, json={}).status_code == 200
                assert old_browser.get(ROOT + '/admin/orders').status_code == 401


@pytest.mark.asyncio
async def test_bot_issues_storefront_codes_only_in_private_chat(monkeypatch):
    import telegram_bot as tb

    monkeypatch.setenv('VMEDA_STOREFRONT_ORIGIN', ORIGIN)
    monkeypatch.setattr(storefront_login, 'pending', {})
    monkeypatch.setattr(tb, 'save_stats', lambda: None)
    monkeypatch.setitem(tb.stats, 'total_users', set())
    monkeypatch.setitem(tb.stats, 'start_count', 0)
    challenge, _ = storefront_login.begin()
    message = SimpleNamespace(
        text=f'/start {storefront_login.PAYLOAD_PREFIX}{challenge}',
        from_user=SimpleNamespace(id=12345), chat=SimpleNamespace(type='group'), answer=AsyncMock(),
    )
    await tb.cmd_start(message)
    assert storefront_login.pending[challenge].code is None
    assert '<code>' not in message.answer.await_args.args[0]
    message.chat.type = 'private'
    await tb.cmd_start(message)
    code = storefront_login.pending[challenge].code
    assert code and f'<code>{code}</code>' in message.answer.await_args.args[0]
