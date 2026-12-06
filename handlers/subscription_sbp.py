"""Telegram checkout screens for subscription payments over SBP."""

from aiogram.types import CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from services.payments import runtime as billing
from services.payments.contracts import PaymentMismatch, ProviderNotReady


def _billing_runtime():
    # The dispatcher imports these handlers during startup.
    import telegram_bot as tb

    return billing.runtime(tb)


async def cb_buy_sub_sbp(callback: CallbackQuery):
    if getattr(getattr(callback.message, "chat", None), "type", None) != "private":
        await callback.answer("Открой оплату в личном чате с ботом.", show_alert=True)
        return
    parts = callback.data.split(":")
    if len(parts) not in (2, 3) or not parts[1].isdigit():
        await callback.answer("Тариф не найден", show_alert=True)
        return
    tier_id = int(parts[1])
    subject = parts[2] if len(parts) == 3 else None
    service = _billing_runtime()
    if not service:
        await callback.answer("СБП временно недоступна", show_alert=True)
        return
    await callback.answer()
    try:
        row = await service.checkout(callback.from_user.id, tier_id, subject, f"bot_{callback.id}", "bot")
    except PaymentMismatch:
        await callback.message.answer("Счёт требует проверки. Проверь историю СБП перед повтором.")
        return
    except (ProviderNotReady, ValueError) as exc:
        await callback.message.answer(str(exc))
        return
    url = service.checkout_url(row)
    builder = InlineKeyboardBuilder()
    if url and row["state"] == "pending":
        builder.button(text="Перейти к оплате СБП", url=url)
    builder.button(text="Проверить оплату", callback_data=f"check_sbp:{row['id']}")
    builder.adjust(1)
    await callback.message.answer(f"Счёт СБП на {row['amount_minor'] / 100:g} ₽. Подписка активируется после подтверждения.",
                                  reply_markup=builder.as_markup())


async def cb_sbp_history(callback: CallbackQuery):
    if getattr(getattr(callback.message, "chat", None), "type", None) != "private":
        await callback.answer("История платежей доступна в личном чате с ботом.", show_alert=True)
        return
    service = _billing_runtime()
    await callback.answer()
    rows = [row for row in service.ledger.history(callback.from_user.id) if row.get('kind') != 'manual'][:8] if service else []
    if not rows:
        await callback.message.answer("Платежей СБП пока нет.")
        return
    lines = ["🏦 Мои платежи СБП"]
    builder = InlineKeyboardBuilder()
    for row in rows:
        label = 'оплачено, подписка активирована' if row['state'] == 'applied' else 'оплачено, проверка поддержки' if row['state'] == 'review' else 'оплачено, решение согласовано' if row['state'] == 'resolved_keep' else 'счёт не создан, можно повторить' if row['state'] == 'creation_rejected' else 'создание сверено поддержкой' if row['state'] == 'creation_closed' else 'не оплачен или отменён' if row['state'] in ('failed', 'cancelled') else 'счёт требует проверки' if row['state'] == 'creation_unknown' else 'ожидает оплаты'
        product = 'бейджики' if row.get('kind') == 'badge' else f"тариф {row['tier_id']}"
        if row.get('kind') == 'badge' and row['state'] == 'applied':
            label = 'оплачено, заказ подтверждён'
        lines.append(f"\n{row['amount_minor']/100:g}₽ · {product} · {label}\n{row['id']}")
        checkout_url = service.checkout_url(row)
        if row['state'] == 'pending':
            if checkout_url:
                builder.button(text=f"СБП {row['amount_minor']/100:g}₽ · продолжить", url=checkout_url)
            builder.button(text="Проверить " + row['id'][-6:], callback_data='check_sbp:' + row['id'])
    builder.button(text="🔙 Подписки", callback_data="subscription_menu")
    builder.adjust(1)
    await callback.message.answer('\n'.join(lines), reply_markup=builder.as_markup())


async def cb_check_sbp(callback: CallbackQuery):
    if getattr(getattr(callback.message, "chat", None), "type", None) != "private":
        await callback.answer("Проверь платёж в личном чате с ботом.", show_alert=True)
        return
    service = _billing_runtime()
    row = service.ledger.get(callback.data.split(":", 1)[1]) if service else None
    if not row or row['user_id'] != callback.from_user.id or row.get('kind') == 'manual':
        await callback.answer("Платёж не найден", show_alert=True)
        return
    await callback.answer()
    try:
        row = await service.check(row)
        success = "✅ Оплата бейджиков подтверждена." if row.get('kind') == 'badge' else "✅ Подписка активирована в боте и miniapp."
        text = success if row['state'] == 'applied' else "Оплата получена; решение по доступу через @vmeda_helper." if row['state'] in ('review', 'resolved_keep') else "Оплата ещё не подтверждена. Продолжаем проверять автоматически."
    except Exception:
        text = "Провайдер пока недоступен. Проверка продолжится автоматически; повторно оплачивать этот счёт не нужно."
    await callback.message.answer(text)
