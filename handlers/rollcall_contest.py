"""Экраны конкурса в личном чате с ботом."""

import asyncio
import re
import sqlite3
from datetime import timedelta, timezone
from html import escape
from urllib.parse import urlencode

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from services import rollcall_contest as store

START = "rollcall"
PAGE_SIZE = 15
USERNAME = re.compile(r"[A-Za-z0-9_]{1,32}")
PRIZE = (
    "🎁 <b>Подписку «Зимняя сессия» получит каждый участник победившей группы.</b> "
    "Если в группе 40 человек, она получит 40 подписок."
)
RULES = (
    f"{PRIZE}\n\n"
    "Побеждает группа, "
    "набравшая больше всего голосов. У каждого участника один голос за весь конкурс.\n\n"
    "В VMEDA можно готовиться по анатомии и гистологии, разбирать вопросы к зачёту по биохимии "
    "и повторять нормальную физиологию."
)


def is_start_payload(payload: str) -> bool:
    return payload == START or payload.startswith(START + "_")


def _private(message, user_id: int) -> bool:
    chat = getattr(message, "chat", None)
    return chat is not None and chat.type == "private" and chat.id == user_id


def _load_contest(tb, *, preview=False):
    try:
        return store.configured_contest(preview=preview)
    except ValueError as error:
        tb.logger.error("Настройки группового конкурса некорректны: %s", error)
        return None


def _deadline(contest) -> str:
    if not contest.is_open():
        return "Голосование завершено."
    if contest.ends_at:
        cutoff = contest.ends_at.astimezone(timezone(timedelta(hours=3)))
        return f"Голосование до {cutoff:%d.%m.%Y, %H:%M} МСК."
    return "Голосование открыто."


def _start_url(tb, payload=START) -> str:
    return f"https://t.me/{tb.BOT_USERNAME.lstrip('@')}?start={payload}"


async def announcement_preview(tb, callback) -> None:
    uid = callback.from_user.id
    if not tb.is_admin(uid) or not _private(callback.message, uid):
        await callback.answer("Доступно администратору в личном чате.", show_alert=True)
        return
    contest = _load_contest(tb, preview=True)
    if contest is None:
        await callback.answer("Проверь настройки конкурса.", show_alert=True)
        return

    text = (
        "🏆 <b>Перекличка VMEDA · конкурс групп</b>\n\n"
        f"{PRIZE}\n\n"
        "Победит группа, набравшая больше всего голосов.\n\n"
        f"👥 В списке <b>{len(contest.groups)}</b> учебных групп. Открой перекличку, "
        "найди свою группу и проголосуй. <b>Один аккаунт — один голос.</b> "
        "Ссылку на карточку группы можно отправить одногруппникам прямо из бота.\n\n"
        "📚 В VMEDA собраны тесты по анатомии, препараты и тесты по гистологии, "
        "вопросы к зачёту по биохимии и материалы по нормальной физиологии."
    )
    if contest.ends_at is not None and contest.is_open():
        text += f"\n\n{_deadline(contest)}"
    button = InlineKeyboardButton(text="🗳 Открыть перекличку", url=_start_url(tb), style="primary")
    keyboard = InlineKeyboardBuilder()
    keyboard.row(button)
    if store.is_configured() and contest.is_open():
        from services.admin_broadcast import preview_text_preset

        await preview_text_preset(tb, callback, lambda: text, keyboard.as_markup)
        return

    await callback.answer()
    keyboard.button(text="🔙 Анонсы", callback_data="admin_announcements_menu")
    await tb.safe_edit_text(
        callback.message, f"<i>Предпросмотр. Отправка станет доступна при открытом голосовании.</i>\n\n{text}",
        parse_mode="HTML", reply_markup=keyboard.adjust(1).as_markup(),
    )


def _group_callback(action: str, contest, key: str) -> str:
    return f"{action}:{contest.id}:{key}"


def _matching_group(contest, contest_id: str, key: str) -> bool:
    return contest.id == contest_id and key in contest.groups


async def _screen(tb, contest, user_id: int, key: str | None):
    builder = InlineKeyboardBuilder()
    if key is None:
        counts = await asyncio.to_thread(store.counts, tb.STATS_DIR, contest.id)
        for group_key, label in contest.groups.items():
            builder.button(text=f"{label} · {counts.get(group_key, 0)}",
                           callback_data=_group_callback("rc_group", contest, group_key))
        builder.adjust(2)
        builder.button(text="🔙 Главное меню", callback_data="back_to_main")
        return (
            f"📋 <b>Перекличка · конкурс групп</b>\n\n{RULES}\n\n{_deadline(contest)}\nВыбери свою группу.",
            builder.as_markup(),
        )

    total, voted_for = await asyncio.to_thread(store.group_status, tb.STATS_DIR, contest.id, key, user_id)
    group = contest.groups[key]
    text = f"👥 <b>{escape(group)}</b>\nГолосов: <b>{total}</b>\n\n{RULES}\n\n{_deadline(contest)}"
    if voted_for == key:
        text += "\n\n✅ Твой голос учтён."
    elif voted_for is not None:
        label = contest.groups.get(voted_for)
        text += f"\n\nТвой голос уже учтён за <b>{escape(label)}</b>." if label else "\n\nТвой голос уже учтён."
    elif contest.is_open():
        builder.button(text="🗳 Голосовать за эту группу", callback_data=_group_callback("rc_vote", contest, key),
                       style="success")
    if contest.is_open():
        link = _start_url(tb, f"{START}_{contest.id}_{key}")
        share = urlencode({"url": link, "text": f"Голосуем за {group} в перекличке VMEDA"})
        builder.button(text="↗️ Поделиться с группой", url=f"https://t.me/share/url?{share}")
    builder.button(text="🔙 Все группы", callback_data="rollcall_menu")
    return text, builder.adjust(1).as_markup()


async def open_from_start(tb, message, payload: str) -> None:
    uid = message.from_user.id
    if not _private(message, uid):
        return
    contest = _load_contest(tb)
    if not contest:
        await message.answer("Конкурс пока недоступен.")
        return
    key = None
    if payload != START:
        contest_id, _, candidate = payload.removeprefix(START + "_").rpartition("_")
        if _matching_group(contest, contest_id, candidate):
            key = candidate
    try:
        text, keyboard = await _screen(tb, contest, uid, key)
    except sqlite3.Error:
        tb.logger.exception("Не удалось открыть конкурс переклички")
        await message.answer("Перекличка временно недоступна. Попробуй позже.")
        return
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)


async def public_callback(tb, callback, *, overview=False) -> None:
    uid = callback.from_user.id
    if not _private(callback.message, uid):
        await callback.answer("Открой перекличку в личном чате с ботом.", show_alert=True)
        return
    contest = _load_contest(tb)
    if not contest:
        await callback.answer("Конкурс пока недоступен.", show_alert=True)
        return

    key = None
    notice = None
    try:
        if not overview:
            parts = callback.data.split(":")
            if len(parts) == 3 and _matching_group(contest, parts[1], parts[2]):
                key = parts[2]
                if parts[0] == "rc_vote":
                    recorded = await asyncio.to_thread(store.cast_vote, tb.STATS_DIR, contest, key, uid)
                    if recorded is None:
                        notice = "Голосование завершено."
                    elif not recorded:
                        notice = "Твой голос уже учтён."
                    else:
                        notice = "Голос засчитан ✅"
            else:
                notice = "Эта кнопка устарела. Выбери группу из списка."
        text, keyboard = await _screen(tb, contest, uid, key)
    except sqlite3.Error:
        tb.logger.exception("Не удалось обработать голосование в перекличке")
        await callback.answer("Перекличка временно недоступна. Попробуй позже.", show_alert=True)
        return
    await callback.answer(notice)
    await tb.safe_edit_text(callback.message, text, parse_mode="HTML", reply_markup=keyboard)


def _voter_link(tb, user_id: int) -> str:
    username = tb.stats.get("user_username", {}).get(str(user_id))
    if isinstance(username, str) and USERNAME.fullmatch(username):
        return f'<a href="https://t.me/{username}">@{username}</a>'
    return f'<a href="tg://user?id={user_id}">Открыть профиль</a> · ID <code>{user_id}</code>'


async def admin_callback(tb, callback) -> None:
    uid = callback.from_user.id
    if not tb.is_admin(uid) or not _private(callback.message, uid):
        await callback.answer("Доступно администратору в личном чате.", show_alert=True)
        return

    contest = _load_contest(tb)
    builder = InlineKeyboardBuilder()
    roster = False
    try:
        if not contest:
            text = "📋 <b>Перекличка</b>\n\nГрупповой конкурс пока не настроен."
        elif callback.data == "admin_rollcall":
            counts = await asyncio.to_thread(store.counts, tb.STATS_DIR, contest.id)
            text = f"📋 <b>Перекличка · проголосовавшие</b>\n\n{_deadline(contest)}\nВыбери группу."
            for key, label in contest.groups.items():
                builder.button(text=f"{label} · {counts.get(key, 0)}",
                               callback_data=_group_callback("admin_rc_group", contest, key) + ":0")
            builder.adjust(2)
        else:
            parts = callback.data.split(":")
            if (len(parts) != 4 or not _matching_group(contest, parts[1], parts[2])
                    or not re.fullmatch(r"[0-9]{1,7}", parts[3])):
                await callback.answer("Группа или страница не найдена.", show_alert=True)
                return
            key = parts[2]
            total, page, last_page, voters = await asyncio.to_thread(
                store.voters_page, tb.STATS_DIR, contest.id, key, int(parts[3]), PAGE_SIZE,
            )
            roster = True
            lines = [f"👥 <b>{escape(contest.groups[key])}</b>", f"Проголосовали: <b>{total}</b>"]
            if voters:
                lines.extend(["", *(f"{i}. {_voter_link(tb, voter_id)}"
                                    for i, voter_id in enumerate(voters, page * PAGE_SIZE + 1))])
            else:
                lines.extend(["", "Голосов пока нет."])
            nav_prefix = _group_callback("admin_rc_group", contest, key)
            if last_page:
                lines.extend(["", f"Страница {page + 1} из {last_page + 1}"])
            if page > 0:
                builder.button(text="← Назад", callback_data=f"{nav_prefix}:{page - 1}")
            if page < last_page:
                builder.button(text="Далее →", callback_data=f"{nav_prefix}:{page + 1}")
            builder.adjust(2)
            builder.button(text="🔙 Группы", callback_data="admin_rollcall")
            text = "\n".join(lines)
    except sqlite3.Error:
        tb.logger.exception("Не удалось прочитать список голосов")
        await callback.answer("Список временно недоступен.", show_alert=True)
        return
    builder.row(InlineKeyboardButton(text="🔙 Админ-панель", callback_data="admin_panel"))
    await callback.answer()
    kwargs = dict(parse_mode="HTML", reply_markup=builder.as_markup(), disable_web_page_preview=True)
    if not roster:
        await tb.safe_edit_text(callback.message, text, **kwargs)
        return
    # Даже при невозможности отредактировать старое сообщение новый список защищён от пересылки.
    if getattr(callback.message, "has_protected_content", False):
        try:
            await callback.message.edit_text(text, **kwargs)
            return
        except TelegramBadRequest as error:
            if "message is not modified" in str(error).lower():
                return
    await callback.message.answer(text, protect_content=True, **kwargs)
