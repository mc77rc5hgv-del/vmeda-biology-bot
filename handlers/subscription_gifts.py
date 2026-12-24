"""Private Telegram conversation for purchasing a subscription for a friend."""

import re
import secrets
import time
from dataclasses import dataclass, field
from html import escape

from aiogram.exceptions import TelegramAPIError
from aiogram.types import ForceReply
from aiogram.utils.keyboard import InlineKeyboardBuilder

from services.payments import gifts
from services.payments.contracts import PaymentMismatch, ProviderNotReady
from services.payments.runtime import available, runtime
from web_api.subscriptions import SUBJECTS

UPDATED_FOR = 20 * 60
MAX_NOTE = 240
USERNAME = re.compile(r"@?([A-Za-z0-9_]{5,32})")
START = "gift:start"


@dataclass
class Draft:
    token: str = field(default_factory=lambda: secrets.token_hex(12))
    deadline: float = field(default_factory=lambda: time.monotonic() + UPDATED_FOR)
    stage: str = "username"
    prompt_id: int | None = None
    recipient_id: int | None = None
    username: str = ""
    tier: int | None = None
    subject: str | None = None
    note: str = ""
    prices: dict[str, int] = field(default_factory=dict)
    busy: bool = False


drafts: dict[int, Draft] = {}


def _private(message, user_id):
    chat = getattr(message, "chat", None)
    return chat is not None and chat.type == "private" and chat.id == user_id


def is_gift_reply(message):
    sender = getattr(message, "from_user", None)
    reply = getattr(message, "reply_to_message", None)
    if not sender or not reply or not message.text or message.text.startswith("/") or not _private(message, sender.id):
        return False
    draft = drafts.get(sender.id)
    return bool(draft and draft.stage in ("username", "note") and draft.deadline > time.monotonic()
                and draft.prompt_id == reply.message_id)


def _key(action, draft, value=None):
    return f"gift:{action}:{draft.token}" + (f":{value}" if value is not None else "")


def _cancel(builder, draft):
    builder.button(text="🔙 В подписки", callback_data=_key("cancel", draft))
    return builder.adjust(1).as_markup()


async def _prompt(message, draft, text, placeholder):
    stage = draft.stage
    prompt = await message.answer(text, reply_markup=ForceReply(force_reply=True, input_field_placeholder=placeholder))
    if draft.stage == stage:
        draft.prompt_id = prompt.message_id


async def _find_recipient(tb, raw, buyer_id):
    match = USERNAME.fullmatch(raw.strip())
    if not match:
        raise ValueError("Введи Telegram-юзернейм друга, например @username.")
    username = match[1].lower()
    target = tb.stats.get("usernames", {}).get(username)
    if (type(target) is not int or tb.stats.get("user_username", {}).get(str(target)) != username):
        raise ValueError("Не нашёл этот юзернейм в VMEDA. Попроси друга открыть бота и нажать /start.")
    gifts.check_recipient(tb, buyer_id, target)
    try:
        # Cached handles can be renamed or reassigned. Verify the known account by ID.
        chat = await tb.bot.get_chat(target)
    except TelegramAPIError as error:
        raise ValueError("Не удалось подтвердить профиль друга. Попроси его отправить /start в VMEDA.") from error
    if chat.id != target or (chat.username or "").lower() != username:
        raise ValueError("Юзернейм изменился. Уточни его у друга и попроси друга отправить /start в VMEDA.")
    return target, username


def _choices(tb, buyer_id, draft, tier, cfg):
    subjects = tuple(SUBJECTS) if cfg.get("subject_choice_required") else (None,)
    result = []
    for subject in subjects:
        try:
            gifts.check_offer(tb, buyer_id, draft.recipient_id, tier, subject)
        except ValueError:
            continue
        result.append(subject)
    return result


async def text_reply(tb, message):
    user_id = message.from_user.id
    draft = drafts.get(user_id)
    if not draft or draft.busy:
        return
    if draft.stage == "username":
        draft.busy = True
        try:
            draft.recipient_id, draft.username = await _find_recipient(tb, message.text, user_id)
        except ValueError as error:
            await _prompt(message, draft, str(error), "@username")
            return
        finally:
            draft.busy = False
        if drafts.get(user_id) is not draft:
            return
        draft.prompt_id = None
        draft.stage = "tier"
        builder = InlineKeyboardBuilder()
        for tier, cfg in tb.access.sorted_active_tiers():
            if _choices(tb, user_id, draft, tier, cfg):
                stars = gifts.price(tb, tier, "stars")
                builder.button(text=f"{cfg['short']} · {stars} ⭐", callback_data=_key("tier", draft, tier))
        if not builder.export():
            await message.answer(
                "У друга сейчас нет тарифа, который можно подарить без изменения действующего доступа.",
                reply_markup=_cancel(builder, draft),
            )
            return
        await message.answer(f"🎁 Получатель — <b>@{escape(draft.username)}</b>\n\nВыбери подписку для него.",
                             parse_mode="HTML", reply_markup=_cancel(builder, draft))
    elif draft.stage == "note":
        note = message.text.strip()
        if len(note) > MAX_NOTE:
            await _prompt(message, draft, f"Послание должно быть не длиннее {MAX_NOTE} символов.", "Напиши послание")
            return
        draft.note = note
        await _payment_screen(tb, message, user_id, draft)


async def _note_screen(tb, callback, draft):
    draft.stage = "note"
    builder = InlineKeyboardBuilder()
    builder.button(text="Без послания", callback_data=_key("skip", draft))
    await tb.safe_edit_text(callback.message, "Добавь послание для друга или пропусти этот шаг.",
                            reply_markup=_cancel(builder, draft))
    await _prompt(callback.message, draft, f"Напиши послание до {MAX_NOTE} символов ответом на это сообщение.",
                  "Напиши послание")


async def _payment_screen(tb, message, user_id, draft):
    draft.prompt_id = None
    builder = InlineKeyboardBuilder()
    try:
        cfg = gifts.check_offer(tb, user_id, draft.recipient_id, draft.tier, draft.subject)
    except ValueError as error:
        await message.answer(str(error), reply_markup=_cancel(builder, draft))
        return
    draft.stage = "pay"
    draft.prices = {method: gifts.price(tb, draft.tier, method) for method in ("stars", "codeepay")}
    builder.button(text=f"⭐ Оплатить {draft.prices['stars']} Stars", callback_data=_key("pay", draft, "stars"))
    if available(tb):
        builder.button(text=f"🏦 СБП · {draft.prices['codeepay']} ₽", callback_data=_key("pay", draft, "codeepay"))
    title = escape(cfg["title"])
    subject = f" · {SUBJECTS[draft.subject]}" if draft.subject else ""
    text = f"🎁 <b>Подарок для @{escape(draft.username)}</b>\n\n{title}{subject}"
    if draft.note:
        text += f"\n\n<b>Послание</b>\n{escape(draft.note)}"
    await message.answer(text, parse_mode="HTML", reply_markup=_cancel(builder, draft))


async def callback(tb, query):
    user_id = query.from_user.id
    if not _private(query.message, user_id):
        await query.answer("Открой подписки в личном чате с ботом.", show_alert=True)
        return
    if query.data == START:
        existing = drafts.get(user_id)
        if existing and existing.busy:
            await query.answer("Подарок уже обрабатывается.", show_alert=True)
            return
        await query.answer()
        now = time.monotonic()
        for uid, draft in list(drafts.items()):
            if draft.deadline <= now and not draft.busy:
                drafts.pop(uid, None)
        draft = drafts[user_id] = Draft()
        builder = InlineKeyboardBuilder()
        await tb.safe_edit_text(query.message, "🎁 <b>Подарить подписку</b>\n\nПонадобится юзернейм друга, который уже запускал VMEDA.",
                                parse_mode="HTML", reply_markup=_cancel(builder, draft))
        await _prompt(query.message, draft, "Введи юзернейм друга ответом на это сообщение.", "@username")
        return
    fields = query.data.split(":")
    if len(fields) < 3:
        await query.answer("Некорректная кнопка подарка.", show_alert=True)
        return
    _, action, token, *parts = fields
    draft = drafts.get(user_id)
    if not draft or token != draft.token or draft.deadline <= time.monotonic():
        await query.answer("Этот экран устарел. Открой «Купить другу» заново.", show_alert=True)
        return
    if draft.busy:
        await query.answer("Подарок уже обрабатывается.", show_alert=True)
        return
    if action == "cancel":
        drafts.pop(user_id, None)
        await tb.cb_subscription_menu(query)
        return

    value = parts[0] if len(parts) == 1 else ""
    if action == "tier" and draft.stage == "tier" and value.isascii() and value.isdigit():
        tier = int(value)
        cfg = tb.ACTIVE_SUBSCRIPTION_TIERS.get(tier)
        choices = _choices(tb, user_id, draft, tier, cfg) if cfg else []
        if not choices:
            await query.answer("Этот тариф сейчас недоступен для подарка другу.", show_alert=True)
            return
        await query.answer()
        draft.tier = tier
        if cfg.get("subject_choice_required"):
            draft.stage = "subject"
            builder = InlineKeyboardBuilder()
            for subject in choices:
                builder.button(text=SUBJECTS[subject], callback_data=_key("subject", draft, subject))
            await tb.safe_edit_text(query.message, "Выбери предмет для друга.", reply_markup=_cancel(builder, draft))
        else:
            await _note_screen(tb, query, draft)
    elif action == "subject" and draft.stage == "subject" and value in SUBJECTS:
        try:
            gifts.check_offer(tb, user_id, draft.recipient_id, draft.tier, value)
        except ValueError as error:
            await query.answer(str(error), show_alert=True)
            return
        await query.answer()
        draft.subject = value
        await _note_screen(tb, query, draft)
    elif action == "skip" and draft.stage == "note":
        await query.answer()
        await _payment_screen(tb, query.message, user_id, draft)
    elif action == "pay" and draft.stage == "pay" and value in draft.prices:
        draft.busy = True
        try:
            await query.answer()
            await _pay(tb, query.message, user_id, draft, value)
        finally:
            draft.busy = False
    else:
        await query.answer("Этот шаг уже пройден.", show_alert=True)


async def _pay(tb, message, user_id, draft, method):
    service = runtime(tb) if method == "codeepay" else None
    if method == "codeepay" and not available(tb):
        await message.answer("СБП через CodeePay сейчас недоступна.")
        return
    try:
        order = await gifts.reserve(
            tb, draft.token, buyer_id=user_id, recipient_id=draft.recipient_id, tier_id=draft.tier,
            subject=draft.subject, note=draft.note, method=method, amount=draft.prices[method],
        )
        if method == "stars":
            await message.answer_invoice(**gifts.invoice_fields(tb, draft.token, order),
                                         start_parameter=f"gift_{draft.token}", protect_content=True)
            return
        row = await service.checkout(user_id, draft.tier, draft.subject, draft.token, gifts.SOURCE,
                                     expected_price=order["amount"])
    except PaymentMismatch:
        await message.answer("Счёт требует проверки. Проверь историю СБП или напиши /paysupport.")
        return
    except (ValueError, ProviderNotReady) as error:
        await message.answer(str(error))
        return
    except (TelegramAPIError, TimeoutError, OSError):
        tb.logger.warning("Gift checkout could not be completed for method %s", method)
        await message.answer("Не удалось открыть счёт. Проверь историю перед повторной оплатой.")
        return
    builder = InlineKeyboardBuilder()
    url = service.checkout_url(row)
    if url and row["state"] == "pending":
        builder.button(text="Оплатить подарок по СБП", url=url)
    builder.button(text="Проверить оплату", callback_data=f"check_sbp:{row['id']}")
    await message.answer(f"Счёт CodeePay для @{draft.username} на {order['amount']} ₽. "
                         "Друг получит подписку после подтверждения оплаты.",
                         reply_markup=builder.adjust(1).as_markup())
