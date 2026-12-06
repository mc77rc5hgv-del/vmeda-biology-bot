"""Standalone browser storefront using the existing subscription settlement owner."""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt, constr

from services import storefront_login
from services.account_blocks import BLOCKED_MESSAGE, is_blocked
from services.payments.contracts import PaymentMismatch, ProviderNotReady
from services.payments.runtime import available, runtime

from .. import config
from ..deps import get_fresh_bot_module
from ..limits import user_limiter
from ..schemas import InvoiceRequest
from ..session import SESSION_TTL_SECONDS, SessionTokenError, create_session_token, verify_session_token
from ..subscription_catalog import subscription_catalog

PREFIX = '/api/v1/web-store'
SESSION = '__Host-vmeda-store-session'
ADMIN_SESSION = '__Host-vmeda-store-admin'
CHALLENGE = '__Host-vmeda-store-challenge'
SOURCE = 'web_store'
ASSETS = Path(__file__).resolve().parents[1] / 'storefront_assets'
HEADERS = {
    'Cache-Control': 'no-store',
    'Referrer-Policy': 'no-referrer',
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; "
                               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
}
router = APIRouter(prefix=PREFIX, tags=['web-store'], include_in_schema=False)


def enabled(request: Request, response: Response):
    origin = storefront_login.origin()
    if not origin.startswith('https://') or not config.SESSION_SECRET:
        raise HTTPException(404, 'Витрина недоступна')
    supplied = request.headers.get('origin')
    if (supplied or request.method == 'POST') and supplied != origin:
        raise HTTPException(403, 'Открой витрину в браузере')
    response.headers['Cache-Control'] = 'no-store'


def session_secret():
    return config.SESSION_SECRET + ':browser-storefront:v1'


def store_user(request: Request, _=Depends(enabled), tb=Depends(get_fresh_bot_module)):
    try:
        user_id = verify_session_token(request.cookies.get(SESSION, ''), session_secret())
    except SessionTokenError as exc:
        raise HTTPException(401, 'Войди через Telegram') from exc
    if is_blocked(tb.stats, user_id):
        raise HTTPException(403, BLOCKED_MESSAGE)
    if not user_limiter.allow(f'web-store:{user_id}', 60):
        raise HTTPException(429, 'Слишком много запросов. Попробуй через минуту.')
    return user_id


def cookie(response, name, value, max_age):
    response.set_cookie(name, value, max_age=max_age, secure=True, httponly=True, samesite='strict')


@router.get('', dependencies=[Depends(enabled)])
async def page():
    return FileResponse(ASSETS / 'index.html', headers=HEADERS)


@router.get('/admin', dependencies=[Depends(enabled)])
async def admin_page():
    return FileResponse(ASSETS / 'admin.html', headers=HEADERS)


@router.get('/assets/{filename}', dependencies=[Depends(enabled)])
async def asset(filename: str):
    if filename not in {'store.js', 'store.css', 'admin.js'}:
        raise HTTPException(404)
    media_type = 'text/javascript' if filename.endswith('.js') else 'text/css'
    return FileResponse(ASSETS / filename, media_type=media_type, headers=HEADERS)


@router.post('/login/start', dependencies=[Depends(enabled)])
async def start_login(response: Response):
    if not user_limiter.allow('web-store:login', 120) or not (challenge := storefront_login.begin()):
        raise HTTPException(429, 'Слишком много запросов. Попробуй через минуту.')
    key, browser_key = challenge
    cookie(response, CHALLENGE, f'{key}.{browser_key}', storefront_login.TTL)
    return {'url': f'https://t.me/VMEDA_examen_bot?start={storefront_login.PAYLOAD_PREFIX}{key}'}


class Code(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: constr(pattern=r'^[0-9]{8}$')


@router.post('/login/finish', dependencies=[Depends(enabled)])
async def finish_login(body: Code, request: Request, response: Response, tb=Depends(get_fresh_bot_module)):
    user_id = storefront_login.redeem(request.cookies.get(CHALLENGE, ''), body.code)
    if user_id is None:
        raise HTTPException(401, 'Код неверный или истёк. Проверь его или запроси новый.')
    if is_blocked(tb.stats, user_id):
        raise HTTPException(403, BLOCKED_MESSAGE)
    cookie(response, CHALLENGE, '', 0)
    cookie(response, SESSION, create_session_token(user_id, session_secret()), SESSION_TTL_SECONDS)
    storefront_login.revoke_admin_session(request.cookies.get(ADMIN_SESSION, ''))
    if tb.is_admin(user_id):
        cookie(response, ADMIN_SESSION, storefront_login.new_admin_session(user_id), storefront_login.ADMIN_SESSION_TTL)
    else:
        cookie(response, ADMIN_SESSION, '', 0)
    return {'ok': True}


@router.post('/logout', dependencies=[Depends(enabled)])
async def logout(request: Request, response: Response):
    storefront_login.revoke_admin_session(request.cookies.get(ADMIN_SESSION, ''))
    cookie(response, ADMIN_SESSION, '', 0)
    cookie(response, SESSION, '', 0)
    cookie(response, CHALLENGE, '', 0)
    return {'ok': True}


@router.get('/catalog')
async def catalog(user_id: int = Depends(store_user), tb=Depends(get_fresh_bot_module)):
    result = subscription_catalog(tb, user_id)
    return {'account_id': user_id, 'available': available(tb), 'current': result['current'],
            'plans': [plan for plan in result['plans'] if plan['price_rub'] > 0]}


class Checkout(InvoiceRequest):
    request_key: constr(pattern=r'^[a-f0-9]{32}$')
    expected_price: StrictInt = Field(gt=0)


def order_summary(service, row):
    return {'id': row['id'], 'tier_id': row['tier_id'], 'status': row['state'],
            'amount_minor': row['amount_minor'], 'created': row['created'],
            'url': service.checkout_url(row) if row['state'] == 'pending' else None}


@router.get('/orders')
async def orders(user_id: int = Depends(store_user), tb=Depends(get_fresh_bot_module)):
    service = runtime(tb)
    return {'orders': [] if not service else [
        order_summary(service, row) for row in service.ledger.history(user_id, limit=30)
        if row.get('kind', 'subscription') == 'subscription'
    ]}


@router.post('/checkout')
async def checkout(body: Checkout, user_id: int = Depends(store_user), tb=Depends(get_fresh_bot_module)):
    if not user_limiter.allow(f'web-store:checkout:{user_id}', 8):
        raise HTTPException(429, 'Слишком много запросов. Попробуй через минуту.')
    service = runtime(tb)
    if not service:
        raise HTTPException(503, 'СБП временно недоступна')
    try:
        row = await service.checkout(
            user_id, body.tier_id, body.subject, body.request_key, SOURCE, expected_price=body.expected_price,
        )
    except (ProviderNotReady, PaymentMismatch) as exc:
        raise HTTPException(503, 'Счёт пока недоступен. Проверь историю перед повтором.') from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return order_summary(service, row)


async def store_admin(request: Request, user_id: int = Depends(store_user), tb=Depends(get_fresh_bot_module)):
    if not tb.is_admin(user_id):
        raise HTTPException(403, 'Этот кабинет доступен только администраторам VMEDA')
    if not storefront_login.admin_session_active(request.cookies.get(ADMIN_SESSION, ''), user_id):
        raise HTTPException(401, 'Сессия администратора завершена. Войди заново.')
    return user_id


class ManualInvoice(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    amount: StrictInt = Field(gt=0, le=2_147_483_647)
    reference: str = Field(default='', max_length=160)
    request_key: constr(pattern=r'^[a-f0-9]{32}$')


def manual_summary(service, row):
    result = order_summary(service, row)
    result.update(reference=row['subject'] or '', status='paid' if row['state'] == 'applied' else row['state'])
    return result


@router.get('/admin/orders')
async def admin_orders(offset: int = 0, admin_id: int = Depends(store_admin), tb=Depends(get_fresh_bot_module)):
    service = runtime(tb)
    rows = service.ledger.manual_history(admin_id, limit=31, offset=max(offset, 0)) if service else []
    return {'available': available(tb), 'orders': [manual_summary(service, row) for row in rows[:30]],
            'has_more': len(rows) > 30}


@router.post('/admin/orders')
async def admin_create(body: ManualInvoice, admin_id: int = Depends(store_admin), tb=Depends(get_fresh_bot_module)):
    if not user_limiter.allow(f'web-store:manual:{admin_id}', 8):
        raise HTTPException(429, 'Слишком много запросов. Попробуй через минуту.')
    service = runtime(tb)
    if not service:
        raise HTTPException(503, 'СБП временно недоступна')
    try:
        row = await service.checkout_manual(admin_id, body.amount, body.reference or None, body.request_key)
    except (ProviderNotReady, PaymentMismatch) as exc:
        raise HTTPException(503, 'Счёт пока недоступен. Проверь историю перед повтором.') from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return manual_summary(service, row)
