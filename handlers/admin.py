# -*- coding: utf-8 -*-
"""Админ-панель — Router вместо прямой регистрации на глобальном dp (Phase 5 рефакторинга, см.
CLAUDE.md — та же схема, что уже применена к остальным разделам в handlers/*.py). Импортирует
telegram_bot как tb вместо `from telegram_bot import ...`, потому что сам telegram_bot.py
импортирует этот модуль — циклическая связь разрешается тем, что этот импорт стоит ближе к концу
telegram_bot.py, когда все нужные отсюда имена уже определены в его модульном пространстве имён.

Два состояния FSM (ADMIN_PENDING/handle_admin_pending_action и ASSISTANT_PENDING/
handle_assistant_pending_action) и связанные с ними служебные словари (ADMIN_CHANNEL_POST_PREVIEW,
ASSISTANT_DM_REQUESTS, ASSISTANT_PENDING) НАМЕРЕННО остаются в telegram_bot.py, а не переехали
сюда: оба dispatcher'а зарегистрированы через `@dp.message(F.text)` напрямую на dp (не через
Router), и aiogram 3.7 пробует ВСЕ хендлеры, зарегистрированные прямо на корневом Dispatcher, в
порядке регистрации, прежде чем передать событие в любой include_router'нутый саброутер —
независимо от того, где текстуально стоит dp.include_router(...). Если бы эти два dispatcher'а
переехали в Router, они начали бы получать сообщения ПОСЛЕ остальных `@dp.message(...)`
хендлеров, зарегистрированных прямо на dp (включая handle_keyword_search — тот же самый риск,
что и с handle_question_number/handle_keyword_search, см. handlers/biology.py). Поэтому здесь —
только клавиатуры/тексты/callback_query-хендлеры админ-панели и панели помощника; ссылки на
ADMIN_PENDING/ADMIN_CHANNEL_POST_PREVIEW/ASSISTANT_PENDING/ASSISTANT_DM_REQUESTS идут через tb.,
так как эти словари остаются определены в telegram_bot.py."""
import asyncio
import os
import re
import time
from datetime import timedelta
from html import escape

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery, FSInputFile, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import telegram_bot as tb
from handlers import rollcall_contest
from services.account_blocks import is_blocked, update_block
from services.telegram_ui import escaped_text_pages

router = Router()

# ==================== АДМИН-ПАНЕЛЬ ====================

ADMIN_USERLIST_PAGE_SIZE = 25

def parse_channel_post_buttons(raw: str):
    """Разбирает построчный ввод "Текст | Ссылка" в список кнопок.
    Возвращает None, если формат хотя бы одной строки некорректен."""
    buttons = []
    for line in raw.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" not in line:
            return None
        label, url = line.split("|", 1)
        label = label.strip()
        url = url.strip()
        if not label or not url.startswith(("http://", "https://", "tg://")):
            return None
        buttons.append((label, url))
    return buttons or None

def build_channel_post_builder(buttons: list) -> InlineKeyboardBuilder:
    builder = InlineKeyboardBuilder()
    for label, url in buttons:
        builder.row(InlineKeyboardButton(text=label, url=url))
    return builder

def build_channel_post_keyboard(buttons: list):
    return build_channel_post_builder(buttons).as_markup() if buttons else None

def get_admin_menu():
    builder = InlineKeyboardBuilder()
    builder.button(text="📊 Статистика", callback_data="admin_stats")
    builder.button(text="📅 Статистика оплат по месяцам", callback_data="admin_monthly_payments")
    builder.button(text="📆 CodeePay · оплаты по дням", callback_data="admin_codeepay_day:today")
    builder.button(text="🏦 Платежи СБП codeePay", callback_data="admin_sbp:0")
    builder.button(text="📥 Экспорт stats.json", callback_data="admin_export_stats")
    builder.button(text="👥 Список пользователей", callback_data="admin_userlist:0")
    builder.button(text="🔎 Найти пользователя", callback_data="admin_lookup_prompt")
    builder.button(text="🧪 Выдать тестовый доступ miniapp", callback_data="admin_tester_grant")
    builder.button(text="🧪 Отозвать тестовый доступ miniapp", callback_data="admin_tester_revoke")
    builder.button(text="🧪 Тестировщики miniapp", callback_data="admin_tester_list")
    from services.miniapp_policy import promo_active
    builder.button(text="🎁 Промо miniapp: " + ("ВКЛ — выключить" if promo_active(tb) else "ВЫКЛ — открыть всем"),
                   callback_data="admin_miniapp_promo")
    builder.button(text="🔍 Поиск по контенту", callback_data="admin_content_search_prompt")
    builder.button(text="🔓 Дать доступ по username/ID", callback_data="admin_grant_prompt")
    builder.button(text="🚫 Отозвать доступ по username/ID", callback_data="admin_revoke_prompt")
    builder.button(text="⛔ Блокировки пользователей", callback_data="admin_account_blocks")
    builder.button(text="🦴 Дать демо-доступ к Анатомии", callback_data="admin_grant_anatomy_demo_prompt")
    builder.button(text="🦴🚫 Забрать демо-доступ к Анатомии", callback_data="admin_revoke_anatomy_demo_prompt")
    builder.button(text="🧑‍💼 Назначить помощника админа", callback_data="admin_grant_assistant_prompt")
    builder.button(text="🧑‍💼🚫 Снять помощника админа", callback_data="admin_revoke_assistant_prompt")
    builder.button(text="💳 Назначить админа платежей", callback_data="admin_grant_payment_admin_prompt")
    builder.button(text="💳🚫 Снять админа платежей", callback_data="admin_revoke_payment_admin_prompt")
    builder.button(text="✉️ Написать пользователю", callback_data="admin_dm_prompt")
    builder.button(text="⚔️ Битва рефералов", callback_data="admin_battle_menu")
    builder.button(text="📋 Перекличка · проголосовавшие", callback_data="admin_rollcall")
    builder.button(text="💰 Записать донат рублями", callback_data="admin_donation_prompt")
    builder.button(text="💎 Выдать подписку по username/ID", callback_data="admin_subscription_prompt")
    builder.button(text="💎👥 Выдать подписку нескольким сразу", callback_data="admin_bulk_subscription_prompt")
    builder.button(
        text=f"🪪 Заявки на бейджики ({len(tb.stats.get('badge_orders', {}))})",
        callback_data="badges:admin:0",
    )
    builder.button(text="🎁 Восстановить доступ исчерпавшим (7 дней)", callback_data="admin_restore_access_confirm")
    builder.button(
        text=f"📣 Напомнить о реферале/подписке (<{tb.REFERRAL_FULL_ACCESS_THRESHOLD} реф.)",
        callback_data="admin_referral_reminder_confirm",
    )
    builder.button(
        text=f"🔥 Скидка 10% без рефералов (<{tb.REFERRAL_FULL_ACCESS_THRESHOLD} реф.)",
        callback_data="admin_discount_promo_confirm",
    )
    builder.button(text="📣 Анонсы", callback_data="admin_announcements_menu")
    builder.button(text="📤 Опубликовать пост в канал", callback_data="admin_channel_post_prompt")
    builder.button(
        text="🦴🔧 Техрежим Анатомии: ВКЛ (закрыта)" if tb.anatomy_maintenance_mode_enabled()
        else "🦴🔧 Техрежим Анатомии: ВЫКЛ (открыта)",
        callback_data="admin_anatomy_maintenance_toggle",
    )
    builder.button(text="🔬 Открыть Гистологию всем на 24ч", callback_data="admin_histology_promo_confirm")
    builder.button(text="🎉 Снять все ограничения всем на 24ч", callback_data="admin_global_promo_confirm")
    builder.button(text="🎉 Снять все ограничения всем на 12ч", callback_data="admin_global_promo_12h_confirm")
    builder.button(text="🔒 Вернуть ограничения", callback_data="admin_restore_restrictions_confirm")
    pending_ai_cache = tb.get_pending_ai_cache_count()
    builder.button(
        text=f"🤖 Модерация AI-кэша ({pending_ai_cache})" if pending_ai_cache else "🤖 Модерация AI-кэша",
        callback_data="admin_ai_cache_queue",
    )
    error_log_count = len(tb.stats.get("ai_error_log", []))
    builder.button(
        text=f"🩺 Ошибки AI-провайдеров ({error_log_count})" if error_log_count else "🩺 Ошибки AI-провайдеров",
        callback_data="admin_ai_error_log",
    )
    builder.adjust(1)
    return builder.as_markup()

def get_admin_battle_keyboard():
    builder = InlineKeyboardBuilder()
    if tb.is_battle_active():
        builder.button(text="🔄 Обновить", callback_data="admin_battle_menu")
        builder.button(text="📣 Разослать напоминание о битве", callback_data="admin_battle_remind_confirm")
        builder.button(text="🛑 Завершить досрочно", callback_data="admin_battle_end_confirm")
    else:
        builder.button(text="🚀 Начать битву рефералов (неделя)", callback_data="admin_battle_start_confirm")
    battle = tb.stats.get("referral_battle")
    if battle and battle.get("results") is not None:
        builder.button(text="🏁 Итоги последней битвы (для публикации)", callback_data="admin_battle_last_results")
    builder.button(text="🔙 В админ-панель", callback_data="admin_panel")
    builder.adjust(1)
    return builder.as_markup()

def get_admin_battle_text() -> str:
    if tb.is_battle_active():
        battle = tb.stats["referral_battle"]
        remaining = tb.format_time_left(battle["end_ts"] - time.time())
        leaderboard = tb.get_battle_leaderboard()
        lines = [
            f"⚔️ <b>Битва рефералов — идёт!</b>\n{tb.DIVIDER}\n",
            tb.BATTLE_CHANNEL_POSTING_NOTICE,
            "",
            f"⏳ Осталось: <b>{remaining}</b>\n",
        ]
        if leaderboard:
            for i, (uid, diff) in enumerate(leaderboard):
                name = tb.stats["user_names"].get(uid, f"Пользователь {uid}")
                lines.append(f"{tb.battle_place_icon(i)} {name} — <b>{diff}</b>")
        else:
            lines.append("Пока никто не пригласил друзей в рамках битвы.")
        return "\n".join(lines)
    return (
        f"⚔️ <b>Битва рефералов</b>\n{tb.DIVIDER}\n\n"
        "Сейчас битва не идёт.\n\n"
        f"Запусти битву на {tb.format_battle_duration()} — топ-5 пользователей по числу приглашённых друзей за это время "
        f"получат призы:\n\n{tb.format_battle_prizes_block()}\n\n"
        "Всем пользователям бота придёт рассылка с объявлением о старте и правилах."
    )

def get_admin_announcements_keyboard(back_callback: str = "admin_panel"):
    """Шаблоны анонсов и создание рассылки. Кнопка «Назад» учитывает роль админа."""
    builder = InlineKeyboardBuilder()
    builder.button(text="🔥 Анонс тестов по анатомии · скидка 24 часа", callback_data="admin_announce_anatomy_campaign")
    builder.button(text="💎 Подписки для 2 курса", callback_data="admin_announce_study_offers")
    builder.button(text=f"🎁 Анатомия и гистология · {tb.EXAM_TRIAL_HOURS} часов", callback_data="admin_announce_study_trial")
    if back_callback == "admin_panel":
        builder.button(text="📝 Создать рассылку с кнопками", callback_data="admin_broadcast_prompt")
    builder.button(text="📊 Отчёты о рассылках", callback_data="admin_broadcast_reports")
    builder.button(text="❄️ Всё к зимней сессии · с фото", callback_data="admin_announce_exam_updates")
    builder.button(text="🛡 Анонс MED VPN · с фото", callback_data="admin_announce_med_vpn")
    builder.button(text="🪪 Анонс медицинских бейджиков", callback_data="admin_announce_badges_confirm")
    builder.button(text="📣 Оповещение о подписке", callback_data="admin_announce_subscription_confirm")
    builder.button(text="📣 Анонс раздела поддержки", callback_data="admin_announce_support_confirm")
    builder.button(text="📣 Анонс раздела Анатомия", callback_data="admin_announce_anatomy_confirm")
    builder.button(text="📣 Анонс Экзамена (ТЕСТ/теория/практика)", callback_data="admin_announce_anatomy_exam_confirm")
    builder.button(text="📣 Анонс теста по латыни", callback_data="admin_announce_anatomy_latin_confirm")
    builder.button(text="📣 Анонс VMedA AI", callback_data="admin_announce_ai_confirm")
    builder.button(text="📋 Анонс конкурса групп", callback_data="admin_announce_rollcall_contest")
    if not tb.rollcall_contest_configured():
        builder.button(text="📋 Анонс переклички первого курса", callback_data="admin_announce_rollcall_confirm")
    builder.button(text="🔙 Назад", callback_data=back_callback)
    builder.adjust(1)
    return builder.as_markup()

def get_admin_back_keyboard():
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin_panel"))
    return builder.as_markup()

def get_admin_stats_keyboard(breaker_tripped: bool):
    """Как get_admin_back_keyboard(), плюс кнопка сброса AI-автовыключателя, когда он сработал —
    единственный способ снова включить AI после срабатывания (см. tb.reset_ai_circuit_breaker)."""
    builder = InlineKeyboardBuilder()
    if breaker_tripped:
        builder.row(InlineKeyboardButton(text="🔓 Сбросить AI-автовыключатель", callback_data="admin_ai_breaker_reset"))
    builder.row(InlineKeyboardButton(text="📅 Оплаты по месяцам", callback_data="admin_monthly_payments"))
    builder.row(InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin_panel"))
    return builder.as_markup()

def resolve_user_by_username(raw: str):
    """Резолвит введённый админом идентификатор — username (с @ или без) или
    числовой Telegram ID — в (username_или_None, target_id_или_None). ID должен
    принадлежать пользователю, который уже писал боту. username может быть None,
    если пользователь найден по ID, но своего username у него нет."""
    identifier = raw.strip().lstrip("@")
    if identifier.isdigit():
        user_id = int(identifier)
        if user_id in tb.stats["total_users"]:
            return tb.stats["user_username"].get(str(user_id)), user_id
        return None, None
    username = identifier.lower()
    return username, tb.stats["usernames"].get(username)

def format_admin_target_label(username, target_id: int) -> str:
    return f"@{username} (ID {target_id})" if username else f"ID {target_id}"

def resolve_bulk_usernames(raw: str) -> tuple:
    """Разбирает многострочный/через-запятую/через-пробел список username'ов или ID (см.
    admin_bulk_subscription_prompt) через тот же resolve_user_by_username, что и одиночная выдача
    — ни username-с-@, ни числовой ID не приобретают тут новой семантики. Дедуплицирует по
    ИТОГОВОМУ target_id, а не по сырому токену — один и тот же человек мог быть указан и по
    @username, и по ID в одном списке, и не должен получить/оплатить подписку дважды. Возвращает
    (resolved, not_found): resolved — [(label, target_id), ...] в порядке первого упоминания;
    not_found — сырые токены, которые не удалось резолвить (человек ещё не писал боту)."""
    tokens = [t for t in re.split(r"[\s,;]+", raw.strip()) if t]
    resolved = []
    seen_ids = set()
    not_found = []
    for token in tokens:
        username, target_id = resolve_user_by_username(token)
        if not target_id:
            not_found.append(token)
            continue
        if target_id in seen_ids:
            continue
        seen_ids.add(target_id)
        resolved.append((format_admin_target_label(username, target_id), target_id))
    return resolved, not_found

def format_user_line(user_id: int) -> str:
    uid_str = str(user_id)
    username = tb.stats["user_username"].get(uid_str)
    handle = f"@{username}" if username else "(без username)"
    name = tb.stats["user_names"].get(uid_str, "—")
    refs = len(tb.stats["referrals"].get(uid_str, []))
    granted = " 🔓" if user_id in tb.stats["manual_access_granted"] else ""
    anatomy_demo = " 🦴" if user_id in tb.stats["manual_anatomy_demo_granted"] else ""
    assistant = " 🧑‍💼" if user_id in tb.stats["assistant_admins"] else ""
    payment_admin = " 💳" if user_id in tb.stats["payment_admins"] else ""
    return f"<code>{user_id}</code> — {handle} — {name} — реф: {refs}{granted}{anatomy_demo}{assistant}{payment_admin}"

def get_admin_userlist_page(page: int):
    all_ids = sorted(tb.stats["total_users"])
    total = len(all_ids)
    start = page * ADMIN_USERLIST_PAGE_SIZE
    end = start + ADMIN_USERLIST_PAGE_SIZE
    chunk = all_ids[start:end]
    lines = [f"👥 <b>Пользователи</b> ({total} всего)\n{tb.DIVIDER}"]
    lines.extend(format_user_line(uid) for uid in chunk)
    text = "\n".join(lines)
    builder = InlineKeyboardBuilder()
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"admin_userlist:{page-1}"))
    if end < total:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"admin_userlist:{page+1}"))
    if nav:
        builder.row(*nav)
    builder.row(InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin_panel"))
    return text, builder.as_markup()

def get_admin_user_card_text(target_id: int) -> str:
    """Единая карточка одного пользователя — вся информация, разбросанная раньше по трём
    слепым username/ID-промптам (выдача доступа, выдача подписки, DM), в одном экране, чтобы
    админ видел текущее состояние ПЕРЕД тем, как что-то менять."""
    uid_str = str(target_id)
    username = tb.stats["user_username"].get(uid_str)
    name = tb.stats["user_names"].get(uid_str, "—")
    label = format_admin_target_label(username, target_id)

    from services.miniapp_testers import has_test_access
    roles = []
    if tb.is_admin(target_id):
        roles.append("👑 админ")
    if tb.is_assistant_admin(target_id):
        roles.append("🧑‍💼 помощник")
    if tb.is_payment_admin(target_id):
        roles.append("💳 админ платежей")
    roles_line = ", ".join(roles) if roles else "—"

    refs_total = tb.get_referral_count(target_id)
    refs_month = tb.get_referral_count_this_month(target_id)
    manual = "✅" if target_id in tb.stats["manual_access_granted"] else "❌"
    anatomy_demo = "✅" if target_id in tb.stats["manual_anatomy_demo_granted"] else "❌"

    if tb.has_temp_access(target_id):
        expiry = tb.get_temp_access_expiry(target_id)
        temp_line = f"до {tb.datetime.fromtimestamp(expiry, tb.APP_TIMEZONE).strftime('%d.%m.%Y %H:%M')}"
    else:
        temp_line = "нет"

    sub = tb.get_subscription(target_id)
    if sub and tb.has_active_subscription(target_id):
        tier_cfg = tb.SUBSCRIPTION_TIERS.get(sub.get("tier"), {})
        title = tier_cfg.get("title", f"тариф {sub.get('tier')}")
        emoji = tier_cfg.get("emoji", "💎")
        sub_line = f"{emoji} {title} ({tb.format_subscription_expiry(sub.get('expires'))})"
    elif sub:
        sub_line = "истекла"
    else:
        sub_line = "нет"

    ai_used = tb.get_ai_usage_today(target_id)

    return (
        f"🔎 <b>Карточка пользователя</b>\n{tb.DIVIDER}\n\n"
        f"{label}\n"
        f"Имя: {name}\n"
        f"Роли: {roles_line}\n\n"
        f"🔗 Рефералов всего: <b>{refs_total}</b>, в этом месяце: <b>{refs_month}</b> "
        f"(порог {tb.REFERRAL_FULL_ACCESS_THRESHOLD})\n"
        f"⛔ Блокировка VMEDA: {'да' if is_blocked(tb.stats, target_id) else 'нет'}\n"
        f"🧪 Тестовый доступ miniapp: {'✅' if has_test_access(tb, target_id) else '❌'}\n"
        f"🔓 Ручной доступ: {manual}\n"
        f"🦴 Демо-доступ Анатомия: {anatomy_demo}\n"
        f"⏳ Временный доступ (реф./перекличка): {temp_line}\n"
        f"💎 Подписка: {sub_line}\n"
        f"🤖 AI сегодня: <b>{ai_used}</b>\n"
        f"🦴 Анатомия доступна сейчас: {'✅' if tb.anatomy_access_ok(target_id) else '❌'}\n"
        f"🔬 Гистология доступна сейчас: {'✅' if tb.histology_access_ok(target_id) else '❌'}"
    )

def get_admin_user_card_keyboard(target_id: int):
    builder = InlineKeyboardBuilder()
    if target_id in tb.stats["manual_access_granted"]:
        builder.button(text="🚫 Отозвать доступ", callback_data=f"admin_card_access:{target_id}:revoke")
    else:
        builder.button(text="🔓 Выдать доступ", callback_data=f"admin_card_access:{target_id}:grant")
    if target_id in tb.stats["manual_anatomy_demo_granted"]:
        builder.button(text="🦴🚫 Забрать демо Анатомии", callback_data=f"admin_card_anatomy_demo:{target_id}:revoke")
    else:
        builder.button(text="🦴 Дать демо Анатомии", callback_data=f"admin_card_anatomy_demo:{target_id}:grant")
    builder.button(text="✉️ Написать", callback_data=f"admin_card_dm:{target_id}")
    builder.button(text="💎 Выдать подписку", callback_data=f"admin_card_sub:{target_id}")
    builder.button(text="🔙 В админ-панель", callback_data="admin_panel")
    builder.adjust(1)
    return builder.as_markup()

@router.callback_query(F.data == "admin_lookup_prompt")
async def cb_admin_lookup_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "lookup_username"}
    await tb.safe_edit_text(
        callback.message,
        "🔎 <b>Найти пользователя</b>\n\nОтправь username пользователя (с @ или без, например "
        "<code>@ivanov</code>) или его числовой ID — откроется карточка со всей информацией "
        "о нём и быстрые кнопки действий.",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data.startswith("admin_card_access:"))
async def cb_admin_card_access(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    _, target_id_raw, op = callback.data.split(":")
    target_id = int(target_id_raw)
    if op == "grant":
        if target_id not in tb.stats["manual_access_granted"]:
            tb.stats["manual_access_granted"].append(target_id)
            tb.save_stats()
        await callback.answer("✅ Доступ выдан")
        try:
            await tb.bot.send_message(
                target_id,
                "🎉 Администратор открыл тебе полный доступ к боту без необходимости приглашать друзей!",
                parse_mode="HTML"
            )
        except Exception:
            tb.logger.exception("Не удалось уведомить пользователя %s о выдаче доступа", target_id)
    else:
        if target_id in tb.stats["manual_access_granted"]:
            tb.stats["manual_access_granted"].remove(target_id)
            tb.save_stats()
        await callback.answer("✅ Доступ отозван")
    await tb.safe_edit_text(
        callback.message, get_admin_user_card_text(target_id),
        parse_mode="HTML", reply_markup=get_admin_user_card_keyboard(target_id),
    )

@router.callback_query(F.data.startswith("admin_card_anatomy_demo:"))
async def cb_admin_card_anatomy_demo(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    _, target_id_raw, op = callback.data.split(":")
    target_id = int(target_id_raw)
    if op == "grant":
        if target_id not in tb.stats["manual_anatomy_demo_granted"]:
            tb.stats["manual_anatomy_demo_granted"].append(target_id)
            tb.save_stats()
        await callback.answer("✅ Демо-доступ выдан")
        try:
            await tb.bot.send_message(
                target_id,
                "🦴 Администратор открыл тебе демо-доступ к разделу «Анатомия»!",
                parse_mode="HTML"
            )
        except Exception:
            tb.logger.exception("Не удалось уведомить пользователя %s о выдаче демо-доступа к анатомии", target_id)
    else:
        if target_id in tb.stats["manual_anatomy_demo_granted"]:
            tb.stats["manual_anatomy_demo_granted"].remove(target_id)
            tb.save_stats()
        await callback.answer("✅ Демо-доступ отозван")
    await tb.safe_edit_text(
        callback.message, get_admin_user_card_text(target_id),
        parse_mode="HTML", reply_markup=get_admin_user_card_keyboard(target_id),
    )

@router.callback_query(F.data.startswith("admin_card_dm:"))
async def cb_admin_card_dm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    target_id = int(callback.data.split(":")[1])
    await callback.answer()
    label = format_admin_target_label(tb.stats["user_username"].get(str(target_id)), target_id)
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "dm_message", "target_id": target_id, "target_label": label}
    await tb.safe_edit_text(
        callback.message,
        f"✉️ <b>Личное сообщение для {label}</b>\n\nОтправь текст сообщения или стикер.",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data.startswith("admin_card_sub:"))
async def cb_admin_card_sub(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    target_id = int(callback.data.split(":")[1])
    label = format_admin_target_label(tb.stats["user_username"].get(str(target_id)), target_id)
    tb.ADMIN_PENDING[callback.from_user.id] = {
        "action": "record_subscription_tier", "target_id": target_id, "target_label": label,
    }
    tier_lines = "\n".join(
        f"{t} — {cfg['title']} ({cfg['price_rub']}₽)" for t, cfg in tb.ADMIN_GRANTABLE_TIERS.items()
    )
    await callback.answer()
    await callback.message.answer(
        f"💎 Выбери тариф для {label} кнопкой ниже или пришли номер:\n\n{tier_lines}",
        parse_mode="HTML",
        reply_markup=tb.get_admin_tier_reply_keyboard()
    )

CONTENT_SEARCH_PER_SUBJECT_LIMIT = 5

def _content_search_flat_bank(bank: dict, q: str, limit: int = CONTENT_SEARCH_PER_SUBJECT_LIMIT):
    """Общий поиск по банкам вида {номер: {"title":..., "answer":...}} — этой формы Биология
    (QUESTIONS) и Физика (PHYSICS_QUESTIONS)."""
    matches = []
    for num, item in bank.items():
        title = item.get("title") or ""
        answer = item.get("answer") or ""
        if q in title.lower() or q in answer.lower():
            matches.append((f"№{num}", title))
            if len(matches) >= limit:
                break
    return matches

def _content_search_chemistry_theory(q: str, limit: int = CONTENT_SEARCH_PER_SUBJECT_LIMIT):
    matches = []
    for num, ticket in tb.CHEMISTRY_THEORY_TICKETS.items():
        for idx, qd in enumerate(ticket.get("questions", [])):
            title = qd.get("title") or ""
            answer = qd.get("answer") or ""
            if q in title.lower() or q in answer.lower():
                matches.append((f"билет {num}, вопрос {idx + 1}", title))
                if len(matches) >= limit:
                    return matches
    return matches

def _content_search_chemistry_practice(q: str, limit: int = CONTENT_SEARCH_PER_SUBJECT_LIMIT):
    matches = []
    for num, ticket in tb.CHEMISTRY_PRACTICE_TICKETS.items():
        title = ticket.get("title") or ""
        content = ticket.get("content") or ""
        if q in title.lower() or q in content.lower():
            matches.append((f"билет {num}", title))
            if len(matches) >= limit:
                break
    return matches

def _content_search_anatomy_exam_test(q: str, limit: int = CONTENT_SEARCH_PER_SUBJECT_LIMIT):
    matches = []
    for part in tb.ANATOMY_EXAM_TEST_PARTS:
        for qd in part.get("questions", []):
            haystacks = [qd.get("question") or ""] + list(qd.get("options", {}).values())
            if any(q in h.lower() for h in haystacks if h):
                matches.append((f"{part['title']}, №{qd['num']}", qd["question"]))
                if len(matches) >= limit:
                    return matches
    return matches

def get_admin_content_search_text(query: str) -> str:
    """Ищет подстроку (регистронезависимо) по нескольким банкам контента сразу — Биология,
    Физика, Химия (билеты теории/практики), Анатомия-ТЕСТ, плюс переиспользует уже готовые
    search_physiology()/search_operative_surgery() (те же функции, что стоят за пользовательским
    поиском в этих двух разделах). Цель — быстро найти конкретный вопрос по жалобе пользователя
    ("вопрос про X неправильный"), не листая раздел вручную в поисках нужной формулировки.
    Только для чтения — сама правка контента делается как обычно, прямым редактированием JSON.
    НЕ покрывает Химию (теория/задачи/лабы вне билетов) и Анатомию/Гистологию вне ТЕСТа — те
    либо не имеют плоской текстовой формы, либо не были приоритетом для этого инструмента."""
    q = query.strip()
    if not q:
        return "⚠️ Пустой запрос — пришли слово или фразу для поиска."
    q_lower = q.lower()
    safe_q = tb.html.escape(q)

    sections = [
        ("🧬 Биология", _content_search_flat_bank(tb.QUESTIONS, q_lower)),
        ("⚛️ Физика", _content_search_flat_bank(tb.PHYSICS_QUESTIONS, q_lower)),
        ("🧪 Химия — билеты теории", _content_search_chemistry_theory(q_lower)),
        ("🧪 Химия — билеты практики", _content_search_chemistry_practice(q_lower)),
        ("🦴 Анатомия — ТЕСТ", _content_search_anatomy_exam_test(q_lower)),
    ]

    physiology_hits = tb.search_physiology(q)
    if physiology_hits:
        sections.append((
            "🫀 Нормальная физиология",
            [(t["topic_id"], t["title"]) for t in physiology_hits[:CONTENT_SEARCH_PER_SUBJECT_LIMIT]],
        ))

    oh_topics, _oh_instruments, _oh_projections, _oh_stations = tb.search_operative_surgery(q)
    if oh_topics:
        sections.append((
            "🔪 Оперативная хирургия",
            [(t["number"], t["title"]) for t in oh_topics[:CONTENT_SEARCH_PER_SUBJECT_LIMIT]],
        ))

    lines = [f"🔍 <b>Поиск по контенту</b>: «{safe_q}»\n{tb.DIVIDER}"]
    total = 0
    for label, hits in sections:
        if not hits:
            continue
        total += len(hits)
        lines.append(f"\n{label}:")
        for ref, title in hits:
            title_short = title if len(title) <= 90 else title[:87] + "..."
            lines.append(f"  • {ref} — {title_short}")

    if total == 0:
        lines.append("\nНичего не найдено ни в одном разделе.")
    else:
        lines.append(
            f"\n{tb.DIVIDER}\nВсего найдено: {total} (до {CONTENT_SEARCH_PER_SUBJECT_LIMIT} на раздел). "
            "Открой нужный вопрос как обычно в боте, чтобы посмотреть его целиком."
        )
    return "\n".join(lines)

@router.callback_query(F.data == "admin_content_search_prompt")
async def cb_admin_content_search_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "content_search"}
    await tb.safe_edit_text(
        callback.message,
        "🔍 <b>Поиск по контенту</b>\n\nПришли слово или фразу — поищу по вопросам Биологии, "
        "Физики, билетам Химии, тестовому банку Анатомии, Физиологии и Оперативной хирургии. "
        "Можно искать сколько угодно раз подряд, не возвращаясь в меню.",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_panel")
async def cb_admin_panel(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING.pop(callback.from_user.id, None)
    from services import admin_broadcast
    admin_broadcast.drafts.pop(callback.from_user.id, None)
    await tb.safe_edit_text(
        callback.message,
        f"🛠 <b>Админ-панель</b>\n{tb.DIVIDER}\n\nВыбери действие:",
        parse_mode="HTML",
        reply_markup=get_admin_menu()
    )

@router.callback_query(F.data == "admin_battle_menu")
async def cb_admin_battle_menu(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    await tb.safe_edit_text(
        callback.message,
        get_admin_battle_text(),
        parse_mode="HTML",
        reply_markup=get_admin_battle_keyboard()
    )

@router.callback_query((F.data == "admin_rollcall") | F.data.startswith("admin_rc_group:"))
async def cb_admin_rollcall(callback: CallbackQuery):
    await rollcall_contest.admin_callback(tb, callback)

@router.callback_query(F.data == "admin_announce_rollcall_contest")
async def cb_admin_announce_rollcall_contest(callback: CallbackQuery):
    await rollcall_contest.announcement_preview(tb, callback)

@router.callback_query(F.data == "admin_announcements_menu")
async def cb_admin_announcements_menu(callback: CallbackQuery):
    user_id = callback.from_user.id
    if not (tb.is_admin(user_id) or tb.is_payment_admin(user_id)):
        await callback.answer()
        return
    await callback.answer()
    back_callback = "admin_panel" if tb.is_admin(user_id) else "payment_admin_panel"
    await tb.safe_edit_text(
        callback.message,
        f"📣 <b>Анонсы</b>\n{tb.DIVIDER}\n\nВыбери шаблон или создай рассылку. Сначала откроется предпросмотр.",
        parse_mode="HTML",
        reply_markup=get_admin_announcements_keyboard(back_callback)
    )

@router.callback_query(F.data.in_({"admin_announce_anatomy_campaign", "admin_announce_study_offers", "admin_announce_study_trial"}))
async def cb_admin_announce_study(callback: CallbackQuery):
    from services import study_announcements
    from services.admin_broadcast import preview_text_preset

    campaign = callback.data == "admin_announce_anatomy_campaign"
    if campaign:
        text = study_announcements.anatomy_test_campaign_text
        keyboard = study_announcements.anatomy_test_campaign_keyboard
    elif callback.data == "admin_announce_study_offers":
        text = study_announcements.subscription_text
        keyboard = study_announcements.subscription_keyboard
    else:
        text = study_announcements.trial_text
        keyboard = study_announcements.trial_keyboard

    def keyboard_with_miniapp():
        markup = keyboard()
        if tb.MINIAPP_URL:
            markup.inline_keyboard.extend(tb.get_miniapp_keyboard().inline_keyboard)
        return markup

    await preview_text_preset(tb, callback, text, keyboard_with_miniapp,
                              activates_subscription_sale=campaign,
                              photo_path=study_announcements.ANATOMY_CAMPAIGN_IMAGE if campaign else None)


@router.callback_query(F.data == "admin_announce_exam_updates")
async def cb_admin_announce_exam_updates(callback: CallbackQuery):
    from services import study_announcements
    from services.admin_broadcast import preview_text_preset

    await preview_text_preset(
        tb,
        callback,
        study_announcements.winter_session_text,
        lambda: study_announcements.winter_session_keyboard(tb.MINIAPP_URL),
        activates_subscription_sale=True,
        subscription_sale_rate=study_announcements.WINTER_SESSION_SALE_RATE,
        subscription_sale_hours=study_announcements.WINTER_SESSION_SALE_HOURS,
        photo_path=study_announcements.WINTER_SESSION_IMAGE,
    )


@router.callback_query(F.data == "admin_announce_med_vpn")
async def cb_admin_announce_med_vpn(callback: CallbackQuery):
    from services import vpn_announcement
    from services.admin_broadcast import preview_text_preset

    await preview_text_preset(
        tb, callback, vpn_announcement.text, vpn_announcement.keyboard,
        photo_path=vpn_announcement.IMAGE,
    )


@router.callback_query(F.data == "admin_battle_last_results")
async def cb_admin_battle_last_results(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    battle = tb.stats.get("referral_battle")
    results = battle.get("results") if battle else None
    if results is None:
        await callback.answer("Нет сохранённых итогов ни одной завершённой битвы", show_alert=True)
        return
    await callback.answer()
    text = tb.get_battle_results_announcement_text(results)
    await tb.safe_edit_text(
        callback.message,
        f"{text}\n\n{tb.DIVIDER}\n"
        "👆 Текст выше — в том же виде, что уходит пользователям рассылкой. "
        "Скопируй его, чтобы опубликовать отдельно.",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_battle_start_confirm")
async def cb_admin_battle_start_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, начать битву на неделю", callback_data="admin_battle_start_go")
    builder.button(text="❌ Отмена", callback_data="admin_battle_menu")
    builder.adjust(1)
    await tb.safe_edit_text(
        callback.message,
        "⚔️ <b>Подтверди запуск битвы рефералов</b>\n\n"
        f"Битва продлится {tb.format_battle_duration()}, топ-5 по числу новых приглашённых получат призы:\n\n"
        f"{tb.format_battle_prizes_block()}\n\nВсем пользователям придёт рассылка с объявлением.",
        parse_mode="HTML",
        reply_markup=builder.as_markup()
    )

@router.callback_query(F.data == "admin_battle_start_go")
async def cb_admin_battle_start_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    if tb.is_battle_active():
        await callback.answer("Битва уже идёт", show_alert=True)
        return
    await callback.answer("🚀 Битва запущена!", show_alert=True)
    tb.start_referral_battle()
    asyncio.create_task(tb._battle_timer(tb.stats["referral_battle"]["end_ts"]))
    asyncio.create_task(tb.announce_battle_start())
    await tb.safe_edit_text(
        callback.message,
        get_admin_battle_text(),
        parse_mode="HTML",
        reply_markup=get_admin_battle_keyboard()
    )

@router.callback_query(F.data == "admin_anatomy_maintenance_toggle")
async def cb_admin_anatomy_maintenance_toggle(callback: CallbackQuery):
    """Раньше единственный способ снять/включить техрежим Анатомии (ANATOMY_MAINTENANCE_MODE) —
    редеплой с изменённой константой в handlers/anatomy.py. Тумблер здесь пишет в
    stats["anatomy_maintenance_override"], которую anatomy_maintenance_mode_enabled() читает
    вместо захардкоженного значения — см. её докстринг. Без экрана подтверждения (как сброс
    AI-автовыключателя) — действие мгновенно обратимо повторным тапом, в отличие от рассылок."""
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    new_value = not tb.anatomy_maintenance_mode_enabled()
    tb.stats["anatomy_maintenance_override"] = new_value
    tb.save_stats()
    await callback.answer(
        "🔧 Основной курс анатомии закрыт в боте и miniapp. Тесты по анатомии доступны по обычным правилам." if new_value
        else "✅ Технический режим снят — Анатомия снова доступна как обычно.",
        show_alert=True,
    )
    await tb.safe_edit_text(
        callback.message,
        f"🛠 <b>Админ-панель</b>\n{tb.DIVIDER}\n\nВыбери действие:",
        parse_mode="HTML",
        reply_markup=get_admin_menu()
    )

@router.callback_query(F.data == "admin_histology_promo_confirm")
async def cb_admin_histology_promo_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, открыть на 24ч", callback_data="admin_histology_promo_go")
    builder.button(text="❌ Отмена", callback_data="admin_panel")
    builder.adjust(1)
    await tb.safe_edit_text(
        callback.message,
        "🔬 <b>Подтверди промо-доступ к Гистологии</b>\n\n"
        "Раздел станет бесплатным для всех на 24 часа. После этого доступ вернётся к обычному "
        f"правилу: {tb.REFERRAL_FULL_ACCESS_THRESHOLD} реферала или подписка (как остальные предметы).\n\n"
        "Всем пользователям придёт рассылка с объявлением.",
        parse_mode="HTML",
        reply_markup=builder.as_markup()
    )

@router.callback_query(F.data == "admin_histology_promo_go")
async def cb_admin_histology_promo_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    if tb.is_section_promo_active("histology"):
        await callback.answer("Промо уже идёт", show_alert=True)
        return
    await callback.answer("🚀 Гистология открыта для всех на 24 часа!", show_alert=True)
    tb.start_section_promo("histology", tb.HISTOLOGY_PROMO_SECONDS)
    asyncio.create_task(tb.announce_histology_promo_start())
    await tb.safe_edit_text(
        callback.message,
        "✅ Гистология открыта для всех на 24 часа.",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_global_promo_confirm")
async def cb_admin_global_promo_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, открыть всё на 24ч", callback_data="admin_global_promo_go")
    builder.button(text="❌ Отмена", callback_data="admin_panel")
    builder.adjust(1)
    await tb.safe_edit_text(
        callback.message,
        "🎉 <b>Подтверди снятие всех ограничений</b>\n\n"
        "Биология, Физика, Химия и Гистология станут бесплатными для всех пользователей на 24 часа — "
        "без рефералов и подписки. Анатомия (ещё в разработке) и скачивание билетов по биологии "
        "(всегда только по подписке) промо не затрагивает. После 24 часов доступ вернётся к обычным "
        "правилам каждого раздела.\n\n"
        "Всем пользователям придёт рассылка с объявлением.",
        parse_mode="HTML",
        reply_markup=builder.as_markup()
    )

@router.callback_query(F.data == "admin_global_promo_go")
async def cb_admin_global_promo_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    if tb.is_section_promo_active("global"):
        await callback.answer("Промо уже идёт", show_alert=True)
        return
    await callback.answer("🚀 Все ограничения сняты на 24 часа!", show_alert=True)
    tb.start_section_promo("global", tb.GLOBAL_PROMO_SECONDS)
    asyncio.create_task(tb.announce_global_promo_start())
    await tb.safe_edit_text(
        callback.message,
        "✅ Все ограничения сняты для всех на 24 часа.",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_global_promo_12h_confirm")
async def cb_admin_global_promo_12h_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, открыть всё на 12ч", callback_data="admin_global_promo_12h_go")
    builder.button(text="❌ Отмена", callback_data="admin_panel")
    builder.adjust(1)
    await tb.safe_edit_text(
        callback.message,
        "🎉 <b>Подтверди снятие всех ограничений на 12ч</b>\n\n"
        "Биология, Физика, Химия и Гистология станут бесплатными для всех пользователей на 12 часов — "
        "без рефералов и подписки. Анатомия (ещё в разработке) и скачивание билетов по биологии "
        "(всегда только по подписке) промо не затрагивает. После 12 часов доступ вернётся к обычным "
        "правилам каждого раздела.\n\n"
        "Всем пользователям придёт рассылка с объявлением.",
        parse_mode="HTML",
        reply_markup=builder.as_markup()
    )

@router.callback_query(F.data == "admin_global_promo_12h_go")
async def cb_admin_global_promo_12h_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    if tb.is_section_promo_active("global"):
        await callback.answer("Промо уже идёт", show_alert=True)
        return
    await callback.answer("🚀 Все ограничения сняты на 12 часов!", show_alert=True)
    tb.start_section_promo("global", tb.GLOBAL_PROMO_12H_SECONDS)
    asyncio.create_task(tb.announce_global_promo_12h_start())
    await tb.safe_edit_text(
        callback.message,
        "✅ Все ограничения сняты для всех на 12 часов.",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_restore_restrictions_confirm")
async def cb_admin_restore_restrictions_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    active = [section for section, until in tb.stats.get("section_promos", {}).items() if time.time() < until]
    if not active:
        await tb.safe_edit_text(
            callback.message,
            "🔒 Сейчас нет активных промо-доступов — возвращать нечего.",
            parse_mode="HTML",
            reply_markup=get_admin_back_keyboard()
        )
        return
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, вернуть ограничения", callback_data="admin_restore_restrictions_go")
    builder.button(text="❌ Отмена", callback_data="admin_panel")
    builder.adjust(1)
    await tb.safe_edit_text(
        callback.message,
        "🔒 <b>Подтверди возврат ограничений</b>\n\n"
        f"Сейчас активны промо-доступы: {', '.join(active)}. Все они будут закрыты немедленно, доступ "
        "вернётся к обычным правилам каждого раздела.",
        parse_mode="HTML",
        reply_markup=builder.as_markup()
    )

@router.callback_query(F.data == "admin_restore_restrictions_go")
async def cb_admin_restore_restrictions_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    tb.stats["section_promos"] = {}
    tb.save_stats()
    await callback.answer("🔒 Ограничения возвращены для всех.", show_alert=True)
    await tb.safe_edit_text(
        callback.message,
        "✅ Все активные промо-доступы закрыты, ограничения возвращены.",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_battle_end_confirm")
async def cb_admin_battle_end_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, завершить битву", callback_data="admin_battle_end_go")
    builder.button(text="❌ Отмена", callback_data="admin_battle_menu")
    builder.adjust(1)
    await tb.safe_edit_text(
        callback.message,
        "🛑 <b>Завершить битву досрочно?</b>\n\nПобедители будут определены по текущему рейтингу, "
        "всем пользователям придёт рассылка с итогами.",
        parse_mode="HTML",
        reply_markup=builder.as_markup()
    )

@router.callback_query(F.data == "admin_battle_end_go")
async def cb_admin_battle_end_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer("Битва завершена")
    await tb.resolve_referral_battle()
    await tb.safe_edit_text(
        callback.message,
        get_admin_battle_text(),
        parse_mode="HTML",
        reply_markup=get_admin_battle_keyboard()
    )

@router.callback_query(F.data == "admin_battle_remind_confirm")
async def cb_admin_battle_remind_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    if not tb.is_battle_active():
        await callback.answer("Битва сейчас не идёт", show_alert=True)
        return
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Отправить всем", callback_data="admin_battle_remind_go")
    builder.button(text="❌ Отмена", callback_data="admin_battle_menu")
    builder.adjust(1)
    preview = (
        f"👀 <b>Предпросмотр напоминания</b>\n{tb.DIVIDER}\n\n"
        f"{tb.get_battle_remind_broadcast_text()}\n\n{tb.DIVIDER}\n"
        f"Отправить это всем {len(tb.stats['total_users'])} пользователям?"
    )
    await tb.safe_edit_text(callback.message, preview, parse_mode="HTML", reply_markup=builder.as_markup())

@router.callback_query(F.data == "admin_battle_remind_go")
async def cb_admin_battle_remind_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    if not tb.is_battle_active():
        await callback.answer("Битва сейчас не идёт", show_alert=True)
        return
    await callback.answer("📣 Рассылка запущена!", show_alert=True)
    recipients = len(tb.stats["total_users"])
    tb.stats["broadcast_count"] = tb.stats.get("broadcast_count", 0) + 1
    tb.save_stats()
    builder = InlineKeyboardBuilder()
    builder.button(text="⚔️ Битва рефералов", callback_data="referral_battle")
    await tb._broadcast(tb.get_battle_remind_broadcast_text(), builder.as_markup())
    await tb.safe_edit_text(
        callback.message,
        f"✅ Напоминание о битве рефералов отправлено (попытка охватить {recipients} пользователей).",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_restore_access_confirm")
async def cb_admin_restore_access_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    cohort = tb.get_exhausted_users()
    if not cohort:
        await callback.answer("Сейчас нет пользователей с исчерпанным доступом", show_alert=True)
        return
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Восстановить и отправить", callback_data="admin_restore_access_go")
    builder.button(text="❌ Отмена", callback_data="admin_panel")
    builder.adjust(1)
    preview = (
        f"👀 <b>Предпросмотр рассылки</b>\n{tb.DIVIDER}\n\n"
        f"{tb.get_access_restored_broadcast_text()}\n\n{tb.DIVIDER}\n"
        f"Доступ будет восстановлен на 7 дней и рассылка отправлена {len(cohort)} пользователям, "
        "у которых закончились бесплатные заходы без рефералов.\n"
        "Правило с рефералами для остальных пользователей не изменится."
    )
    await tb.safe_edit_text(callback.message, preview, parse_mode="HTML", reply_markup=builder.as_markup())

@router.callback_query(F.data == "admin_restore_access_go")
async def cb_admin_restore_access_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    cohort = tb.get_exhausted_users()
    if not cohort:
        await callback.answer("Сейчас нет пользователей с исчерпанным доступом", show_alert=True)
        return
    await callback.answer("🎁 Восстанавливаю доступ и отправляю рассылку!", show_alert=True)
    expiry = time.time() + tb.TEMP_ACCESS_GRANT_SECONDS
    for uid in cohort:
        tb.stats["temporary_access"][str(uid)] = expiry
    tb.stats["broadcast_count"] = tb.stats.get("broadcast_count", 0) + 1
    tb.save_stats()
    await tb._broadcast_to(cohort, tb.get_access_restored_broadcast_text())
    await tb.safe_edit_text(
        callback.message,
        f"✅ Доступ восстановлен на 7 дней, рассылка отправлена (попытка охватить {len(cohort)} пользователей).\n\n"
        "Правило с рефералами (2 друга для доступа навсегда) для остальных не изменилось.",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_referral_reminder_confirm")
async def cb_admin_referral_reminder_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    cohort = tb.get_below_threshold_users()
    if not cohort:
        await callback.answer("Сейчас нет пользователей без бесплатного доступа", show_alert=True)
        return
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Отправить напоминание", callback_data="admin_referral_reminder_go")
    builder.button(text="❌ Отмена", callback_data="admin_panel")
    builder.adjust(1)
    preview = (
        f"👀 <b>Предпросмотр рассылки</b>\n{tb.DIVIDER}\n\n"
        f"{tb.get_referral_reminder_broadcast_text()}\n\n{tb.DIVIDER}\n"
        f"Рассылка уйдёт {len(cohort)} пользователям, у которых меньше "
        f"{tb.REFERRAL_FULL_ACCESS_THRESHOLD} рефералов и нет подписки/ручного/временного доступа. "
        "Никакой доступ не выдаётся — только напоминание пригласить друзей или оформить подписку."
    )
    await tb.safe_edit_text(callback.message, preview, parse_mode="HTML", reply_markup=builder.as_markup())

@router.callback_query(F.data == "admin_referral_reminder_go")
async def cb_admin_referral_reminder_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    cohort = tb.get_below_threshold_users()
    if not cohort:
        await callback.answer("Сейчас нет пользователей без бесплатного доступа", show_alert=True)
        return
    await callback.answer("📣 Рассылка запущена!", show_alert=True)
    tb.stats["broadcast_count"] = tb.stats.get("broadcast_count", 0) + 1
    tb.save_stats()
    await tb._broadcast_to(cohort, tb.get_referral_reminder_broadcast_text(), tb.get_referral_reminder_broadcast_keyboard())
    await tb.safe_edit_text(
        callback.message,
        f"✅ Напоминание отправлено (попытка охватить {len(cohort)} пользователей).",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_discount_promo_confirm")
async def cb_admin_discount_promo_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    cohort = tb.get_below_threshold_users()
    if not cohort:
        await callback.answer("Сейчас нет пользователей без бесплатного доступа", show_alert=True)
        return
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Отправить рассылку", callback_data="admin_discount_promo_go")
    builder.button(text="❌ Отмена", callback_data="admin_panel")
    builder.adjust(1)
    preview = (
        f"👀 <b>Предпросмотр рассылки</b>\n{tb.DIVIDER}\n\n"
        f"{tb.get_discount_promo_broadcast_text()}\n\n{tb.DIVIDER}\n"
        f"Рассылка уйдёт {len(cohort)} пользователям, у которых меньше "
        f"{tb.REFERRAL_FULL_ACCESS_THRESHOLD} рефералов и нет подписки/ручного/временного доступа. "
        "Кнопки в рассылке ведут прямо на оформление подписки со скидкой."
    )
    await tb.safe_edit_text(callback.message, preview, parse_mode="HTML", reply_markup=builder.as_markup())

@router.callback_query(F.data == "admin_discount_promo_go")
async def cb_admin_discount_promo_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    cohort = tb.get_below_threshold_users()
    if not cohort:
        await callback.answer("Сейчас нет пользователей без бесплатного доступа", show_alert=True)
        return
    import asyncio
    import time

    previous = tb.stats.get('subscription_sale_until')
    previous_rate = tb.stats.get('subscription_sale_rate')
    tb.stats['subscription_sale_until'] = time.time() + 24 * 60 * 60
    tb.stats['subscription_sale_rate'] = 0.10
    try:
        await asyncio.wrap_future(tb.save_stats())
    except Exception:
        if previous is None:
            tb.stats.pop('subscription_sale_until', None)
        else:
            tb.stats['subscription_sale_until'] = previous
        if previous_rate is None:
            tb.stats.pop('subscription_sale_rate', None)
        else:
            tb.stats['subscription_sale_rate'] = previous_rate
        await callback.answer("Не удалось сохранить скидку. Рассылка не запущена.", show_alert=True)
        return
    await callback.answer("📣 Рассылка запущена!", show_alert=True)
    tb.stats["broadcast_count"] = tb.stats.get("broadcast_count", 0) + 1
    tb.save_stats()
    await tb._broadcast_to(cohort, tb.get_discount_promo_broadcast_text(), tb.get_discount_promo_broadcast_keyboard())
    await tb.safe_edit_text(
        callback.message,
        f"✅ Рассылка со скидкой отправлена (попытка охватить {len(cohort)} пользователей).",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_stats")
async def cb_admin_stats(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    total_referrals = sum(len(v) for v in tb.stats["referrals"].values())
    exhausted_free_uses = len(tb.get_exhausted_users())
    below_threshold_count = sum(
        1 for uid in tb.stats["total_users"] if tb.get_referral_count(uid) < tb.REFERRAL_FULL_ACCESS_THRESHOLD
    )
    referral_free_access_count = tb.get_referral_free_access_user_count()

    subs = tb.stats["subscriptions"]
    active_by_tier = {tier_id: 0 for tier_id in tb.SUBSCRIPTION_TIERS}
    active_total = 0
    sub_revenue_stars = 0
    sub_revenue_rubles = 0
    for uid_str, sub in subs.items():
        method = sub.get("method")
        price = sub.get("price", 0)
        if method == "stars":
            sub_revenue_stars += price
        elif method == "rubles":
            sub_revenue_rubles += price
        if tb.has_active_subscription(int(uid_str)):
            active_total += 1
            tier = sub.get("tier")
            if tier in active_by_tier:
                active_by_tier[tier] += 1
    subscription_lines = "\n".join(
        f"  {cfg['emoji']} {cfg['short']}: <b>{active_by_tier[tier_id]}</b>"
        for tier_id, cfg in tb.SUBSCRIPTION_TIERS.items()
    )

    donation_stars_total = tb.stats.get("donations_stars_total", 0)
    donation_stars_count = tb.stats.get("donations_stars_count", 0)
    donation_rubles_total = sum(tb.stats.get("donor_rubles", {}).values())
    donation_rubles_count = len(tb.stats.get("donor_rubles", {}))

    text = (
        f"📊 <b>Статистика бота</b>\n{tb.DIVIDER}\n\n"
        f"👥 Уникальных пользователей: <b>{len(tb.stats['total_users'])}</b>\n"
        f"▶️ Запусков бота: <b>{tb.stats['start_count']}</b>\n"
        f"❓ Вопросов просмотрено: <b>{sum(tb.stats['question_opened'].values())}</b>\n"
        f"🎲 Случайных билетов открыто: <b>{tb.stats['random_ticket_used']}</b>\n"
        f"🎲 Случайных вопросов открыто: <b>{tb.stats['random_question_used']}</b>\n"
        f"📢 Рассылок отправлено: <b>{tb.stats.get('broadcast_count', 0)}</b>\n"
        f"🔗 Всего рефералов: <b>{total_referrals}</b>\n"
        f"📉 Меньше {tb.REFERRAL_FULL_ACCESS_THRESHOLD} рефералов: <b>{below_threshold_count}</b>\n"
        f"🎁 Доступ по {tb.REFERRAL_FULL_ACCESS_THRESHOLD} рефералам в этом месяце: <b>{referral_free_access_count}</b>\n"
        f"🔓 Ручных доступов выдано: <b>{len(tb.stats['manual_access_granted'])}</b>\n"
        f"🦴 Демо-доступов к Анатомии выдано: <b>{len(tb.stats['manual_anatomy_demo_granted'])}</b>\n"
        f"🚫 Исчерпали бесплатные заходы без рефералов: <b>{exhausted_free_uses}</b>\n"
        f"🪪 Известно username: <b>{len(tb.stats['usernames'])}</b>\n"
        f"\n💎 <b>Подписки</b>\n"
        f"Всего куплено: <b>{len(subs)}</b>, активных сейчас: <b>{active_total}</b>\n"
        f"{subscription_lines}\n"
        f"\n💰 <b>Платежи</b>\n"
        f"⭐ Донаты звёздами: <b>{donation_stars_total}</b> ({donation_stars_count} платежей)\n"
        f"💵 Донаты рублями: <b>{donation_rubles_total}</b>₽ ({donation_rubles_count} чел.)\n"
        f"⭐ Подписки звёздами: <b>{sub_revenue_stars}</b>\n"
        f"💵 Подписки рублями: <b>{sub_revenue_rubles}</b>₽\n"
        f"{tb.get_ai_cost_stats_block()}\n"
        f"🗄 AI-кэш: <b>{len(tb.stats['ai_answer_cache'])}</b> записей, "
        f"на модерации: <b>{tb.get_pending_ai_cache_count()}</b>"
    )
    breaker_tripped = tb.ai_circuit_breaker_tripped()
    if breaker_tripped:
        windows = tb.stats["ai_cost_windows"]
        text += (
            f"\n\n🚨 <b>AI-автовыключатель сработал</b> — AI отключён для всех пользователей.\n"
            f"За час: ${windows['hour_cost_usd']:.2f} (лимит ${tb.AI_COST_HOUR_LIMIT_USD:.2f}), "
            f"за сутки: ${windows['day_cost_usd']:.2f} (лимит ${tb.AI_COST_DAY_LIMIT_USD:.2f})"
        )
    await tb.safe_edit_text(
        callback.message, text, parse_mode="HTML",
        reply_markup=get_admin_stats_keyboard(breaker_tripped),
    )

_MONTH_NAMES_RU = [
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
]

def _format_month_header(month_key: str) -> str:
    year, month = month_key.split("-")
    return f"{_MONTH_NAMES_RU[int(month) - 1]} {year}"

def get_admin_monthly_payments_text() -> str:
    monthly = tb.get_monthly_payment_stats()
    lines = [f"📅 <b>Статистика оплат по месяцам</b>\n{tb.DIVIDER}"]
    if not monthly:
        lines.append("\nПока нет ни одной подтверждённой оплаты.")
        return "\n".join(lines)
    for month_key, bucket in monthly.items():
        approx_note = " ⚠️ приблизительно" if bucket["source"] == "snapshot" else ""
        lines.append(f"\n<b>{_format_month_header(month_key)}</b>{approx_note}")
        lines.append(f"💵 Подтверждённые подписки рублями: <b>{bucket['rubles_total']}</b>₽")
        lines.append(f"⭐ Подписки звёздами: <b>{bucket['stars_total']}</b>")
        tier_counts = bucket["tier_counts"]
        # Текущие тарифы витрины показываем всегда, даже с нулём (как в примере тарифного задания);
        # тарифы, снятые с продажи, добавляем только если в этом месяце по ним реально была покупка
        # (иначе список рос бы на 20 строк в каждом месяце, включая будущие).
        shown_tier_ids = set(tb.ACTIVE_SUBSCRIPTION_TIERS) | set(tier_counts)
        for tier_id in sorted(shown_tier_ids):
            cfg = tb.SUBSCRIPTION_TIERS[tier_id]
            count = tier_counts.get(tier_id, 0)
            lines.append(f"  {cfg['emoji']} {cfg['short']}: <b>{count}</b>")
    lines.append(
        f"\n{tb.DIVIDER}\n⚠️ Приблизительно — месяцы до появления журнала покупок: "
        "учтена только последняя известная на сегодня подписка каждого пользователя за тот "
        "месяц (более ранняя покупка, перекрытая апгрейдом/новой покупкой, не учитывается). "
        "Все месяцы без пометки посчитаны точно по полному журналу покупок."
    )
    return "\n".join(lines)

@router.callback_query(F.data == "admin_monthly_payments")
async def cb_admin_monthly_payments(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    await tb.safe_edit_text(
        callback.message,
        get_admin_monthly_payments_text(),
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard(),
    )

@router.callback_query(F.data == "admin_ai_breaker_reset")
async def cb_admin_ai_breaker_reset(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    tb.reset_ai_circuit_breaker()
    await callback.answer("AI-автовыключатель сброшен, AI снова доступен всем.", show_alert=True)
    await cb_admin_stats(callback)

_AI_CACHE_CONFIDENCE_LABEL = {"escalate": "🔴 высокий риск ошибки", "verify": "🟡 стоит проверить внимательнее", "serve": "🟢 без замечаний"}

def get_ai_cache_queue_pages(entry: dict) -> list[str]:
    subject = entry.get("subject") or "не определён"
    action = entry.get("confidence_action", "serve")
    confidence = _AI_CACHE_CONFIDENCE_LABEL.get(action, action)
    reasons = entry.get("confidence_reasons") or []
    body = (f"На очереди: {tb.get_pending_ai_cache_count()}\nПредмет: {subject}\n"
            f"Автопроверка: {confidence}\n" + "\n".join(f"  • {reason}" for reason in reasons)
            + f"\n\n❓ Вопрос:\n{entry['question_preview']}\n\n💬 Сгенерированный ответ:\n{entry['answer']}"
            + "\n\nОдобрить — сохранить ответ для повторных вопросов. Отклонить — при следующем вопросе будет создан новый ответ.")
    return escaped_text_pages(body)


def get_ai_cache_queue_text(fingerprint: str, entry: dict, page: int = 0) -> str:
    pages = get_ai_cache_queue_pages(entry)
    page = min(max(page, 0), len(pages) - 1)
    return (f"🤖 <b>Модерация AI-кэша</b>\n{tb.DIVIDER}\n"
            f"Страница {page + 1}/{len(pages)}\n\n{pages[page]}")


def get_ai_cache_queue_keyboard(fingerprint: str, page: int = 0, page_count: int = 1):
    builder = InlineKeyboardBuilder()
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"admin_ai_cache_page:{fingerprint}:{page - 1}"))
    if page + 1 < page_count:
        nav.append(InlineKeyboardButton(text="Далее ➡️", callback_data=f"admin_ai_cache_page:{fingerprint}:{page + 1}"))
    if nav:
        builder.row(*nav)
    builder.row(InlineKeyboardButton(text="✅ Одобрить", callback_data=f"admin_ai_cache_approve:{fingerprint}"),
                InlineKeyboardButton(style="danger", text="❌ Отклонить", callback_data=f"admin_ai_cache_reject:{fingerprint}"))
    builder.row(InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin_panel"))
    return builder.as_markup()


async def render_ai_cache_entry(callback: CallbackQuery, fingerprint: str, entry: dict, page: int = 0):
    count = len(get_ai_cache_queue_pages(entry))
    page = min(max(page, 0), count - 1)
    await tb.safe_edit_text(callback.message, get_ai_cache_queue_text(fingerprint, entry, page),
                            parse_mode="HTML", reply_markup=get_ai_cache_queue_keyboard(fingerprint, page, count))


@router.callback_query(F.data == "admin_ai_cache_queue")
async def cb_admin_ai_cache_queue(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    fingerprint, entry = tb.get_next_pending_ai_cache_entry()
    if fingerprint is None:
        await tb.safe_edit_text(callback.message,
            f"🤖 <b>Модерация AI-кэша</b>\n{tb.DIVIDER}\n\nОчередь пуста — все сгенерированные ответы уже промодерированы.",
            parse_mode="HTML", reply_markup=get_admin_back_keyboard())
        return
    await render_ai_cache_entry(callback, fingerprint, entry)


@router.callback_query(F.data.startswith("admin_ai_cache_page:"))
async def cb_admin_ai_cache_page(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer("Страница не найдена", show_alert=True)
        return
    try:
        page = int(parts[2])
    except ValueError:
        await callback.answer("Страница не найдена", show_alert=True)
        return
    entry = tb.stats.get("ai_answer_cache", {}).get(parts[1])
    if not entry or entry.get("status") != "pending":
        await callback.answer("Запись уже обработана. Открой очередь заново.", show_alert=True)
        return
    await callback.answer()
    await render_ai_cache_entry(callback, parts[1], entry, page)

@router.callback_query(F.data.startswith("admin_ai_cache_approve:"))
async def cb_admin_ai_cache_approve(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    fingerprint = callback.data.split(":", 1)[1]
    tb.moderate_ai_cache_entry(fingerprint, approve=True)
    await callback.answer("Одобрено — теперь отдаётся из кэша")
    await cb_admin_ai_cache_queue(callback)

@router.callback_query(F.data.startswith("admin_ai_cache_reject:"))
async def cb_admin_ai_cache_reject(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    fingerprint = callback.data.split(":", 1)[1]
    tb.moderate_ai_cache_entry(fingerprint, approve=False)
    await callback.answer("Отклонено")
    await cb_admin_ai_cache_queue(callback)

_AI_ERROR_LOG_STATUS_ICON = {"failed": "❌", "refused": "🚫"}
_AI_ERROR_LOG_STATUS_LABEL = {"failed": "сбой (сеть/API)", "refused": "отказ (контент-фильтр)"}
AI_ERROR_LOG_MSG_BUDGET = 3800  # запас от лимита Telegram в 4096 симв. — AI_ERROR_LOG_MAX (30)
# записей с error до 200 симв. каждая теоретически превышают лимит, поэтому режем по бюджету,
# а не просто выводим все — тот же принцип, что у ANATOMY_LATIN_LEADERBOARD_MSG_LIMIT.

def get_ai_error_log_text() -> str:
    """Последние сбои/отказы AI-провайдеров (stats["ai_error_log"], кольцевой буфер —
    см. record_ai_attempts_cost в telegram_bot.py) — до этого единственный способ узнать, что
    провайдер недоступен, были server-логи, которые админ не может открыть прямо из бота."""
    log = tb.stats.get("ai_error_log", [])
    header = f"🩺 <b>Ошибки AI-провайдеров</b>\n{tb.DIVIDER}\n\n"
    if not log:
        return header + "Пока ни одного сбоя или отказа не зафиксировано."
    lines = [header.rstrip(), f"Последние {len(log)} (хранится до {tb.AI_ERROR_LOG_MAX}), новые сверху:\n"]
    shown = 0
    running_len = sum(len(x) for x in lines)
    for entry in reversed(log):
        ts_str = tb.datetime.fromtimestamp(entry["ts"], tb.APP_TIMEZONE).strftime("%d.%m %H:%M")
        icon = _AI_ERROR_LOG_STATUS_ICON.get(entry["status"], "•")
        label = _AI_ERROR_LOG_STATUS_LABEL.get(entry["status"], entry["status"])
        provider = tb.html.escape(str(entry.get("provider", "?")))
        error = tb.html.escape(entry.get("error") or "—")
        block = f"{icon} {ts_str} · <b>{provider}</b> · {label}\n   {error}"
        if running_len + len(block) > AI_ERROR_LOG_MSG_BUDGET:
            break
        lines.append(block)
        running_len += len(block)
        shown += 1
    if shown < len(log):
        lines.append(f"\n… показаны только {shown} новейших из {len(log)}, остальные обрезаны по месту.")
    return "\n".join(lines)

def get_ai_error_log_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="🔄 Обновить", callback_data="admin_ai_error_log")
    builder.button(text="🔙 В админ-панель", callback_data="admin_panel")
    builder.adjust(1)
    return builder.as_markup()

@router.callback_query(F.data == "admin_ai_error_log")
async def cb_admin_ai_error_log(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    await tb.safe_edit_text(
        callback.message,
        get_ai_error_log_text(),
        parse_mode="HTML",
        reply_markup=get_ai_error_log_keyboard()
    )

@router.callback_query(F.data == "admin_export_stats")
async def cb_admin_export_stats(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    from web_api.subscriptions import _persist
    try:
        await _persist(tb)
    except Exception:
        await callback.message.answer("Не удалось подтвердить запись статистики. Попробуй выгрузку позже; данные не сброшены.")
        return
    if not os.path.exists(tb.STATS_FILE):
        await callback.message.answer("Файл stats.json ещё не создан.")
        return
    await callback.message.answer_document(
        FSInputFile(tb.STATS_FILE),
        caption=f"📥 Текущий stats.json (снимок на момент запроса, только чтение — сама выгрузка ничего не меняет).\n\n@{tb.BOT_USERNAME}"
    )

@router.callback_query(F.data.startswith("admin_userlist:"))
async def cb_admin_userlist(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    page = int(callback.data.split(":")[1])
    text, kb = get_admin_userlist_page(page)
    await tb.safe_edit_text(callback.message, text, parse_mode="HTML", reply_markup=kb)

def _private_account_admin(admin_id, message):
    chat = getattr(message, "chat", None)
    return tb.is_admin(admin_id) and chat is not None and chat.type == "private" and chat.id == admin_id


@router.callback_query(F.data == "admin_account_blocks")
async def cb_admin_account_blocks(callback: CallbackQuery):
    if not _private_account_admin(callback.from_user.id, callback.message):
        await callback.answer()
        return
    tb.ADMIN_PENDING.pop(callback.from_user.id, None)
    await callback.answer()
    builder = InlineKeyboardBuilder()
    builder.button(text="⛔ Заблокировать", callback_data="admin_account_block")
    builder.button(text="🔓 Разблокировать", callback_data="admin_account_unblock")
    builder.button(text="🔙 В админ-панель", callback_data="admin_panel")
    await tb.safe_edit_text(
        callback.message, "<b>Блокировки пользователей</b>\n\n"
        "Блокировка закрывает доступ к боту и Mini App. Подписка и прогресс сохраняются.",
        parse_mode="HTML", reply_markup=builder.adjust(1).as_markup(),
    )


@router.callback_query(F.data.in_({"admin_account_block", "admin_account_unblock"}))
async def cb_admin_account_block_prompt(callback: CallbackQuery):
    admin_id = callback.from_user.id
    if not _private_account_admin(admin_id, callback.message):
        await callback.answer()
        return
    blocked = callback.data == "admin_account_block"
    tb.ADMIN_PENDING[admin_id] = {"action": "account_block" if blocked else "account_unblock"}
    await callback.answer()
    action = "Заблокировать" if blocked else "Разблокировать"
    await tb.safe_edit_text(
        callback.message, f"<b>{action} пользователя</b>\n\nПришли @username или числовой Telegram ID.",
        parse_mode="HTML", reply_markup=get_admin_back_keyboard(),
    )


async def prepare_account_block(message: Message, pending: dict):
    from aiogram.exceptions import TelegramAPIError
    from secrets import token_hex

    admin_id = message.from_user.id
    if not _private_account_admin(admin_id, message):
        return
    identifier = message.text.strip()
    username = None
    if identifier.isascii() and identifier.isdecimal() and len(identifier) <= 16:
        target_id = int(identifier)
        if not 0 < target_id < 2**52:
            await message.answer("Пришли корректный числовой Telegram ID.")
            return
        username = tb.stats["user_username"].get(str(target_id))
    else:
        username, target_id = resolve_user_by_username(identifier)
        if not target_id:
            await message.answer("Пользователь не найден по username. Попробуй его числовой Telegram ID.")
            return
        try:
            chat = await tb.bot.get_chat(target_id)
        except TelegramAPIError:
            chat = None
        if chat is None or chat.id != target_id or (chat.username or "").lower() != username:
            await message.answer("Telegram не подтвердил этот username. Введи числовой Telegram ID.")
            return
    if tb.ADMIN_PENDING.get(admin_id) is not pending or not _private_account_admin(admin_id, message):
        return
    if tb.is_admin(target_id):
        await message.answer("Администраторы защищены от блокировки.")
        return
    blocked = pending["action"] == "account_block"
    target = format_admin_target_label(username, target_id)
    if is_blocked(tb.stats, target_id) == blocked:
        state = "уже заблокирован" if blocked else "не заблокирован"
        await message.answer(f"{target} {state}.", reply_markup=get_admin_back_keyboard())
        return
    nonce = token_hex(8)
    tb.ADMIN_PENDING[admin_id] = {
        "action": "account_block_confirm", "target_id": target_id, "blocked": blocked, "nonce": nonce,
    }
    action = "Заблокировать" if blocked else "Разблокировать"
    builder = InlineKeyboardBuilder()
    builder.button(text=action, callback_data=f"admin_account_confirm:{nonce}")
    builder.button(text="Отмена", callback_data="admin_account_blocks")
    await message.answer(f"{action} {target}?", reply_markup=builder.adjust(1).as_markup())


@router.callback_query(F.data.startswith("admin_account_confirm:"))
async def cb_admin_account_confirm(callback: CallbackQuery):
    admin_id = callback.from_user.id
    if not _private_account_admin(admin_id, callback.message):
        await callback.answer()
        return
    pending = tb.ADMIN_PENDING.get(admin_id, {})
    if pending.get("action") != "account_block_confirm" or pending["nonce"] != callback.data.split(":", 1)[1]:
        await callback.answer("Подтверждение устарело.", show_alert=True)
        return
    tb.ADMIN_PENDING.pop(admin_id, None)
    target_id = pending["target_id"]
    blocked = pending["blocked"]
    try:
        changed = await update_block(tb, admin_id, target_id, blocked)
    except PermissionError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    except OSError:
        tb.logger.exception("Не удалось сохранить блокировку аккаунта")
        await callback.answer("Не удалось сохранить изменение. Попробуй ещё раз.", show_alert=True)
        return
    await callback.answer()
    state = "заблокирован" if blocked else "разблокирован"
    status = state if changed else f"уже {state}"
    await tb.safe_edit_text(
        callback.message, f"Пользователь ID {target_id} {status}.", reply_markup=get_admin_back_keyboard(),
    )


@router.callback_query(F.data == "admin_grant_prompt")
async def cb_admin_grant_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "grant"}
    await tb.safe_edit_text(
        callback.message,
        "🔓 <b>Выдать доступ</b>\n\nОтправь username пользователя (с @ или без, например <code>@ivanov</code>) "
        "или его числовой ID",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_revoke_prompt")
async def cb_admin_revoke_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "revoke"}
    await tb.safe_edit_text(
        callback.message,
        "🚫 <b>Отозвать ручной доступ</b>\n\nОтправь username пользователя (с @ или без) или его числовой ID",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_grant_anatomy_demo_prompt")
async def cb_admin_grant_anatomy_demo_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "grant_anatomy_demo"}
    await tb.safe_edit_text(
        callback.message,
        "🦴 <b>Дать демо-доступ к Анатомии</b>\n\nОтправь username пользователя (с @ или без, например <code>@ivanov</code>) "
        "или его числовой ID",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_revoke_anatomy_demo_prompt")
async def cb_admin_revoke_anatomy_demo_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "revoke_anatomy_demo"}
    await tb.safe_edit_text(
        callback.message,
        "🦴🚫 <b>Забрать демо-доступ к Анатомии</b>\n\nОтправь username пользователя (с @ или без) или его числовой ID",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_grant_assistant_prompt")
async def cb_admin_grant_assistant_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "grant_assistant_admin"}
    await tb.safe_edit_text(
        callback.message,
        "🧑‍💼 <b>Назначить помощника админа</b>\n\n"
        "Помощник получит доступ ко всем разделам бота, ограниченную статистику и сможет "
        "писать пользователям — но только с твоего подтверждения на каждое сообщение. "
        "Полных прав админ-панели (выдача доступа, рассылки, подписки) у него не будет.\n\n"
        "Отправь username пользователя (с @ или без, например <code>@ivanov</code>) или его числовой ID",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_revoke_assistant_prompt")
async def cb_admin_revoke_assistant_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "revoke_assistant_admin"}
    await tb.safe_edit_text(
        callback.message,
        "🧑‍💼🚫 <b>Снять помощника админа</b>\n\nОтправь username пользователя (с @ или без) или его числовой ID",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_grant_payment_admin_prompt")
async def cb_admin_grant_payment_admin_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "grant_payment_admin"}
    await tb.safe_edit_text(
        callback.message,
        "💳 <b>Назначить админа платежей</b>\n\n"
        "Админ платежей сможет подтверждать рублёвые заявки на оплату (те же one-tap кнопки, что "
        "приходят тебе) и рассылать анонсы из подраздела «Анонсы». Остальных прав полной "
        "админ-панели (выдача/отзыв доступа, выдача подписок, статистика) у него не будет — это "
        "отдельная от «помощника» роль.\n\n"
        "Отправь username пользователя (с @ или без, например <code>@ivanov</code>) или его числовой ID",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_revoke_payment_admin_prompt")
async def cb_admin_revoke_payment_admin_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "revoke_payment_admin"}
    await tb.safe_edit_text(
        callback.message,
        "💳🚫 <b>Снять админа платежей</b>\n\nОтправь username пользователя (с @ или без) или его числовой ID",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_dm_prompt")
async def cb_admin_dm_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "dm_username"}
    await tb.safe_edit_text(
        callback.message,
        "✉️ <b>Личное сообщение</b>\n\nОтправь username пользователя (с @ или без) или его числовой ID "
        "— например, из «👥 Список пользователей»",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_donation_prompt")
async def cb_admin_donation_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "record_donation_username"}
    await tb.safe_edit_text(
        callback.message,
        "💰 <b>Записать пожертвование рублями</b>\n\n"
        "Переводы в рублях идут напрямую в чат с @vmeda_helper, бот их не видит — "
        "запиши сюда вручную, чтобы человек попал в рейтинг донатеров.\n\n"
        "Отправь username пользователя (с @ или без) или его числовой ID",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_subscription_prompt")
async def cb_admin_subscription_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "record_subscription_username"}
    await tb.safe_edit_text(
        callback.message,
        "💎 <b>Выдать подписку</b>\n\n"
        "Для оплат рублями (перевод в чате с @vmeda_helper) подписку нужно включить вручную "
        "после подтверждения оплаты.\n\n"
        "Отправь username пользователя (с @ или без) или его числовой ID",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

BULK_SUBSCRIPTION_MAX_TARGETS = 100  # safety cap against an accidental paste of a whole user list

@router.callback_query(F.data == "admin_bulk_subscription_prompt")
async def cb_admin_bulk_subscription_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "record_bulk_subscription_usernames"}
    await tb.safe_edit_text(
        callback.message,
        "💎👥 <b>Выдать подписку нескольким сразу</b>\n\n"
        "Пришли список пользователей — по одному @username или ID на строку (можно и через "
        "запятую или пробел). Например, для победителей розыгрыша — просто вставь список.\n\n"
        f"До {BULK_SUBSCRIPTION_MAX_TARGETS} человек за раз. Тарифы с обязательным выбором "
        "предмета (например «7 дней, 1 предмет») здесь недоступны — для них используй одиночную "
        "выдачу («💎 Выдать подписку по username/ID»), там выбор предмета не задан заранее.",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_announce_support_confirm")
async def cb_admin_announce_support_confirm(callback: CallbackQuery):
    from services.admin_broadcast import preview_text_preset

    await preview_text_preset(tb, callback, tb.get_support_announcement_text, tb.get_support_announcement_keyboard)


@router.callback_query(F.data == "admin_announce_subscription_confirm")
async def cb_admin_announce_subscription_confirm(callback: CallbackQuery):
    from services.admin_broadcast import preview_text_preset

    await preview_text_preset(tb, callback, tb.get_subscription_announcement_text, tb.get_subscription_announcement_keyboard)


@router.callback_query(F.data == "admin_announce_anatomy_confirm")
async def cb_admin_announce_anatomy_confirm(callback: CallbackQuery):
    from services.admin_broadcast import preview_text_preset

    await preview_text_preset(tb, callback, tb.get_anatomy_announcement_text, tb.get_anatomy_announcement_keyboard)


@router.callback_query(F.data == "admin_announce_ai_confirm")
async def cb_admin_announce_ai_confirm(callback: CallbackQuery):
    from services.admin_broadcast import preview_text_preset

    if (tb.is_admin(callback.from_user.id) or tb.is_payment_admin(callback.from_user.id)) and not tb.ai_provider_available():
        await callback.answer("AI сейчас не настроен.", show_alert=True)
        return

    await preview_text_preset(tb, callback, tb.get_ai_announcement_text, tb.get_ai_announcement_keyboard)


@router.callback_query(F.data == "admin_announce_anatomy_exam_confirm")
async def cb_admin_announce_anatomy_exam_confirm(callback: CallbackQuery):
    from services.admin_broadcast import preview_text_preset

    await preview_text_preset(tb, callback, tb.get_anatomy_exam_announcement_text, tb.get_anatomy_exam_announcement_keyboard)


@router.callback_query(F.data == "admin_announce_anatomy_latin_confirm")
async def cb_admin_announce_anatomy_latin_confirm(callback: CallbackQuery):
    from services.admin_broadcast import preview_text_preset

    await preview_text_preset(tb, callback, tb.get_anatomy_latin_announcement_text, tb.get_anatomy_latin_announcement_keyboard)

@router.callback_query(F.data == "admin_channel_post_prompt")
async def cb_admin_channel_post_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "channel_post_text"}
    await tb.safe_edit_text(
        callback.message,
        f"📤 <b>Пост в канал {tb.CHANNEL_ID}</b>\n{tb.DIVIDER}\n\n"
        "Пришли текст поста (можно с форматированием Telegram — жирный, курсив, ссылки и т.д. "
        "— просто выдели текст и примени стиль перед отправкой).",
        parse_mode="HTML",
        reply_markup=get_admin_back_keyboard()
    )

@router.callback_query(F.data == "admin_channel_post_go")
async def cb_admin_channel_post_go(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    pending = tb.ADMIN_CHANNEL_POST_PREVIEW.pop(callback.from_user.id, None)
    if not pending:
        await callback.answer("Черновик не найден, начни заново.", show_alert=True)
        return
    try:
        await tb.bot.send_message(
            tb.CHANNEL_ID,
            pending["text"],
            parse_mode="HTML",
            reply_markup=build_channel_post_keyboard(pending["buttons"]),
        )
        await callback.answer("✅ Опубликовано!", show_alert=True)
        await tb.safe_edit_text(
            callback.message,
            f"✅ Пост опубликован в {tb.CHANNEL_ID}.",
            parse_mode="HTML",
            reply_markup=get_admin_back_keyboard()
        )
    except Exception:
        tb.logger.exception("Не удалось опубликовать пост в канал %s", tb.CHANNEL_ID)
        await callback.answer()
        await tb.safe_edit_text(
            callback.message,
            "⚠️ <b>Не удалось опубликовать пост.</b>\n\n"
            f"Скорее всего, бот не администратор канала {tb.CHANNEL_ID} или у него нет права "
            "«Публиковать сообщения». Добавь бота в администраторы канала с этим правом и попробуй снова.",
            parse_mode="HTML",
            reply_markup=get_admin_back_keyboard()
        )

@router.callback_query(F.data == "admin_channel_post_cancel")
async def cb_admin_channel_post_cancel(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    tb.ADMIN_CHANNEL_POST_PREVIEW.pop(callback.from_user.id, None)
    await callback.answer("Отменено")
    await tb.safe_edit_text(callback.message, "❌ Публикация отменена.", parse_mode="HTML", reply_markup=get_admin_back_keyboard())


# ==================== ПОМОЩНИК АДМИНИСТРАТОРА ====================

def get_assistant_admin_menu_text() -> str:
    return (
        f"🧑‍💼 <b>Панель помощника</b>\n{tb.DIVIDER}\n\n"
        "Тебе доступна статистика бота и возможность написать пользователю — сообщение "
        "уйдёт только после подтверждения главным админом.\n\nВыбери действие:"
    )

def get_assistant_admin_menu_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="📊 Статистика", callback_data="assistant_stats")
    builder.button(text="✉️ Написать пользователю", callback_data="assistant_dm_prompt")
    builder.adjust(1)
    return builder.as_markup()

def get_assistant_back_keyboard():
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔙 Назад", callback_data="assistant_panel"))
    return builder.as_markup()

def get_assistant_stats_text() -> str:
    """Та же арифметика, что и в cb_admin_stats, но выводится ровно урезанное подмножество
    строк — без разделов «Подписки»/«Платежи» и без остальной админ-панели."""
    total_referrals = sum(len(v) for v in tb.stats["referrals"].values())
    exhausted_free_uses = len(tb.get_exhausted_users())
    below_threshold_count = sum(
        1 for uid in tb.stats["total_users"] if tb.get_referral_count(uid) < tb.REFERRAL_FULL_ACCESS_THRESHOLD
    )
    referral_free_access_count = tb.get_referral_free_access_user_count()
    return (
        f"📊 <b>Статистика бота</b>\n{tb.DIVIDER}\n\n"
        f"👥 Уникальных пользователей: <b>{len(tb.stats['total_users'])}</b>\n"
        f"▶️ Запусков бота: <b>{tb.stats['start_count']}</b>\n"
        f"❓ Вопросов просмотрено: <b>{sum(tb.stats['question_opened'].values())}</b>\n"
        f"🎲 Случайных билетов открыто: <b>{tb.stats['random_ticket_used']}</b>\n"
        f"🎲 Случайных вопросов открыто: <b>{tb.stats['random_question_used']}</b>\n"
        f"📢 Рассылок отправлено: <b>{tb.stats.get('broadcast_count', 0)}</b>\n"
        f"🔗 Всего рефералов: <b>{total_referrals}</b>\n"
        f"📉 Меньше {tb.REFERRAL_FULL_ACCESS_THRESHOLD} рефералов: <b>{below_threshold_count}</b>\n"
        f"🎁 Доступ по {tb.REFERRAL_FULL_ACCESS_THRESHOLD} рефералам в этом месяце: <b>{referral_free_access_count}</b>\n"
        f"🔓 Ручных доступов выдано: <b>{len(tb.stats['manual_access_granted'])}</b>\n"
        f"🦴 Демо-доступов к Анатомии выдано: <b>{len(tb.stats['manual_anatomy_demo_granted'])}</b>\n"
        f"🚫 Исчерпали бесплатные заходы без рефералов: <b>{exhausted_free_uses}</b>\n"
        f"🪪 Известно username: <b>{len(tb.stats['usernames'])}</b>"
    )

@router.callback_query(F.data == "assistant_panel")
async def cb_assistant_panel(callback: CallbackQuery):
    if not tb.is_assistant_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ASSISTANT_PENDING.pop(callback.from_user.id, None)
    await tb.safe_edit_text(
        callback.message,
        get_assistant_admin_menu_text(),
        parse_mode="HTML",
        reply_markup=get_assistant_admin_menu_keyboard()
    )

@router.callback_query(F.data == "assistant_stats")
async def cb_assistant_stats(callback: CallbackQuery):
    if not tb.is_assistant_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    await tb.safe_edit_text(
        callback.message,
        get_assistant_stats_text(),
        parse_mode="HTML",
        reply_markup=get_assistant_back_keyboard()
    )

@router.callback_query(F.data == "assistant_dm_prompt")
async def cb_assistant_dm_prompt(callback: CallbackQuery):
    if not tb.is_assistant_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    tb.ASSISTANT_PENDING[callback.from_user.id] = {"action": "dm_username"}
    await tb.safe_edit_text(
        callback.message,
        "✉️ <b>Личное сообщение</b>\n\nОтправь username пользователя (с @ или без) или его "
        "числовой ID. Сообщение будет отправлено только после подтверждения главным админом.",
        parse_mode="HTML",
        reply_markup=get_assistant_back_keyboard()
    )


@router.callback_query(F.data.startswith("assistant_dm_approve:"))
async def cb_assistant_dm_approve(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    req_id = callback.data.split(":", 1)[1]
    req = tb.ASSISTANT_DM_REQUESTS.pop(req_id, None)
    if req is None:
        await callback.answer("Заявка уже обработана (скорее всего, другим админом)", show_alert=True)
        return
    await callback.answer("Подтверждено ✅", show_alert=True)
    try:
        await tb.bot.send_message(
            req["target_id"],
            f"✉️ <b>Личное сообщение от администрации</b>\n{tb.DIVIDER}\n\n{req['text_html']}",
            parse_mode="HTML"
        )
        await tb.safe_edit_text(
            callback.message,
            f"✅ Отправлено {req['target_label']} (от помощника {req['assistant_label']}).",
            parse_mode="HTML"
        )
    except Exception:
        tb.logger.exception("Не удалось отправить согласованное сообщение помощника пользователю %s", req["target_id"])
        await tb.safe_edit_text(
            callback.message,
            f"⚠️ Не удалось отправить сообщение {req['target_label']} — возможно, он заблокировал бота.",
            parse_mode="HTML"
        )
    try:
        await tb.bot.send_message(
            req["assistant_id"],
            f"✅ Твоё сообщение для {req['target_label']} одобрено и отправлено.",
            parse_mode="HTML"
        )
    except Exception:
        tb.logger.exception("Не удалось уведомить помощника %s об одобрении сообщения", req["assistant_id"])

@router.callback_query(F.data.startswith("assistant_dm_reject:"))
async def cb_assistant_dm_reject(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer()
        return
    req_id = callback.data.split(":", 1)[1]
    req = tb.ASSISTANT_DM_REQUESTS.pop(req_id, None)
    if req is None:
        await callback.answer("Заявка уже обработана (скорее всего, другим админом)", show_alert=True)
        return
    await callback.answer("Заявка отклонена", show_alert=True)
    await tb.safe_edit_text(
        callback.message,
        f"❌ Отклонено — сообщение для {req['target_label']} от помощника {req['assistant_label']} не отправлено.",
        parse_mode="HTML"
    )
    try:
        await tb.bot.send_message(
            req["assistant_id"],
            f"❌ Твой запрос на сообщение для {req['target_label']} отклонён администратором.",
            parse_mode="HTML"
        )
    except Exception:
        tb.logger.exception("Не удалось уведомить помощника %s об отклонении сообщения", req["assistant_id"])


# ==================== АДМИН ПЛАТЕЖЕЙ ====================
# Третья, отдельная от помощника роль (см. is_payment_admin в services/access.py) — не расширяет
# помощника, потому что у того уже задокументированный, сознательно урезанный контракт (доступ к
# разделам контента + статистика/модерируемое DM, без прав на платежи/рассылки). Админ платежей
# получает ровно две вещи: (1) one-tap подтверждение рублёвых заявок — это push-механизм, кнопка
# приходит прямо в личку через notify_admins_of_payment_request(), отдельного экрана в панели не
# нужно; (2) доступ к подразделу «Анонсы» (см. get_admin_announcements_keyboard, параметризован
# back_callback'ом именно ради этой роли — у неё нет доступа к полной admin_panel).

def get_payment_admin_menu_text() -> str:
    return (
        f"💳 <b>Панель админа платежей</b>\n{tb.DIVIDER}\n\n"
        "Заявки на оплату рублями приходят тебе личным сообщением с кнопкой подтверждения — "
        "открывать эту панель для этого не нужно. Здесь доступна рассылка анонсов.\n\n"
        "Выбери действие:"
    )

def get_payment_admin_menu_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(
        text=f"🪪 Заявки на бейджики ({len(tb.stats.get('badge_orders', {}))})",
        callback_data="badges:admin:0",
    )
    builder.button(text="📣 Анонсы", callback_data="admin_announcements_menu")
    builder.adjust(1)
    return builder.as_markup()

@router.callback_query(F.data == "payment_admin_panel")
async def cb_payment_admin_panel(callback: CallbackQuery):
    if not tb.is_payment_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()
    await tb.safe_edit_text(
        callback.message,
        get_payment_admin_menu_text(),
        parse_mode="HTML",
        reply_markup=get_payment_admin_menu_keyboard()
    )


def get_codeepay_daily_keyboard(day):
    builder = InlineKeyboardBuilder()
    builder.button(text='← Предыдущий день', callback_data=f'admin_codeepay_day:{day - timedelta(days=1):%Y-%m-%d}')
    builder.button(text='Следующий день →', callback_data=f'admin_codeepay_day:{day + timedelta(days=1):%Y-%m-%d}')
    builder.button(text='📅 Ввести дату', callback_data='admin_codeepay_date_prompt')
    builder.button(text='Сегодня', callback_data='admin_codeepay_day:today')
    builder.button(text='🔙 Админ-панель', callback_data='admin_panel')
    return builder.adjust(2, 2, 1).as_markup()


async def send_codeepay_daily_report(message, day, *, edit=False):
    from services.payments.daily_report import day_bounds, plain_report, report_summary, report_text
    from services.payments.runtime import runtime

    service = runtime(tb)
    if not service:
        await message.answer('Журнал CodeePay сейчас недоступен. Повтори запрос позже.')
        return
    try:
        rows = service.ledger.paid_for_interval(*day_bounds(day))
    except Exception:
        tb.logger.exception('CodeePay daily report read failed')
        await message.answer('Не удалось прочитать журнал CodeePay. Повтори запрос позже.')
        return
    titles = {tier_id: cfg['short'] for tier_id, cfg in tb.SUBSCRIPTION_TIERS.items()}
    body = report_text(day, rows, titles)
    keyboard = get_codeepay_daily_keyboard(day)
    if len(body.encode('utf-16-le')) // 2 > 3800:
        document = BufferedInputFile(plain_report(body).encode('utf-8'), filename=f'codeepay-{day:%Y-%m-%d}.txt')
        caption = f'🏦 <b>CodeePay · {day:%d.%m.%Y}</b>\n{report_summary(day, rows)}\nПолный список — в файле.'
        await message.answer_document(document, caption=caption, parse_mode='HTML', reply_markup=keyboard)
    elif edit:
        await tb.safe_edit_text(message, body, parse_mode='HTML', reply_markup=keyboard)
    else:
        await message.answer(body, parse_mode='HTML', reply_markup=keyboard)


@router.callback_query(F.data.startswith('admin_codeepay_day:'))
async def cb_admin_codeepay_day(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id) or callback.message.chat.type != 'private':
        await callback.answer('Нет доступа', show_alert=True)
        return
    from services.payments.daily_report import parse_report_date

    raw = callback.data.partition(':')[2]
    try:
        day = tb.datetime.now(tb.APP_TIMEZONE).date() if raw == 'today' else parse_report_date(raw)
    except ValueError:
        await callback.answer('Некорректная дата', show_alert=True)
        return
    tb.ADMIN_PENDING.pop(callback.from_user.id, None)
    await callback.answer()
    await send_codeepay_daily_report(callback.message, day, edit=True)


@router.callback_query(F.data == 'admin_codeepay_date_prompt')
async def cb_admin_codeepay_date_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id) or callback.message.chat.type != 'private':
        await callback.answer('Нет доступа', show_alert=True)
        return
    tb.ADMIN_PENDING[callback.from_user.id] = {'action': 'codeepay_daily_date'}
    await callback.answer()
    await callback.message.answer('Пришли дату отчёта, например <b>14.12.2026</b>. Сутки считаются по Москве.',
                                  parse_mode='HTML', reply_markup=get_admin_back_keyboard())


@router.callback_query(F.data.startswith("admin_sbp:"))
async def cb_admin_sbp(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    from services.payments.runtime import runtime
    service = runtime(tb)
    await callback.answer()
    if not service:
        await callback.message.answer("Журнал СБП пока недоступен. Старые платежи и статистика сохранены.")
        return
    try:
        offset = max(0, int(callback.data.split(":")[1]))
    except ValueError:
        return
    labels = {'pending': 'ожидает оплаты', 'confirmed': 'оплачен, выдача доступа', 'applied': 'оплачено, завершено', 'review': 'оплачен, нужна проверка', 'creating': 'создание', 'creation_unknown': 'проверить создание', 'creation_rejected': 'создание отклонено', 'creation_closed': 'создание сверено', 'resolved_keep': 'оплачено, решение согласовано'}
    lines = ['<b>🏦 СБП codeePay</b>', 'Суммы и комиссии подтверждаются API провайдера.']
    for item in service.ledger.summary()[:8]:
        paid = item['state'] in ('applied', 'review', 'confirmed', 'resolved_keep')
        product = 'бейджики' if item.get('kind') == 'badge' else 'подписки'
        lines.append(f"{item['month']} · {product} · {labels.get(item['state'], item['state'])}: {item['count']} сч. · {item['amount_minor']/100:g}₽")
        if paid:
            lines.append(f"Зачислено: {(item['net_minor'] or 0)/100:g}₽ · комиссия: {(item['fee_minor'] or 0)/100:g}₽")
    rows = service.ledger.history(limit=8, offset=offset)
    lines.append('\n<b>Последние счета</b>')
    for row in rows:
        username = '@' + escape(row['username']) if row['username'] else 'без username'
        created = tb.datetime.fromtimestamp(row['created'], tb.APP_TIMEZONE).strftime('%d.%m %H:%M')
        product = f"бейджики · заказ {row['subject']}" if row.get('kind') == 'badge' else f"тариф {row['tier_id']}"
        lines.append(f"\n{created} · {row['amount_minor']/100:g}₽ · {product} · {row['source']}\n{row['user_id']} {username}\n{labels.get(row['state'], row['state'])}\n<code>{row['id']}</code>")
    builder = InlineKeyboardBuilder()
    for row in rows:
        if row['state'] in ('creation_unknown', 'review'):
            builder.button(text=f"🔎 Сверить {row['id'][-8:]}", callback_data=f"sbpa:bind:{row['id']}")
        if row['state'] == 'creation_unknown':
            builder.button(text=f"Нет счёта в кабинете · {row['id'][-8:]}", callback_data=f"sbpa:close_not_created:{row['id']}")
        if row['state'] == 'review':
            builder.button(text=f"Безопасная выдача · {row['id'][-8:]}", callback_data=f"sbpa:apply_review:{row['id']}")
            builder.button(text=f"Сохранить доступ по согласованию · {row['id'][-8:]}", callback_data=f"sbpa:keep_existing:{row['id']}")
    if offset:
        builder.button(text="← Предыдущие", callback_data=f"admin_sbp:{max(0, offset-8)}")
    if len(rows) == 8:
        builder.button(text="Следующие →", callback_data=f"admin_sbp:{offset+8}")
    builder.button(text="🔙 Админ-панель", callback_data="admin_panel")
    builder.adjust(1)
    await tb.safe_edit_text(callback.message, '\n'.join(lines), parse_mode='HTML', reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith('sbpa:'))
async def cb_sbp_resolution_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer('Нет доступа', show_alert=True)
        return
    _, action, order_id = callback.data.split(':', 2)
    if action not in ('bind', 'close_not_created', 'apply_review', 'keep_existing'):
        return
    tb.ADMIN_PENDING[callback.from_user.id] = {'action': 'sbp_resolution', 'resolution_action': action, 'order_id': order_id}
    prompts = {
        'bind': 'Пришли ID счёта из кабинета codeePay и через пробел основание сверки. Сумма и привязка будут проверены через API.',
        'close_not_created': 'Сначала проверь кабинет codeePay: счёт точно не создан. Пришли основание и ссылку/номер проверки. Это разрешит новую оплату, не удаляя старую запись.',
        'apply_review': 'Пришли основание выдачи. Оплата будет повторно проверена; уменьшение действующего доступа или срока запрещено.',
        'keep_existing': 'Пришли основание согласованного с пользователем решения сохранить текущий доступ. Это не возврат денег и не новая выдача подписки.'}
    await callback.answer()
    await callback.message.answer(prompts[action] + '\nОт 10 до 1000 символов. Затем потребуется подтверждение решения.', reply_markup=get_admin_back_keyboard())


@router.callback_query(F.data.startswith('sbpc:'))
async def cb_sbp_resolution_confirm(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer('Нет доступа', show_alert=True)
        return
    pending = tb.ADMIN_PENDING.get(callback.from_user.id, {})
    if pending.get('action') != 'sbp_resolution' or not pending.get('confirmed_input') or callback.data != 'sbpc:' + pending['order_id']:
        await callback.answer('Решение устарело. Открой сверку заново.', show_alert=True)
        return
    from services.payments.runtime import runtime
    from services.payments.contracts import ProviderNotReady, PaymentMismatch
    service = runtime(tb)
    await callback.answer()
    if not service:
        await callback.message.answer('Журнал СБП недоступен. Решение не выполнено.')
        return
    try:
        row = await service.reconcile(pending['order_id'], callback.from_user.id, pending['resolution_action'],
                                      provider_id=pending.get('provider_id'), note=pending['note'])
    except ProviderNotReady:
        await callback.message.answer('codeePay недоступен. Не создавай второй счёт; повтори сверку позже.')
        return
    except PaymentMismatch:
        await callback.message.answer('Сумма или привязка не соответствует счёту. Изменения отклонены.')
        return
    except ValueError as exc:
        await callback.message.answer(str(exc))
        return
    tb.ADMIN_PENDING.pop(callback.from_user.id, None)
    await callback.message.answer(f"Решение записано в журнал. Счёт {row['id']}: {row['state']}. История сохранена.", reply_markup=get_admin_back_keyboard())


@router.callback_query(F.data.in_({"admin_tester_grant", "admin_tester_revoke"}))
async def cb_admin_tester_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    grant = callback.data == "admin_tester_grant"
    tb.ADMIN_PENDING[callback.from_user.id] = {
        "action": "grant_miniapp_tester" if grant else "revoke_miniapp_tester"
    }
    await callback.answer()
    await tb.safe_edit_text(
        callback.message,
        ("🧪 <b>Выдать тестовый доступ miniapp</b>" if grant else
         "🧪 <b>Отозвать тестовый доступ miniapp</b>")
        + "\n\nОтправь @username (или Telegram ID). Пользователь должен сначала нажать /start в боте."
        + "\nТестовый доступ действует до отзыва, открывает все доступные учебные функции miniapp."
        + "\nПодписки, платежи и административные права не изменяются.",
        parse_mode="HTML", reply_markup=get_admin_back_keyboard(),
    )


@router.callback_query((F.data == "admin_tester_list") | F.data.startswith("admin_tester_list:"))
async def cb_admin_tester_list(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    tb.ADMIN_PENDING.pop(callback.from_user.id, None)
    from services.miniapp_testers import has_test_access
    labels = [escape(format_admin_target_label(tb.stats["user_username"].get(uid), int(uid)))
              for uid in tb.stats.get("miniapp_tester_access", {}) if has_test_access(tb, int(uid))]
    await callback.answer()
    # Paginate to keep Telegram's message limit even with large tester cohorts.
    page = int((callback.data or "").partition(":")[2] or "0")
    start = page * 25
    builder = InlineKeyboardBuilder()
    if page > 0:
        builder.button(text="← Назад", callback_data=f"admin_tester_list:{page-1}")
    if start + 25 < len(labels):
        builder.button(text="Далее →", callback_data=f"admin_tester_list:{page+1}")
    builder.button(text="🔙 В админ-панель", callback_data="admin_panel")
    builder.adjust(1)
    text = "🧪 <b>Активные тестировщики miniapp</b>\n\n" + ("\n".join(labels[start:start+25]) or "Нет активных тестировщиков.")
    if labels:
        text += f"\n\nВсего: {len(labels)}. Для отзыва используй @username или ID."
    await tb.safe_edit_text(callback.message, text, parse_mode="HTML", reply_markup=builder.as_markup())


@router.callback_query(F.data == "admin_broadcast_prompt")
async def cb_admin_broadcast_prompt(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    from services import admin_broadcast
    admin_broadcast.drafts.pop(callback.from_user.id, None)
    tb.ADMIN_PENDING[callback.from_user.id] = {"action": "broadcast_content"}
    await callback.message.answer(
        "Пришли текст, фото, видео или альбом с подписью. "
        "В предпросмотре можно добавить кнопки оплаты, пробного доступа и ссылки.\n"
        "Выбери «Всем пользователям» или «Без действующей подписки», затем нажми «Отправить».\n"
        "Для отмены открой /admin."
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_broadcast_go:"))
async def cb_admin_broadcast_go(callback: CallbackQuery):
    from services import admin_broadcast
    await admin_broadcast.confirm(tb, callback)


@router.callback_query(F.data == "admin_broadcast_reports")
async def cb_admin_broadcast_reports(callback: CallbackQuery):
    from services import admin_broadcast
    await admin_broadcast.show_reports(tb, callback)


@router.callback_query(F.data.startswith("admin_broadcast_resume:"))
async def cb_admin_broadcast_resume(callback: CallbackQuery):
    from services import admin_broadcast
    await admin_broadcast.show_reports(tb, callback, resume=True)


@router.callback_query(F.data.startswith("admin_broadcast_cancel:"))
async def cb_admin_broadcast_cancel(callback: CallbackQuery):
    from services import admin_broadcast
    await admin_broadcast.cancel(tb, callback)


@router.callback_query(F.data.startswith("admin_broadcast_edit:"))
async def cb_admin_broadcast_edit(callback: CallbackQuery):
    from services import admin_broadcast
    await admin_broadcast.edit(tb, callback)


@router.callback_query(F.data.in_({
    "admin_announce_support_go", "admin_announce_subscription_go", "admin_announce_anatomy_go",
    "admin_announce_anatomy_exam_go", "admin_announce_anatomy_latin_go", "admin_announce_ai_go",
    "admin_announce_rollcall_go",
}))
async def cb_admin_expired_announcement(callback: CallbackQuery):
    await callback.answer("Этот предпросмотр устарел. Открой анонс заново.", show_alert=True)


_miniapp_promo_lock = asyncio.Lock()


@router.callback_query(F.data == "admin_miniapp_promo")
async def cb_admin_miniapp_promo(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    from services.miniapp_policy import promo_active
    active = promo_active(tb)
    builder = InlineKeyboardBuilder()
    builder.button(text="Выключить промо" if active else "Открыть все разделы всем",
                   callback_data="admin_miniapp_promo_disable" if active else "admin_miniapp_promo_enable")
    builder.button(text="🔙 Админ-панель", callback_data="admin_panel")
    builder.adjust(1)
    await callback.answer()
    await tb.safe_edit_text(callback.message,
        "🎁 <b>Общее промо miniapp</b>\n\nСтатус: " + ("ВКЛЮЧЕНО" if active else "ВЫКЛЮЧЕНО")
        + "\nПромо открывает все доступные учебные разделы miniapp всем пользователям."
        + "\nПосле выключения платные предметы доступны по соответствующей подписке."
        + "\nКнопка входа остаётся у всех. Покупки, сроки подписок и статистика сохраняются."
        + "\nПрава в боте и лимиты AI не изменяются; административные и тестовые права сохраняются.",
        parse_mode="HTML", reply_markup=builder.as_markup())


@router.callback_query(F.data.in_({"admin_miniapp_promo_enable", "admin_miniapp_promo_disable"}))
async def cb_admin_miniapp_promo_set(callback: CallbackQuery):
    if not tb.is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    from services.miniapp_policy import set_promo
    await callback.answer()
    active = callback.data == "admin_miniapp_promo_enable"
    async with _miniapp_promo_lock:
        try:
            await asyncio.shield(asyncio.wrap_future(set_promo(tb, callback.from_user.id, active)))
        except Exception:
            tb.logger.exception("Не подтверждено сохранение общего промо miniapp")
            await callback.message.answer("Не удалось подтвердить сохранение промо. Повтори действие. Подписки и платежи не изменены.", reply_markup=get_admin_back_keyboard())
            return
    await tb.safe_edit_text(callback.message,
        ("🎁 Промо включено: все доступные учебные разделы miniapp открыты всем."
         if active else "Промо выключено: платные предметы доступны по соответствующей подписке.")
        + "\nКнопка miniapp остаётся у всех. Подписки и статистика сохранены.",
        reply_markup=get_admin_menu())



@router.callback_query(F.data == "admin_announce_badges_confirm")
async def cb_admin_announce_badges_confirm(callback: CallbackQuery):
    uid = callback.from_user.id
    if not (tb.is_admin(uid) or tb.is_payment_admin(uid)):
        await callback.answer("Нет доступа", show_alert=True)
        return
    if getattr(getattr(callback.message, 'chat', None), 'type', None) != "private":
        await callback.answer("Открой анонс в личном чате с ботом.", show_alert=True)
        return
    await callback.answer()
    from services.admin_broadcast import preview_preset
    from services.badge_announcement import build_preset
    try:
        draft = build_preset()
    except (OSError, ValueError):
        tb.logger.exception("Badge announcement assets unavailable")
        await callback.message.answer("Фото анонса недоступны. Рассылка не запускалась.")
        return
    await preview_preset(tb, callback.message, draft, uid)
