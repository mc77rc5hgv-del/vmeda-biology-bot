"""Build the Mini App API for the public gateway or the process that owns bot state."""
import asyncio
import os
from contextlib import asynccontextmanager, closing

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import config, learning_rpc
from .limits import RequestLimits, SecurityHeaders
from .routers import diagnostics, readiness
from .sync_transport import BotGateway, OwnerGuard, mode


@asynccontextmanager
async def lifespan(_app):
    if mode() == 'gateway':
        # Validate and snapshot the existing journal before reporting readiness.
        # No owner request is required, so the gateway can start first.
        def prepare_storage():
            from .learning import _connect
            with closing(_connect()):
                pass
        await asyncio.to_thread(prepare_storage)
    from services.offsite_backup import periodic
    backup_task = asyncio.create_task(periodic()) if mode() == 'gateway' else None
    try:
        yield
    finally:
        if backup_task:
            backup_task.cancel()
            await asyncio.gather(backup_task, return_exceptions=True)


sync_mode = mode()
show_docs = sync_mode == 'legacy'
app = FastAPI(
    title="VMEDA web_api", version="0.2.0", lifespan=lifespan,
    docs_url='/docs' if show_docs else None, redoc_url='/redoc' if show_docs else None,
    openapi_url='/openapi.json' if show_docs else None,
)


@app.exception_handler(RequestValidationError)
async def redact_invalid_input(_request: Request, error: RequestValidationError):
    detail = [{key: item[key] for key in ('loc', 'type', 'msg')} for item in error.errors()]
    return JSONResponse({'detail': detail}, status_code=422, headers={'Cache-Control': 'no-store'})


if sync_mode != 'gateway':
    # The gateway forwards all public API calls. Only the owner and legacy modes
    # execute these handlers and need their Telegram and course dependencies.
    from .routers import access, ai, anatomy_runs, auth, learning, me, storefront, subjects, subscriptions, sync
    from .routers import biochemistry_credit

    app.include_router(auth.router)
    app.include_router(me.router)
    app.include_router(access.router)
    app.include_router(subjects.router)
    app.include_router(biochemistry_credit.router)
    app.include_router(ai.router)
    app.include_router(learning.router)
    app.include_router(sync.router)
    app.include_router(anatomy_runs.router)
    app.include_router(subscriptions.router)
    app.include_router(storefront.router)

app.include_router(learning_rpc.router)
app.include_router(diagnostics.router)
app.include_router(readiness.router)

if sync_mode == 'gateway':
    app.add_middleware(BotGateway, url=os.environ.get('BOT_SYNC_URL', ''), token=os.environ.get('BOT_SYNC_TOKEN', ''))
elif sync_mode == 'owner':
    app.add_middleware(OwnerGuard, token=os.environ.get('BOT_SYNC_TOKEN', ''))


app.add_middleware(RequestLimits, gateway=sync_mode == 'gateway')
if sync_mode == 'gateway':
    app.add_middleware(OwnerGuard, token=os.environ.get('BOT_SYNC_TOKEN', ''), internal_only=True)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["X-VMEDA-Subscription-Required", config.BLOCKED_HEADER],
)
app.add_middleware(SecurityHeaders, public_https=sync_mode == 'gateway')


@app.get("/livez")
def healthz() -> dict:
    """Process liveness only; /healthz and /readyz check dependencies."""
    return {"status": "ok"}
