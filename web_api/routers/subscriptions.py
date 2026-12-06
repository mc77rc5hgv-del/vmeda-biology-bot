"""Authenticated subscription storefront. Invoices do not grant access."""
import re

from aiogram.exceptions import TelegramAPIError
from aiogram.types import LabeledPrice
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from services.payments.contracts import PaymentMismatch, ProviderNotReady
from services.payments.runtime import runtime
from services.payments.stars import invoice_fields, payment_receipt
from services.payments.subscriptions import purchase_reason

from ..deps import get_current_user_id, get_fresh_bot_module
from ..schemas import InvoiceRequest
from ..subscription_catalog import subscription_catalog

router = APIRouter(prefix='/api/v1/subscriptions', tags=['subscriptions'])


@router.get('/catalog')
async def catalog(user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    return subscription_catalog(tb, user_id)


@router.post('/invoice')
async def invoice(body: InvoiceRequest, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    try:
        payment_id, fields = invoice_fields(tb, user_id, body.tier_id, body.subject)
        reason = purchase_reason(tb, user_id, body.tier_id, body.subject)
        if reason:
            raise ValueError(reason)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    price_stars = fields['prices'][0]['amount']
    price_rub = tb.access.subscription_price(user_id, body.tier_id, 'rubles')
    fields['prices'] = [LabeledPrice(**price) for price in fields['prices']]
    try:
        url = await tb.bot.create_invoice_link(**fields)
    except TelegramAPIError as exc:
        raise HTTPException(status_code=503, detail='Не удалось создать счёт Telegram. Попробуй ещё раз.') from exc
    return {'url': url, 'payment_id': payment_id, 'price_stars': price_stars, 'price_rub': price_rub, 'tier_id': body.tier_id}


@router.get('/payments/{payment_id}')
async def payment(payment_id: str, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    if re.fullmatch(r'sbp_[a-f0-9]{32}', payment_id):
        service = runtime(tb)
        row = service.ledger.get(payment_id) if service else None
        if not row or row['user_id'] != user_id or row.get('kind', 'subscription') != 'subscription':
            raise HTTPException(status_code=404, detail='Платёж не найден')
        return {'status': row['state'] if row['state'] in ('applied', 'review', 'resolved_keep', 'failed', 'cancelled') else 'processing', 'tier_id': row['tier_id']}
    if not re.fullmatch(r'[a-f0-9]{12}', payment_id):
        raise HTTPException(status_code=404, detail='Платёж не найден')
    receipt = payment_receipt(tb, user_id, payment_id)
    return {'status': receipt['status'] if receipt else 'processing',
            'tier_id': receipt.get('tier') if receipt else None}


class SbpRequest(InvoiceRequest):
    request_key: str = Field(pattern=r'^[A-Za-z0-9_-]{8,96}$')
    expected_price: StrictInt | None = Field(default=None, gt=0)


@router.post('/sbp')
async def sbp(body: SbpRequest, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    service = runtime(tb)
    if not service:
        raise HTTPException(503, detail='СБП временно недоступна')
    try:
        row = await service.checkout(user_id, body.tier_id, body.subject, body.request_key, 'miniapp',
                                     expected_price=body.expected_price)
    except PaymentMismatch as exc:
        raise HTTPException(503, detail='Счёт требует проверки. Проверь историю платежей перед повтором.') from exc
    except ProviderNotReady as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    return {'url': service.checkout_url(row) if row['state'] == 'pending' else None,
            'payment_id': row['id'], 'amount_minor': row['amount_minor']}


@router.get('/history')
async def history(user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    service = runtime(tb)
    return {'payments': [{**service.public(row), 'url': service.checkout_url(row) if row['state'] == 'pending' else None}
                         for row in service.ledger.history(user_id) if row.get('kind', 'subscription') == 'subscription'] if service else []}


@router.get('/admin/sbp')
async def sbp_statistics(offset: int = 0, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    if not tb.is_admin(user_id):
        raise HTTPException(403, detail='Нет доступа')
    service = runtime(tb)
    if not service:
        return {'summary': [], 'payments': []}
    return {'summary': service.ledger.summary(), 'payments': [{**service.public(row),
            'user_id': row['user_id'], 'username': row['username'], 'provider_id': row['provider_id'], 'charge_id': row['charge_id']}
            for row in service.ledger.history(limit=50, offset=max(0, offset))]}


class ReconcileRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: str
    provider_id: str | None = None
    note: str


@router.post('/admin/sbp/{order_id}/reconcile')
async def reconcile_payment(order_id: str, body: ReconcileRequest,
                            user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    if not tb.is_admin(user_id):
        raise HTTPException(403, detail='Нет доступа')
    service = runtime(tb)
    if not service:
        raise HTTPException(503, detail='Журнал СБП недоступен')
    try:
        row = await service.reconcile(order_id, user_id, body.action, provider_id=body.provider_id, note=body.note)
    except ProviderNotReady as exc:
        raise HTTPException(503, detail='Провайдер недоступен. Решение не подтверждено.') from exc
    except PaymentMismatch as exc:
        raise HTTPException(409, detail='Платёж не соответствует исходному счёту') from exc
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    return {'payment': service.public(row), 'events': service.ledger.events(order_id)}


@router.post('/codeepay/webhook')
@router.post('/codeepay/webhook/{secret}')
async def codeepay_webhook(request: Request, secret: str | None = None, tb=Depends(get_fresh_bot_module)):
    import hmac
    import json
    service = runtime(tb)
    if not service or secret is not None and not hmac.compare_digest(secret.encode(), service.provider.config.webhook_secret.encode()):
        raise HTTPException(404, detail='Не найдено')
    from ..limits import user_limiter
    if not user_limiter.allow('codeepay-callback-global', 120):
        raise HTTPException(429, detail='Повтори уведомление позже', headers={'Retry-After': '60'})
    if len(service._checking) >= 50:
        raise HTTPException(503, detail='Сверка занята; уведомление можно повторить')
    body = await request.body()
    if len(body) > 16384:
        raise HTTPException(413, detail='Запрос слишком большой')
    try:
        data = json.loads(body)
        provider_id = data['order_id']
        if not isinstance(provider_id, str) or not provider_id or len(provider_id) > 256:
            raise ValueError()
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, detail='Некорректное уведомление') from exc
    try:
        await service.accept_callback(provider_id)
    except ProviderNotReady as exc:
        raise HTTPException(503, detail='Повтори уведомление') from exc
    except PaymentMismatch as exc:
        raise HTTPException(409, detail='Платёж не соответствует счёту') from exc
    # Only existing immutable quotes with matching authenticated metadata recover.
    return {'ok': True}
