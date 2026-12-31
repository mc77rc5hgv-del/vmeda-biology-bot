"""Gift orders owned by the bot. Persist the recipient before accepting payment."""

import copy
import hmac
import time
from html import escape, unescape

from services.account_blocks import is_blocked
from web_api.subscriptions import (
    SUBJECTS,
    _pending_checkouts,
    _persist,
    _signature,
    grant_preserving_history,
    purchase_reason,
    validate_tier,
)

from .contracts import PaymentMismatch, validate_confirmation

STARS_PREFIX = "vmeda-gift:"
SOURCE = "bot_gift"
QUOTE_LIFETIME = 15 * 60


def check_recipient(tb, buyer_id, recipient_id):
    if (recipient_id == buyer_id or recipient_id not in tb.stats.get("total_users", ())
            or is_blocked(tb.stats, recipient_id)):
        raise ValueError("Этот пользователь не может получить подарок.")


def check_offer(tb, buyer_id, recipient_id, tier_id, subject, *, settling=False):
    check_recipient(tb, buyer_id, recipient_id)
    cfg = validate_tier(tb, tier_id, subject, settling=settling)
    old = tb.get_subscription(recipient_id)
    if old and tb.has_active_subscription(recipient_id):
        # The access model stores one plan. A gift must not replace a different
        # active plan or wipe any remaining allowance.
        if (old.get("tier") != tier_id or old.get("restricted_subject") != (cfg.get("fixed_subject") or subject)
                or not cfg.get("duration_days")):
            raise ValueError("У друга активная подписка. Подарком можно продлить только тот же тариф, если он продлевается.")
        if old.get("expires") is None:
            raise ValueError("Текущая подписка друга уже бессрочная.")
    reason = purchase_reason(tb, recipient_id, tier_id, subject, settling=settling)
    if reason:
        raise ValueError(reason)
    return cfg


def price(tb, tier_id, method):
    # Personal upgrade credit from a self-purchase doesn't apply to gifts.
    return tb.access.subscription_price(None, tier_id, "stars" if method == "stars" else "rubles")


def get_order(tb, token):
    return tb.stats.get("subscription_gifts", {}).get(token)


async def reserve(tb, token, *, buyer_id, recipient_id, tier_id, subject, note, method, amount):
    if method not in ("stars", "codeepay"):
        raise ValueError("Неизвестный способ оплаты.")
    check_offer(tb, buyer_id, recipient_id, tier_id, subject)
    if type(amount) is not int or amount <= 0 or price(tb, tier_id, method) != amount:
        raise ValueError("Цена изменилась. Открой оплату подарка заново.")
    orders = tb.stats.setdefault("subscription_gifts", {})
    data = {"buyer_id": buyer_id, "recipient_id": recipient_id, "tier_id": tier_id, "subject": subject,
            "note": note, "method": method, "amount": amount}
    order = orders.get(token)
    if order:
        if order.get("status") or any(order[key] != value for key, value in data.items()):
            raise ValueError("По этому подарку уже создан другой счёт. Проверь оплату перед новым заказом.")
        if method == "stars" and time.time() - order["created"] >= QUOTE_LIFETIME:
            raise ValueError("Счёт устарел. Оформи подарок заново.")
    else:
        order = orders[token] = {**data, "created": time.time()}
    await _persist(tb)
    return order


def invoice_fields(tb, token, order):
    cfg = tb.SUBSCRIPTION_TIERS[order["tier_id"]]
    name = f"Подарок: {cfg['short']}"[:32]
    subject = f" — {SUBJECTS[order['subject']]}" if order["subject"] else ""
    payload = STARS_PREFIX + token
    return {"title": name, "description": f"VMEDA: {cfg['title']}{subject} в подарок другу."[:255],
            "payload": f"{payload}:{_signature(tb, payload)}", "provider_token": "",
            "currency": "XTR", "prices": [{"label": name, "amount": order["amount"]}]}


def _read_stars(tb, payload, buyer_id, amount, currency):
    body, separator, signature = payload.rpartition(":")
    if not separator or not body.startswith(STARS_PREFIX) or not hmac.compare_digest(signature.encode(), _signature(tb, body).encode()):
        raise ValueError("Некорректный счёт подарка.")
    token = body.removeprefix(STARS_PREFIX)
    order = get_order(tb, token)
    if (currency != "XTR" or not order or order["method"] != "stars"
            or order["buyer_id"] != buyer_id or order["amount"] != amount):
        raise ValueError("Счёт подарка не соответствует покупателю или сумме.")
    return token, order


async def pre_checkout(tb, query):
    try:
        _, order = _read_stars(tb, query.invoice_payload, query.from_user.id, query.total_amount, query.currency)
        if order.get("status") or time.time() - order["created"] >= QUOTE_LIFETIME:
            raise ValueError("Этот счёт подарка уже закрыт или устарел.")
        if order["amount"] != price(tb, order["tier_id"], "stars"):
            raise ValueError("Цена изменилась. Создай новый счёт.")
        check_offer(tb, order["buyer_id"], order["recipient_id"], order["tier_id"], order["subject"])
        pending = _pending_checkouts.get(order["buyer_id"])
        if pending and pending[1] > time.time() and pending[0] != query.id:
            raise ValueError("Другой платёж ещё обрабатывается. Повтори через минуту.")
        _pending_checkouts[order["buyer_id"]] = (query.id, time.time() + 90)
    except (ValueError, KeyError) as error:
        await query.answer(ok=False, error_message=str(error))
        return
    await query.answer(ok=True)


def apply_payment(tb, token, order, charge_key, payment_id, method):
    """Update entitlement, order and receipt before yielding to the event loop."""
    receipts = tb.stats.setdefault("processed_payment_charge_ids", {})
    if prior := receipts.get(charge_key):
        if prior.get("gift_id") != token or prior.get("payment_id") != payment_id:
            raise ValueError("Платёж уже привязан к другому заказу.")
        return prior, False

    buyer_id, recipient_id = order["buyer_id"], order["recipient_id"]
    tier_id, subject, amount = order["tier_id"], order["subject"], order["amount"]
    old = copy.deepcopy(tb.get_subscription(recipient_id))
    reason = None
    if order.get("status"):
        reason = "Повторная оплата подарочного счёта."
    else:
        try:
            check_offer(tb, buyer_id, recipient_id, tier_id, subject, settling=True)
        except ValueError as error:
            reason = str(error)

    if reason is None:
        grant_preserving_history(tb, recipient_id, tier_id, subject, method, amount, old)
        log_entry = tb.stats["subscription_purchase_log"][-1]
    else:
        log_entry = {"user_id": recipient_id, "tier": tier_id, "method": method, "price": amount,
                     "ts": time.time(), "status": "review"}
        tb.stats.setdefault("subscription_purchase_log", []).append(log_entry)
    status = "review" if reason else "applied"
    if not order.get("status"):
        order.update(status=status, charge_key=charge_key, payment_id=payment_id)
    log_entry.update(buyer_id=buyer_id, source=SOURCE, payment_id=payment_id)
    receipt = {"user_id": buyer_id, "recipient_id": recipient_id, "gift_id": token, "source": SOURCE,
               "payment_id": payment_id, "tier": tier_id, "previous_subscription": old, "at": time.time(),
               "status": status, "reason": reason}
    if method == "stars":
        receipt["stars"] = amount
    else:
        receipt.update(provider="codeepay", currency="RUB", amount_minor=amount * 100)
    receipts[charge_key] = receipt
    return receipt, True


async def notify(tb, order, receipt):
    buyer_id, recipient_id = order["buyer_id"], order["recipient_id"]
    payment_id = receipt["payment_id"]
    plan = escape(tb.SUBSCRIPTION_TIERS[order["tier_id"]]["title"])
    friend = tb.stats.get("user_username", {}).get(str(recipient_id))
    recipient = f"@{escape(friend)}" if friend else "твой друг"

    async def send(target, text):
        try:
            await tb.bot.send_message(target, text, parse_mode="HTML")
        except Exception:
            tb.logger.warning("Could not deliver subscription gift notification for payment %s", payment_id)
            return False
        return True

    if receipt["status"] == "applied":
        sender_username = tb.stats.get("user_username", {}).get(str(buyer_id))
        sender_name = tb.stats.get("user_names", {}).get(str(buyer_id)) or "Пользователь VMEDA"
        sender = f"@{escape(sender_username)}" if sender_username else escape(unescape(sender_name))
        message = f"🎁 <b>Тебе подарили подписку VMEDA</b>\n\nПодписка «{plan}» активирована.\nОт: {sender}"
        if order["note"]:
            message += f"\n\n<b>Послание</b>\n{escape(order['note'])}"
        delivered = await send(recipient_id, message)
        notice = ("Другу отправлено уведомление." if delivered
                  else "Подписка уже активна. Telegram не доставил уведомление, сообщи другу о подарке.")
        await send(buyer_id, f"🎁 Подарок «{plan}» активирован. Получатель — {recipient}. {notice}")
    else:
        await send(buyer_id, "Оплата подарка получена и требует проверки. Текущий доступ друга сохранён. Напиши /paysupport.")
    for admin in set(tb.ADMIN_IDS) - {buyer_id, recipient_id}:
        await send(admin, f"Подарочная подписка «{plan}» · {receipt['status']}\n"
                   f"Покупатель <code>{buyer_id}</code> · получатель <code>{recipient_id}</code>\n"
                   f"Счёт <code>{escape(payment_id)}</code>")


async def successful_payment(tb, message):
    payment = message.successful_payment
    if not payment.telegram_payment_charge_id:
        raise ValueError("Платёж Stars без идентификатора операции.")
    token, order = _read_stars(tb, payment.invoice_payload, message.from_user.id, payment.total_amount, payment.currency)
    receipt, new = apply_payment(tb, token, order, payment.telegram_payment_charge_id, token, "stars")
    await _persist(tb)
    _pending_checkouts.pop(order["buyer_id"], None)
    if new:
        await notify(tb, order, receipt)


def codeepay_order(tb, token, buyer_id, tier_id, subject, amount_minor=None):
    order = get_order(tb, token)
    if (not order or order["method"] != "codeepay" or order["buyer_id"] != buyer_id
            or order["tier_id"] != tier_id or order["subject"] != subject
            or (amount_minor is not None and order["amount"] * 100 != amount_minor)):
        raise PaymentMismatch("Счёт CodeePay не соответствует подарку.")
    return order


async def settle_codeepay(service, row, payment):
    tb = service.tb
    async with service._lock:
        row = service.ledger.get(row["id"])
        validate_confirmation(service.order(row), payment, provider_payment_id=row["provider_id"])
        service.validate_binding(row, payment)
        token = row["request_key"]
        order = codeepay_order(tb, token, row["user_id"], row["tier_id"], row["subject"], row["amount_minor"])
        service.ledger.update(row["id"], "confirmed", net_minor=payment.evidence["net_minor"],
                              fee_minor=payment.evidence["fee_minor"], charge_id=payment.event_id, checked=time.time())
        receipt, new = apply_payment(tb, token, order, "codeepay:" + payment.event_id, row["id"], "rubles")
        await _persist(tb)
        service.ledger.update(row["id"], receipt["status"], reason=receipt.get("reason"),
                              resolve_review=receipt["status"] in ("applied", "resolved_keep"))
    if new:
        await notify(tb, order, receipt)


async def apply_codeepay_review(service, row, actor, note):
    tb = service.tb
    if not row["provider_id"]:
        raise ValueError("Сначала сверь счёт провайдера.")
    async with service._poll_gate:
        payment = await service.fetch_provider(row["provider_id"])
    async with service._lock:
        row = service.ledger.get(row["id"])
        service.validate_binding(row, payment)
        validate_confirmation(service.order(row), payment, provider_payment_id=row["provider_id"])
        token = row["request_key"]
        order = codeepay_order(tb, token, row["user_id"], row["tier_id"], row["subject"], row["amount_minor"])
        key = "codeepay:" + payment.event_id
        receipt = tb.stats["processed_payment_charge_ids"].get(key)
        if not receipt or receipt.get("gift_id") != token or receipt["payment_id"] != row["id"]:
            raise ValueError("Нет подтверждённой квитанции для подарка.")
        if receipt["status"] == "applied":
            await _persist(tb)
            service.ledger.update(row["id"], "applied", resolve_review=True)
            return
        if receipt["status"] != "review" or order.get("charge_key") != key:
            raise ValueError("Счёт уже завершён или подарок оплачен другим платежом.")
        recipient_id, tier_id, subject = order["recipient_id"], order["tier_id"], order["subject"]
        check_offer(tb, order["buyer_id"], recipient_id, tier_id, subject, settling=True)
        old = copy.deepcopy(tb.get_subscription(recipient_id))
        grant_preserving_history(tb, recipient_id, tier_id, subject, "admin_resolution", 0, old)
        tb.stats["subscription_purchase_log"][-1].update(
            provider="codeepay", buyer_id=order["buyer_id"], payment_id=row["id"],
            source=SOURCE, accounting="resolution_not_new_payment",
        )
        resolution = {"actor": actor, "action": "apply_review", "note": note, "at": time.time()}
        receipt.setdefault("resolution_history", []).append(resolution)
        receipt.update(status="applied", reason=None, previous_subscription=old)
        order["status"] = "applied"
        await _persist(tb)
        service.ledger.record_event(row["id"], "admin_resolution", resolution)
        service.ledger.update(row["id"], "applied", resolve_review=True, reason=note)
    await notify(tb, order, receipt)
