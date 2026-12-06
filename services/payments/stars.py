"""Telegram Stars invoices, payment verification and receipts."""
from __future__ import annotations

import copy
import hashlib
import hmac
import secrets
import time

from .persistence import persist_payment_state
from .subscriptions import SUBJECTS, grant_preserving_history, purchase_reason, validate_tier

PREFIX = 'vmeda-miniapp:'
BOT_PREFIX = 'vmeda-bot-sub:'
LEGACY_PREFIX = 'sub_stars_'
SUPPORT_URL = 'https://t.me/vmeda_helper'
LEGACY_PAYMENT_NOTICE = (
    'Открой раздел подписок, чтобы оформить новый счёт доступным способом. '
    'Если ты уже оплатил прежний счёт или сделал перевод, проверь историю или напиши /paysupport.'
)
_pending_checkouts: dict[int, tuple[str, float]] = {}


def _signature(tb, body: str) -> str:
    return hmac.new(tb.BOT_TOKEN.encode(), body.encode(), hashlib.sha256).hexdigest()[:24]


def make_payload(tb, user_id: int, tier_id: int, subject: str | None, *, prefix=PREFIX, amount=None) -> tuple[str, str]:
    payment_id = secrets.token_hex(6)
    price = tb.access.subscription_price(user_id, tier_id, 'stars') if amount is None else amount
    body = f'{user_id}:{tier_id}:{subject or "-"}:{price}:{int(time.time())}:{payment_id}'
    return prefix + body + ':' + _signature(tb, prefix + body if prefix == BOT_PREFIX else body), payment_id


def parse_payload(tb, payload: str) -> dict:
    prefix = payload.partition(':')[0] + ':'
    if prefix not in (PREFIX, BOT_PREFIX):
        raise ValueError('Некорректный счёт')
    fields = payload[len(prefix):].split(':')
    if len(fields) != 7:
        raise ValueError('Некорректный счёт')
    uid, tier, subject, amount, issued, payment_id, signature = fields
    body = ':'.join(fields[:-1])
    if not hmac.compare_digest(signature, _signature(tb, prefix + body if prefix == BOT_PREFIX else body)):
        raise ValueError('Некорректная подпись счёта')
    if len(payment_id) != 12 or any(c not in '0123456789abcdef' for c in payment_id):
        raise ValueError('Некорректный счёт')
    result = {'user_id': int(uid), 'tier_id': int(tier), 'subject': None if subject == '-' else subject,
              'amount': int(amount), 'issued': int(issued), 'payment_id': payment_id,
              'source': 'bot' if prefix == BOT_PREFIX else 'miniapp'}
    if result['user_id'] <= 0 or result['amount'] <= 0:
        raise ValueError('Некорректный счёт')
    return result


def invoice_fields(tb, user_id, tier_id, subject, *, prefix=PREFIX, amount=None):
    cfg = validate_tier(tb, tier_id, subject)
    price = tb.access.subscription_price(user_id, tier_id, 'stars') if amount is None else amount
    payload, payment_id = make_payload(tb, user_id, tier_id, subject, prefix=prefix, amount=price)
    if not 1 <= len(payload.encode()) <= 128:
        raise ValueError('Не удалось подготовить счёт')
    name = cfg['short']
    subject_line = f' — {SUBJECTS[subject]}' if subject else ''
    return payment_id, {
        'title': name[:32],
        'description': (f'VMEDA: {cfg["title"]}{subject_line}. Доступ откроется после подтверждения оплаты Telegram.')[:255],
        'payload': payload, 'provider_token': '', 'currency': 'XTR',
        'prices': [{'label': name[:32], 'amount': price}],
    }


def read_stars_payment(tb, payload, user_id, amount, currency):
    if currency != 'XTR':
        raise ValueError('Некорректная валюта счёта')
    if not payload.startswith(LEGACY_PREFIX):
        data = parse_payload(tb, payload)
        if data['user_id'] != user_id or data['amount'] != amount:
            raise ValueError('Счёт не соответствует пользователю или сумме')
        return data
    raw_tier, raw_subject, raw_user, raw_date = payload.removeprefix(LEGACY_PREFIX).split('_')
    tier_id, issued = int(raw_tier), int(raw_date)
    if int(raw_user) != user_id:
        raise ValueError('Счёт предназначен другому пользователю')
    cfg = tb.SUBSCRIPTION_TIERS.get(tier_id, {})
    price = cfg.get('price_stars', 0)
    if price <= 0 or amount not in (price, tb.access.discount_price(price)):
        raise ValueError('Сумма платежа не совпадает с ценой тарифа')
    return {'user_id': user_id, 'tier_id': tier_id, 'subject': None if raw_subject == '-' else raw_subject,
            'amount': amount, 'issued': issued, 'payment_id': None, 'source': 'bot', 'legacy': True}


def payment_receipt(tb, user_id: int, payment_id: str):
    return next((r for r in tb.stats.get('processed_payment_charge_ids', {}).values()
                 if r.get('user_id') == user_id and r.get('payment_id') == payment_id), None)


async def pre_checkout(tb, query):
    try:
        data = read_stars_payment(tb, query.invoice_payload, query.from_user.id, query.total_amount, query.currency)
        age = time.time() - data['issued']
        if not data.get('legacy') and (age < -30 or age > 15 * 60):
            raise ValueError('Счёт устарел — открой подписки и создай новый')
        cfg = validate_tier(tb, data['tier_id'], data['subject'])
        quote = tb.access.subscription_price(query.from_user.id, data['tier_id'], 'stars')
        valid_prices = {quote, cfg['price_stars']}
        if data['source'] == 'bot':
            valid_prices.add(tb.access.discount_price(cfg['price_stars']))
        if data['amount'] not in valid_prices:
            raise ValueError('Цена изменилась — создай новый счёт')
        if data['payment_id'] and payment_receipt(tb, query.from_user.id, data['payment_id']):
            raise ValueError('Этот счёт уже оплачен')
        reason = purchase_reason(tb, query.from_user.id, data['tier_id'], data['subject'])
        if reason:
            raise ValueError(reason)
        pending = _pending_checkouts.get(query.from_user.id)
        if pending and pending[1] > time.time() and pending[0] != query.id:
            raise ValueError('Другой платёж ещё обрабатывается. Повтори через минуту')
        _pending_checkouts[query.from_user.id] = (query.id, time.time() + 90)
    except (ValueError, TypeError, KeyError) as exc:
        await query.answer(ok=False, error_message=str(exc))
        return
    await query.answer(ok=True)


async def successful_payment(tb, message):
    payment = message.successful_payment
    charge_id = payment.telegram_payment_charge_id
    if not charge_id:
        raise ValueError('Telegram payment has no charge id')
    if charge_id in tb.stats['processed_payment_charge_ids']:
        await persist_payment_state(tb)  # Retry a failed disk write without granting twice.
        return
    data = read_stars_payment(tb, payment.invoice_payload, message.from_user.id, payment.total_amount, payment.currency)
    old = copy.deepcopy(tb.get_subscription(message.from_user.id))
    receipt = {'user_id': message.from_user.id, 'stars': payment.total_amount, 'payload': payment.invoice_payload,
               'at': time.time(), 'payment_id': data['payment_id'], 'tier': data['tier_id'],
               'source': data['source'], 'previous_subscription': old}
    try:
        validate_tier(tb, data['tier_id'], data['subject'], settling=True)
        reason = purchase_reason(tb, message.from_user.id, data['tier_id'], data['subject'], settling=True)
    except ValueError as exc:
        reason = str(exc)
    if data['payment_id'] and payment_receipt(tb, message.from_user.id, data['payment_id']):
        reason = 'Повторная оплата одного счёта'
    receipt['status'] = 'review' if reason else 'applied'
    if reason:
        receipt['reason'] = reason
        tb.stats['subscription_purchase_log'].append({'user_id': message.from_user.id, 'tier': data['tier_id'],
                'method': 'stars', 'price': payment.total_amount, 'ts': time.time(), 'status': 'review'})
    else:
        grant_preserving_history(tb, message.from_user.id, data['tier_id'], data['subject'], 'stars', payment.total_amount, old)
    tb.stats['processed_payment_charge_ids'][charge_id] = receipt
    await persist_payment_state(tb)  # Single atomic snapshot: entitlement, receipt and purchase history.
    _pending_checkouts.pop(message.from_user.id, None)
    text = 'Оплата получена. Текущая подписка сохранена; напиши @vmeda_helper для проверки платежа.' if reason else (
        f'Подписка «{tb.SUBSCRIPTION_TIERS[data["tier_id"]]["title"]}» активирована. Доступ обновлён в боте и miniapp.'
    )
    from html import escape

    for target in {message.from_user.id, *tb.ADMIN_IDS}:
        try:
            if target == message.from_user.id:
                buyer_text = escape(text)
                keyboard = None
                if not reason and data['source'] == 'bot':
                    buyer_text += tb.get_tier_upsell_text(data['tier_id'])
                    keyboard = tb.get_tier_upsell_keyboard(data['tier_id'])
                await tb.bot.send_message(target, buyer_text, parse_mode='HTML', reply_markup=keyboard)
            else:
                from services.payment_notifications import buyer_label
                await tb.bot.send_message(target, f'{escape(text)}\nПользователь: {buyer_label(tb, message.from_user.id)}\nПлатёж: <code>{escape(data["payment_id"] or charge_id)}</code>\nСумма: {payment.total_amount} Stars', parse_mode='HTML')
        except Exception:
            tb.logger.exception('Could not deliver miniapp payment notification')
