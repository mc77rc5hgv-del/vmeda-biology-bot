"""Stars invoices and additive receipts, handled by the existing bot owner only."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import secrets
import time
from datetime import datetime, timezone

PREFIX = 'vmeda-miniapp:'
BOT_PREFIX = 'vmeda-bot-sub:'
LEGACY_PREFIX = 'sub_stars_'
SUBJECTS = {'biology': 'Биология', 'physics': 'Физика', 'chemistry': 'Химия'}
SUPPORT_URL = 'https://t.me/vmeda_helper'
LEGACY_PAYMENT_NOTICE = (
    'Открой раздел подписок, чтобы оформить новый счёт доступным способом. '
    'Если ты уже оплатил прежний счёт или сделал перевод, проверь историю или напиши /paysupport.'
)
_pending_checkouts: dict[int, tuple[str, float]] = {}


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value is not None else None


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
    credit_line = ' Включает подготовку к зачёту по биохимии.' if tier_id in tb.access.BIOCHEMISTRY_CREDIT_TIER_IDS else ''
    return payment_id, {
        'title': name[:32],
        'description': (f'VMEDA: {cfg["title"]}{subject_line}.{credit_line} '
                        'Доступ откроется после подтверждения оплаты Telegram.')[:255],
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
    valid = {price}
    if tb.access.subscription_sale_active():
        valid.add(tb.access.sale_price(price))
        valid.add(tb.access.discount_price(price))
    if price <= 0 or amount not in valid:
        raise ValueError('Сумма платежа не совпадает с ценой тарифа')
    return {'user_id': user_id, 'tier_id': tier_id, 'subject': None if raw_subject == '-' else raw_subject,
            'amount': amount, 'issued': issued, 'payment_id': None, 'source': 'bot', 'legacy': True}


def validate_tier(tb, tier_id: int, subject: str | None, *, require_subject=True, settling=False) -> dict:
    cfg = tb.ACTIVE_SUBSCRIPTION_TIERS.get(tier_id)
    if settling and not cfg:
        retired = tb.SUBSCRIPTION_TIERS.get(tier_id, {})
        if retired.get('retired'):
            cfg = retired
    if not cfg or cfg.get('price_stars', 0) <= 0:
        raise ValueError('Тариф больше не продаётся')
    if cfg.get('expires_at') is not None and cfg['expires_at'] <= time.time():
        raise ValueError('Срок этого тарифа уже закончился')
    if cfg.get('subject_choice_required'):
        if require_subject and subject not in SUBJECTS:
            raise ValueError('Выбери биологию, физику или химию')
    elif subject is not None:
        raise ValueError('Этот тариф не требует выбора предмета')
    return cfg


def purchase_reason(tb, user_id: int, tier_id: int, subject: str | None, *, settling=False) -> str | None:
    cfg = validate_tier(tb, tier_id, subject, require_subject=subject is not None, settling=settling)
    current = tb.get_subscription(user_id)
    if not current or not tb.has_active_subscription(user_id):
        return None
    requested_subject = cfg.get('fixed_subject') or subject
    same = current.get('tier') == tier_id and current.get('restricted_subject') == requested_subject
    renewal = bool(same and cfg.get('duration_days'))
    if renewal and current.get('expires') is None:
        return 'Текущая подписка уже бессрочная'
    if same and not renewal:
        return 'Этот тариф уже активен'
    old_end = current.get('expires')
    new_end = cfg.get('expires_at')
    if new_end is None and cfg.get('duration_days'):
        new_end = max(current.get('expires') or 0, time.time()) + cfg['duration_days'] * 86400 if renewal else time.time() + cfg['duration_days'] * 86400
    if old_end is None and new_end is not None or old_end is not None and new_end is not None and new_end < old_end:
        return 'Этот тариф сократит уже оплаченный срок'
    old_subjects = {current['restricted_subject']} if current.get('restricted_subject') else {
        name for name in SUBJECTS if tb.access.subscription_grants_first_year_subject(current, name)
    }
    new_subjects = {requested_subject} if requested_subject else set(SUBJECTS) if cfg.get('first_year_access', True) else set()
    if cfg.get('anatomy') or cfg.get('scope') == 'all':
        new_subjects.add(tb.access.ANATOMY_TEST_SUBJECT)
    if not old_subjects <= new_subjects:
        return 'Этот тариф уменьшит доступ к предметам'
    old_cfg = tb.SUBSCRIPTION_TIERS.get(current.get('tier'), {})
    for name in ('anatomy', 'biology_download', 'cheat_sheets', 'future_second_year_sections'):
        old = current.get(name, current.get('scope') == 'all' or old_cfg.get(name, False))
        if old and not cfg.get(name):
            return 'Этот тариф уменьшит возможности текущей подписки'
    if tb.has_subscription_histology_access(user_id):
        rule = cfg.get('histology_until_rule')
        if not rule:
            return 'Этот тариф не включает действующий доступ к гистологии'
        old_until = min((value for value in (old_end, current.get('histology_until')) if value is not None), default=float('inf'))
        new_until = min((value for value in (new_end, rule if rule != 'expiry' else None) if value is not None), default=float('inf'))
        if new_until < old_until:
            return 'Этот тариф сократит уже оплаченный доступ к гистологии'
    old_type, old_limit = tb._sub_ai_plan(user_id)
    new_type, new_limit = cfg.get('ai_limit_type'), cfg.get('ai_limit', 0)
    if old_type == 'monthly' and (new_type != 'monthly' or new_limit < old_limit):
        return 'Этот тариф уменьшит ежемесячный лимит AI'
    new_remaining = new_limit
    if renewal and new_type == 'period':
        new_remaining += tb.sub_ai_requests_left(user_id) or 0
    if new_type == 'monthly':
        new_remaining -= tb._get_sub_ai_used(current, 'monthly')
    if old_type == 'period' and new_remaining < (tb.sub_ai_requests_left(user_id) or 0):
        return 'Этот тариф уменьшит оставшийся оплаченный лимит AI'
    return None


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
        valid_prices = {quote}
        if not tb.access.subscription_sale_active():
            valid_prices.add(cfg['price_stars'])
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



async def _persist(tb):
    # A transient volume-write failure must not drop a confirmed paid update.
    for attempt in range(3):
        try:
            await asyncio.wrap_future(tb.save_stats())
            return
        except OSError:
            if attempt == 2:
                raise
            tb.logger.exception('Retrying miniapp payment snapshot')
            await asyncio.sleep(0.2 * (attempt + 1))


async def successful_payment(tb, message):
    payment = message.successful_payment
    charge_id = payment.telegram_payment_charge_id
    if not charge_id:
        raise ValueError('Telegram payment has no charge id')
    if charge_id in tb.stats['processed_payment_charge_ids']:
        await _persist(tb)  # Retry a failed disk write without granting twice.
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
    await _persist(tb)  # Single atomic snapshot: entitlement, receipt and purchase history.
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


def grant_preserving_history(tb, user_id, tier_id, subject, method, price, old):
    cfg = tb.SUBSCRIPTION_TIERS[tier_id]
    active = bool(old and tb.has_active_subscription(user_id))
    tb.grant_subscription(user_id, tier_id, method, price,
                          subject, persist=False)
    granted = tb.get_subscription(user_id)
    merged = {**(old or {}), **granted}
    same = active and old.get('tier') == tier_id and old.get('restricted_subject') == granted.get('restricted_subject')
    if same and cfg.get('duration_days'):
        merged['expires'] = max(old['expires'] or time.time(), time.time()) + cfg['duration_days'] * 86400
        if cfg.get('ai_limit_type') == 'period':
            merged['miniapp_ai_bonus'] = old.get('miniapp_ai_bonus', 0) + cfg['ai_limit']
    else:
        merged['miniapp_ai_period_start'] = (old or {}).get('ai_used_period', 0)
        merged['miniapp_ai_bonus'] = 0
    tb.stats['subscriptions'][str(user_id)] = merged
