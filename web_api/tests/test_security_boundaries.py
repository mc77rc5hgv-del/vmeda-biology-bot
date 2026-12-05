import asyncio

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from web_api.main import app
from web_api.routers.anatomy_runs import ratings
from web_api.routers.subjects import _media_file
from web_api.sync_transport import BotGateway, OwnerGuard


def test_invalid_auth_request_does_not_echo_input():
    private_marker = 'synthetic-request-value'
    with TestClient(app) as client:
        response = client.post('/api/v1/auth/telegram', json={'init_data': {'value': private_marker}})
    assert response.status_code == 422
    assert private_marker not in response.text
    assert all(set(error) == {'loc', 'type', 'msg'} for error in response.json()['detail'])


def test_only_course_media_are_served(tmp_path):
    images = tmp_path / 'images'
    images.mkdir()
    (images / 'lesson.jpg').write_bytes(b'synthetic media')
    (tmp_path / 'unrelated.pdf').write_bytes(b'synthetic unrelated file')
    response = _media_file('images/lesson.jpg', tmp_path, media_dirs=('images',))
    assert response.headers['cache-control'] == 'private, no-store'
    with pytest.raises(HTTPException) as error:
        _media_file('unrelated.pdf', tmp_path, media_dirs=('images',))
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_internal_auth_runs_before_reading_the_body():
    async def unused(*_args):
        pytest.fail('A rejected internal request must not read its body')

    sent = []

    async def send(message):
        sent.append(message)

    guarded = OwnerGuard(unused, 'synthetic-test-secret', internal_only=True)
    await guarded({'type': 'http', 'path': '/internal/sync/learning/get_state', 'headers': []}, unused, send)
    assert sent[0]['status'] == 403


@pytest.mark.asyncio
async def test_leaderboard_returns_display_fields_only(monkeypatch):
    import telegram_bot as tb

    user_id = '123456789'
    monkeypatch.setitem(tb.stats['user_names'], user_id, f'Пользователь {user_id}')
    monkeypatch.delitem(tb.stats['user_username'], user_id, raising=False)
    monkeypatch.setattr('services.anatomy_sync.scores', lambda *_args: {
        user_id: {'correct': 8, 'total': 10, 'attempts': 1, 'internal_note': 'synthetic-only'},
    })
    result = await ratings('part', int(user_id), tb)
    assert result == {'own_rank': 1, 'entries': [
        {'rank': 1, 'name': 'Участник', 'correct': 8, 'total': 10, 'attempts': 1},
    ]}


@pytest.mark.asyncio
async def test_ai_lane_saturation_keeps_other_api_routes_available():
    ai_started, release = asyncio.Event(), asyncio.Event()

    async def mock_owner(request):
        if request.url.path == '/api/v1/ai/solve':
            ai_started.set()
            await release.wait()
        return httpx.Response(200, json={'ok': True})

    gateway = BotGateway(None, 'http://owner.test', 'synthetic-test-secret', max_active=2, max_ai=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_owner)) as upstream:
        gateway._client = upstream
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gateway), base_url='http://gateway.test') as client:
            first = asyncio.create_task(client.post('/api/v1/ai/solve', json={'mode': 'text'}))
            try:
                await ai_started.wait()
                assert (await client.get('/api/v1/subscriptions/catalog')).status_code == 200
                assert (await client.post('/api/v1/ai/solve', json={'mode': 'text'})).status_code == 429
            finally:
                release.set()
                assert (await first).status_code == 200
    assert gateway._active == 0
