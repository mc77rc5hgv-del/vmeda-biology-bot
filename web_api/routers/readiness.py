"""Read-only dependency readiness; never creates a database or exposes identities."""
import asyncio
import hmac
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import httpx
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import JSONResponse

router = APIRouter(tags=['health'])


class ReadinessProbe:
    """Share a short-lived dependency check across callers in the service loop."""
    def __init__(self):
        self.loop = None
        self.pending = None
        self.last = None
        self.until = 0.0

    async def get(self, check):
        loop = asyncio.get_running_loop()
        if self.loop is not loop:
            self.loop, self.pending, self.last, self.until = loop, None, None, 0.0
        if loop.time() < self.until:
            return self.last
        if self.pending is None:
            self.pending = loop.create_task(self._run(check))
        return await asyncio.shield(self.pending)

    async def _run(self, check):
        try:
            try:
                self.last = await asyncio.wait_for(check(), timeout=6.0)
            except Exception:
                self.last = {'dependencies': False}
            ttl = 2.0 if all(self.last.values()) else 0.25
            self.until = asyncio.get_running_loop().time() + ttl
            return self.last
        finally:
            self.pending = None


_public_probe = ReadinessProbe()
_owner_probe = ReadinessProbe()
_storage_probe = ReadinessProbe()


def storage_ready():
    path = Path(os.environ.get('MINIAPP_LEARNING_DB') or str(Path(os.environ.get('STATS_DIR', '.')) / 'miniapp_learning.sqlite3')).resolve()
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            return bool(db.execute(
                'SELECT 1 FROM sqlite_master WHERE type="table" AND name="learning_materials"').fetchone())
    except (sqlite3.Error, OSError):
        return False


async def remote_ready(url, endpoint):
    try:
        async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
            r = await client.get(url.rstrip('/') + endpoint, headers={'X-Vmeda-Sync-Token': os.environ.get('BOT_SYNC_TOKEN', '')})
        return r.status_code == 200 and r.json().get('status') == 'ready'
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


async def checks(*, include_learning=True):
    from ..sync_transport import mode
    current = mode()
    if current == 'gateway':
        storage, owner = await asyncio.gather(asyncio.to_thread(storage_ready), remote_ready(
            os.environ.get('BOT_SYNC_URL', ''), '/internal/sync/owner-ready'))
        return {'learning': storage, 'owner': owner}
    if current == 'owner':
        from ..bot_state import get_bot_module
        tb = get_bot_module()
        owner = bool(getattr(tb, '_sync_owner_running', False) and isinstance(tb.stats.get('total_users'), set))
        learning = await remote_ready(os.environ.get('LEARNING_BACKEND_URL', ''), '/internal/sync/storage') if include_learning else True
        enabled = os.environ.get('CODEEPAY_ENABLED', 'false').lower().strip() in ('true', '1')
        billing = True
        if enabled:
            from services.payments.runtime import runtime
            service = runtime(tb)
            task = getattr(service, 'poll_task', None)
            billing = bool(service and task and not task.done() and service.provider.public_status()['available']
                           and service.provider_healthy and time.time() - max(service.last_poll_at, getattr(service, "last_poll_progress_at", 0)) < 90)
            if billing:
                try:
                    with service.ledger.connect() as db:
                        billing = bool(db.execute(
                            'SELECT 1 FROM sqlite_master WHERE type="table" AND name="orders"').fetchone())
                except (sqlite3.Error, OSError):
                    billing = False
        return {'owner': owner, 'learning': learning, 'billing': billing}
    return {'learning': await asyncio.to_thread(storage_ready)}


@router.get('/internal/sync/owner-ready')
async def owner_ready(x_vmeda_sync_token: str = Header(default='')):
    token = os.environ.get('BOT_SYNC_TOKEN', '')
    if not token or not hmac.compare_digest(token.encode(), x_vmeda_sync_token.encode()):
        raise HTTPException(403, detail='Нет доступа')
    if os.environ.get('BOT_SYNC_MODE') != 'owner':
        raise HTTPException(404, detail='Не найдено')
    # Gateway already checks its local database. Owner admission MUST NOT
    # require that gateway to be routed before its healthcheck has passed.
    result = await _owner_probe.get(lambda: checks(include_learning=False))
    good = all(result.values())
    return JSONResponse({'status': 'ready' if good else 'unavailable'}, status_code=200 if good else 503)


@router.get('/internal/sync/storage')
async def storage(x_vmeda_sync_token: str = Header(default='')):
    token = os.environ.get('BOT_SYNC_TOKEN', '')
    if not token or not hmac.compare_digest(token.encode(), x_vmeda_sync_token.encode()):
        raise HTTPException(403, detail='Нет доступа')
    if os.environ.get('BOT_SYNC_MODE') != 'gateway':
        raise HTTPException(404, detail='Не найдено')
    async def storage_check():
        return {'storage': await asyncio.to_thread(storage_ready)}

    good = all((await _storage_probe.get(storage_check)).values())
    return JSONResponse({'status': 'ready' if good else 'unavailable'}, status_code=200 if good else 503)


@router.get('/healthz')
@router.get('/readyz')
async def readiness():
    result = await _public_probe.get(checks)
    ready = all(result.values())
    return JSONResponse({'status': 'ready' if ready else 'unavailable'},
                        status_code=200 if ready else 503, headers={'Cache-Control': 'no-store'})


@router.get('/internal/sync/operations')
async def operations(x_vmeda_sync_token: str = Header(default='')):
    token = os.environ.get('BOT_SYNC_TOKEN', '')
    if not token or not hmac.compare_digest(token.encode(), x_vmeda_sync_token.encode()):
        raise HTTPException(403, detail='Нет доступа')
    from services.offsite_backup import status as backup_status
    result = {'backup': dict(backup_status), 'dependencies': await checks()}
    if os.environ.get('BOT_SYNC_MODE') == 'owner':
        from ..bot_state import get_bot_module
        from services.payments.runtime import runtime
        tb = get_bot_module()
        service = runtime(tb)
        result['billing'] = {'active_checkouts': service._create_waiting, 'checkout_limit': service._max_create_waiting, 'active_verifications': len(service._checking), 'poll_progress_age_seconds': max(0, time.time() - max(service.last_poll_at, service.last_poll_progress_at))} if service else None
        writer = getattr(tb, '_stats_writer', None)
        result['stats_writer'] = {'pending_barriers': len(writer._waiters), 'generation': writer._generation} if writer else None
    return result
