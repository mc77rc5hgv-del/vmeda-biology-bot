"""Раздел «Гистология» — Router вместо прямой регистрации на глобальном dp (Phase 3 рефакторинга,
см. CLAUDE.md). Импортирует telegram_bot как tb вместо `from telegram_bot import ...`, потому что
сам telegram_bot.py импортирует этот модуль (см. блок "ГИСТОЛОГИЯ" там) — циклическая связь
разрешается тем, что этот импорт стоит в самом конце telegram_bot.py, когда все нужные отсюда
имена (stats, save_stats, safe_edit_text, DIVIDER, REFERRAL_*, TEMP_ACCESS_GRANT_SECONDS,
is_admin_or_assistant, is_section_promo_active, has_subscription_histology_access,
get_referral_count, cheapest_histology_tier, _broadcast, HISTOLOGY, HISTOLOGY_IMAGES_DIR) уже
определены в его модульном пространстве имён — обращения к ним разрешаются во время вызова
хендлера, не во время импорта этого файла."""
import os
import asyncio
import uuid
import random
import time
from html import escape

from aiogram import F, Router
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

import telegram_bot as tb
from services import histology_content, histology_exam
from services.content_access import can_visit, trial_available, trial_expiry
from services.telegram_ui import escaped_text_pages, safe_delete_message

router = Router()


async def _learning_call(function, *args):
    if os.environ.get("BOT_SYNC_MODE") == "owner":
        return await asyncio.to_thread(function, *args)
    return function(*args)


HISTOLOGY_PUBLIC = False  # когда раздел будет готов для всех — переключить на True
HISTOLOGY_PROMO_SECONDS = 24 * 60 * 60

def get_histology_temp_expiry(user_id: int) -> float:
    return trial_expiry(tb, user_id)

def has_histology_temp_access(user_id: int) -> bool:
    return time.time() < get_histology_temp_expiry(user_id)

def histology_permanently_unlocked(user_id: int) -> bool:
    """Проверить доступ по подписке, рефералам или промо без учёта пробного периода."""
    return (
        HISTOLOGY_PUBLIC or tb.is_admin_or_assistant(user_id)
        or tb.is_section_promo_active("histology") or tb.is_section_promo_active("global")
        or tb.has_subscription_histology_access(user_id)
        or tb.get_referral_count_this_month(user_id) >= tb.REFERRAL_FULL_ACCESS_THRESHOLD
    )

def histology_access_ok(user_id: int) -> bool:
    return can_visit(tb, user_id, 'histology')

async def histology_gate_ok(callback: CallbackQuery) -> bool:
    """Проверить доступ до показа контента, в том числе после нажатия старой кнопки."""
    user_id = callback.from_user.id
    if not can_visit(tb, user_id, 'histology'):
        if trial_available(tb, user_id):
            await callback.answer()
        else:
            await callback.answer("Пробный доступ закончился", show_alert=True)
        await tb.safe_edit_text(
            callback.message,
            get_histology_locked_text(user_id),
            parse_mode="HTML",
            reply_markup=get_histology_locked_keyboard(user_id)
        )
        return False

    return True

def get_histology_specimen(diag_key: str, spec_id: str, exam: bool = False):
    bank = histology_content.exam_groups(tb.HISTOLOGY) if exam else tb.HISTOLOGY
    diag = bank.get(diag_key)
    if not diag:
        return None
    for spec in diag["specimens"]:
        if spec["id"] == spec_id:
            return spec
    return None

def get_histology_locked_text(user_id: int) -> str:
    cheapest = tb.cheapest_histology_tier()
    return (
        f"🔬 <b>Гистология</b>\n{tb.DIVIDER}\n\n"
        f"{tb.get_exam_access_title(user_id, 'histology')}\n\n"
        "В разделе есть препараты, учебные схемы, тесты и вопросы по теории. "
        f"Подписка с гистологией — от <b>{cheapest['price_rub']} ₽ / {cheapest['price_stars']} ⭐</b>."
    )

def get_histology_locked_keyboard(user_id: int):
    return tb.get_exam_access_keyboard("back_to_main", user_id=user_id, subject="histology")

async def announce_histology_promo_start() -> None:
    builder = InlineKeyboardBuilder()
    builder.button(text="🔬 Гистология", callback_data="histology_menu")
    text = (
        "🔬🎉 <b>ГИСТОЛОГИЯ ОТКРЫТА ДЛЯ ВСЕХ!</b> 🎉🔬\n"
        f"{tb.DIVIDER}\n\n"
        "На <b>24 часа</b> раздел «Гистология» — все препараты, микрофотографии и разборы — "
        "доступен абсолютно бесплатно, без рефералов и подписки.\n\n"
        f"После этого доступ, как обычно: {tb.REFERRAL_FULL_ACCESS_THRESHOLD} реферала в этом месяце или подписка.\n\n"
        "Успей посмотреть, пока открыто! 🚀"
    )
    await tb._broadcast(text, builder.as_markup())

def _menu(rows, back):
    builder = InlineKeyboardBuilder()
    for label, data in rows:
        builder.button(text=label, callback_data=data, style="primary")
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 Назад", callback_data=back))
    return builder.as_markup()


def get_histology_menu_keyboard():
    return _menu([("Экзамен", "histology_exam"), ("ДИАГНОСТИКИ", "histology_diagnostics")], "back_to_main")


def get_histology_exam_keyboard():
    return _menu([
        ("Препараты", "histology_exam_specimens"),
        ("Тесты", "histology_tests"),
        ("Теоретические вопросы", "histology_theory"),
        ("УГАДАЙ ПРЕПАРАТ", "histology_guess_menu"),
    ], "histology_menu")


def get_histology_catalog_keyboard(exam: bool = False):
    suffix = ":exam" if exam else ""
    bank = histology_content.exam_groups(tb.HISTOLOGY) if exam else tb.HISTOLOGY
    return _menu([
        (diag.get("menu_title", diag["title"]), f"histology_topic:{key}{suffix}")
        for key, diag in bank.items()
    ], "histology_exam" if exam else "histology_menu")


def get_histology_topic_text(diag_key: str, exam: bool = False) -> str:
    bank = histology_content.exam_groups(tb.HISTOLOGY) if exam else tb.HISTOLOGY
    diag = bank[diag_key]
    n = len(diag["specimens"])
    total = diag.get("total_official") if not exam else n
    progress = f"{n}" if not total or n >= total else f"{n} из {total}"
    note = "" if not total or n >= total else "\n\nОстальные препараты добавим по мере поступления презентаций."
    return (
        f"🔬 <b>{diag['title']}</b>\n{tb.DIVIDER}\n\n"
        f"Препаратов доступно: <b>{progress}</b>{note}\n\n"
        "Выбери препарат:"
    )

def get_histology_topic_keyboard(diag_key: str, exam: bool = False):
    suffix = ":exam" if exam else ""
    bank = histology_content.exam_groups(tb.HISTOLOGY) if exam else tb.HISTOLOGY
    diag = bank[diag_key]
    builder = InlineKeyboardBuilder()
    if not exam:
        builder.button(
            text="🎯 Угадай препарат",
            callback_data=f"histology_guess_start:diagnostics:{diag_key}",
            style="primary",
        )
    for spec in diag["specimens"]:
        builder.button(text=f"№{spec['number']}. {spec['title']}", callback_data=f"histology_specimen:{diag_key}:{spec['id']}{suffix}")
    builder.adjust(1)
    builder.row(InlineKeyboardButton(
        text="🔙 К списку", callback_data="histology_exam_specimens" if exam else "histology_diagnostics"
    ))
    return builder.as_markup()

def get_histology_specimen_text(diag_key: str, spec_id: str, exam: bool = False) -> str:
    spec = get_histology_specimen(diag_key, spec_id, exam)
    lines = [f"🔬 <b>№{spec['number']}. {escape(spec['title'])}</b>\n{tb.DIVIDER}\n"]
    if spec.get("stain"):
        lines.append(f"Окраска исходного препарата: {escape(spec['stain'])}")
    if spec.get("magnification"):
        lines.append(f"Увеличение исходного препарата: {escape(str(spec['magnification']))}")
    if spec.get("metadata_note"):
        lines.append(escape(spec["metadata_note"]))
    lines.append("")
    lines.append(escape(spec["protocol"] or "Протокол-описание пока не добавлено."))
    return "\n".join(lines)

def get_histology_specimen_keyboard(diag_key: str, spec_id: str, exam: bool = False):
    suffix = ":exam" if exam else ""
    spec = get_histology_specimen(diag_key, spec_id, exam)
    builder = InlineKeyboardBuilder()
    n_img = len(spec.get("images", []))
    n_exam_photos = len(spec.get("exam_photos", []))
    if n_exam_photos:
        builder.button(
            text=f"🔬 Экзаменационные фото ({n_exam_photos})",
            callback_data=f"histology_img:{diag_key}:{spec_id}:{n_img - n_exam_photos}{suffix}",
        )
    if n_img:
        builder.button(text=f"🖼 Изображения ({n_img})", callback_data=f"histology_img:{diag_key}:{spec_id}:0{suffix}")
    if histology_content.practical_protocol(spec_id, exam=exam):
        builder.button(
            text="📋 Протокол описания",
            callback_data=f"histology_protocol:{diag_key}:{spec_id}{suffix}",
            style="primary",
        )
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 К списку препаратов", callback_data=f"histology_topic:{diag_key}{suffix}"))
    return builder.as_markup()

def get_histology_image_keyboard(diag_key: str, spec_id: str, idx: int, total: int, exam: bool = False):
    suffix = ":exam" if exam else ""
    builder = InlineKeyboardBuilder()
    nav = []
    if idx > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"histology_img:{diag_key}:{spec_id}:{idx-1}{suffix}"))
    if idx < total - 1:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"histology_img:{diag_key}:{spec_id}:{idx+1}{suffix}"))
    if nav:
        builder.row(*nav)
    builder.row(InlineKeyboardButton(text="🔙 К препарату", callback_data=f"histology_specimen:{diag_key}:{spec_id}{suffix}"))
    return builder.as_markup()

def _photo_caption(header: str, note: str, footer: str) -> tuple[str, str]:
    caption = "\n\n".join(part for part in (header, note, footer) if part)
    if len(caption.encode("utf-16-le")) <= 2048:
        return caption, ""
    return f"{header}\n\nПодпись в сообщении ниже.\n\n{footer}", note


async def _send_photo_note(message, note: str):
    if note:
        for page in escaped_text_pages(note):
            await message.answer(page, parse_mode="HTML")


async def render_histology_image(callback: CallbackQuery, diag_key: str, spec_id: str, idx: int,
                                 exam: bool = False):
    spec = get_histology_specimen(diag_key, spec_id, exam)
    images = spec.get("images", [])
    footer = f"{idx + 1}/{len(images)}"
    guide = histology_content.image_guide(spec, idx)
    separate_note = ""
    if exam_caption := guide.get("exam_caption"):
        caption, separate_note = _photo_caption(
            f"🔬 №{spec['number']}. {spec['title']}",
            f"Подпись к экзаменационному фото:\n{exam_caption}",
            footer,
        )
    else:
        caption = f"🔬 №{spec['number']}. {histology_content.image_caption(spec, idx)}\n\n{footer}"
    keyboard = get_histology_image_keyboard(diag_key, spec_id, idx, len(images), exam)
    photo = FSInputFile(os.path.join(tb.HISTOLOGY_IMAGES_DIR, images[idx]))
    sent = await callback.message.answer_photo(photo, caption=caption, reply_markup=keyboard)
    await _send_photo_note(sent, separate_note)
    await safe_delete_message(callback.message)

@router.callback_query(F.data == "histology_menu")
async def cb_histology_menu(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    await callback.answer()
    trial_notice = tb.get_exam_trial_notice(callback.from_user.id, 'histology')
    await tb.safe_edit_text(
        callback.message,
        f"🔬 <b>Гистология</b>\n{tb.DIVIDER}" + (f"\n\n{trial_notice}" if trial_notice else ""),
        parse_mode="HTML",
        reply_markup=get_histology_menu_keyboard(),
    )


@router.callback_query(F.data == "histology_exam")
async def cb_histology_exam(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    await callback.answer()
    await tb.safe_edit_text(callback.message, "🎓 Экзамен по гистологии", reply_markup=get_histology_exam_keyboard())


@router.callback_query(F.data.in_({"histology_exam_specimens", "histology_diagnostics"}))
async def cb_histology_catalog(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    exam = callback.data == "histology_exam_specimens"
    await callback.answer()
    await tb.safe_edit_text(
        callback.message, f"🔬 Экзаменационные препараты · {len(histology_content.exam_specimens())}" if exam else "🔬 ДИАГНОСТИКИ",
        reply_markup=get_histology_catalog_keyboard(exam),
    )


@router.callback_query(F.data == "histology_guess_menu")
async def cb_histology_guess_menu(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    await callback.answer()
    count = len(get_histology_guess_pool("all"))
    await tb.safe_edit_text(callback.message, f"🎯 УГАДАЙ ПРЕПАРАТ\n\nВ базе: {count} экзаменационных препаратов", reply_markup=_menu([
        ("Начать · 10 микрофотографий", "histology_guess_start:all"),
        ("Работа над ошибками", "histology_guess_start:mistakes"),
        ("Моя статистика", "histology_stats"),
    ], "histology_exam"))


@router.callback_query(F.data.startswith("histology_topic:"))
async def cb_histology_topic(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    _, diag_key, *context = callback.data.split(":")
    exam = context == ["exam"]
    bank = histology_content.exam_groups(tb.HISTOLOGY) if exam else tb.HISTOLOGY
    if diag_key not in bank:
        await callback.answer("Раздел не найден", show_alert=True)
        return
    await callback.answer()
    await tb.safe_edit_text(
        callback.message,
        get_histology_topic_text(diag_key, exam),
        parse_mode="HTML",
        reply_markup=get_histology_topic_keyboard(diag_key, exam)
    )

@router.callback_query(F.data.startswith("histology_protocol:"))
@router.callback_query(F.data.startswith("histology_specimen:"))
async def cb_histology_specimen(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    action, diag_key, spec_id, *context = callback.data.split(":")
    exam = context == ["exam"]
    spec = get_histology_specimen(diag_key, spec_id, exam)
    if not spec:
        await callback.answer("Препарат не найден", show_alert=True)
        return
    if action == "histology_protocol":
        protocol = histology_content.practical_protocol(spec_id, exam=exam)
        if not protocol:
            await callback.answer("Для этого препарата нет протокола в практикуме", show_alert=True)
            return
        await callback.answer()
        parts = [
            f"📋 <b>Протокол описания</b>\n{escape(protocol['title'])}",
            f"<i>{escape(protocol['reference'])}</i>",
            *(escape(p) for p in protocol["paragraphs"]),
        ]
        if protocol["note"]:
            parts.append(f"<b>Примечание</b>\n{escape(protocol['note'])}")
        suffix = ":exam" if exam else ""
        await tb.safe_edit_text(
            callback.message, "\n\n".join(parts), parse_mode="HTML",
            reply_markup=_menu([], f"histology_specimen:{diag_key}:{spec_id}{suffix}"),
        )
        return
    await callback.answer()
    await tb.safe_edit_text(
        callback.message,
        get_histology_specimen_text(diag_key, spec_id, exam),
        parse_mode="HTML",
        reply_markup=get_histology_specimen_keyboard(diag_key, spec_id, exam)
    )

@router.callback_query(F.data.startswith("histology_img:"))
async def cb_histology_img(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    _, diag_key, spec_id, idx_s, *context = callback.data.split(":")
    idx = int(idx_s)
    exam = context == ["exam"]
    spec = get_histology_specimen(diag_key, spec_id, exam)
    images = spec.get("images", []) if spec else []
    if not images or not (0 <= idx < len(images)):
        await callback.answer("Фото для этого препарата пока нет", show_alert=True)
        return
    await callback.answer()
    await render_histology_image(callback, diag_key, spec_id, idx, exam)

# ---- ЭКЗАМЕН: практический зачёт, ошибки и статистика ----
HISTOLOGY_GUESS_SESSION_SIZE = 10
HISTOLOGY_GUESS_SESSIONS: dict[int, dict] = {}


def get_histology_learning(user_id: int) -> dict:
    if os.environ.get('BOT_SYNC_MODE') == 'owner':
        from services.histology_sync import entry
        return entry(tb, user_id)
    key = str(user_id)
    entry = tb.stats.setdefault("histology_learning", {}).setdefault(key, {})
    entry.setdefault("attempts", 0)
    entry.setdefault("known", 0)
    entry.setdefault("wrong", 0)
    entry.setdefault("mistakes", [])
    entry.setdefault("mastered", [])
    return entry


def record_histology_result(user_id: int, specimen_id: str, known: bool, event_id: str | None = None) -> dict:
    if os.environ.get('BOT_SYNC_MODE') == 'owner':
        from web_api import learning
        learning.record_histology_attempt(user_id, specimen_id, known, event_id=event_id or uuid.uuid4().hex)
        return {}
    entry = get_histology_learning(user_id)
    entry["attempts"] += 1
    if known:
        entry["known"] += 1
        if specimen_id in entry["mistakes"]:
            entry["mistakes"].remove(specimen_id)
        if specimen_id not in entry["mastered"]:
            entry["mastered"].append(specimen_id)
    else:
        entry["wrong"] += 1
        if specimen_id not in entry["mistakes"]:
            entry["mistakes"].append(specimen_id)
    tb.save_stats()
    return entry


def get_histology_stats_text(user_id: int) -> str:
    entry = get_histology_learning(user_id)
    exam_ids = histology_content.exam_specimens().keys()
    attempts = entry["attempts"]
    accuracy = round(entry["known"] / attempts * 100) if attempts else 0
    return (
        f"📊 <b>Статистика · Гистология</b>\n{tb.DIVIDER}\n\n"
        f"Всего попыток: <b>{attempts}</b>\n"
        f"Узнано правильно: <b>{entry['known']}</b>\n"
        f"Ошибок: <b>{entry['wrong']}</b>\n"
        f"Точность: <b>{accuracy}%</b>\n"
        f"Освоено препаратов: <b>{len(exam_ids & entry['mastered'])} из {len(exam_ids)}</b>\n"
        f"В активной работе над ошибками: <b>{len(exam_ids & entry['mistakes'])}</b>"
    )

def get_histology_guess_pool(scope: str, diagnostics: bool = False):
    bank = tb.HISTOLOGY if diagnostics else histology_content.exam_groups(tb.HISTOLOGY)
    quiz_photos = histology_content.diagnostic_quiz_photos if diagnostics else histology_content.quiz_photos
    return [
        (diag_key, spec["id"])
        for diag_key, diag in bank.items()
        if scope == diag_key or (not diagnostics and scope in {"all", "mistakes"})
        for spec in diag["specimens"]
        if quiz_photos(spec)
    ]

def start_histology_guess_session(user_id: int, scope: str, diagnostics: bool = False) -> bool:
    pool = get_histology_guess_pool(scope, diagnostics)
    if not diagnostics and scope == "mistakes":
        mistake_ids = set(get_histology_learning(user_id)["mistakes"])
        pool = [(diag_key, spec_id) for diag_key, spec_id in pool if spec_id in mistake_ids]
    if not pool:
        return False
    size = len(pool) if diagnostics else min(HISTOLOGY_GUESS_SESSION_SIZE, len(pool))
    HISTOLOGY_GUESS_SESSIONS[user_id] = {
        'id': uuid.uuid4().hex[:12],
        "scope": scope,
        "diagnostics": diagnostics,
        "items": random.sample(pool, size),
        "index": 0,
        "know": 0,
        "dont_know": 0,
    }
    return True

def get_histology_guess_question_keyboard(session=None):
    builder = InlineKeyboardBuilder()
    suffix = f":{session['id']}:{session['index']}" if session else ''
    builder.button(text="🙈 Показать ответ", callback_data="histology_guess_show_answer" + suffix)
    builder.button(style="danger", text="🛑 Закончить", callback_data="histology_guess_stop")
    builder.adjust(1)
    return builder.as_markup()

def get_histology_guess_answer_keyboard(session=None):
    builder = InlineKeyboardBuilder()
    suffix = f":{session['id']}:{session['index']}" if session else ''
    builder.button(style="success", text="✅ Угадал(а)", callback_data="histology_guess_know" + suffix)
    builder.button(style="danger", text="❌ Не угадал(а)", callback_data="histology_guess_dont_know" + suffix)
    builder.adjust(2)
    builder.row(InlineKeyboardButton(style="danger", text="🛑 Закончить", callback_data="histology_guess_stop"))
    return builder.as_markup()

def get_histology_guess_summary_keyboard(scope: str, diagnostics: bool = False):
    builder = InlineKeyboardBuilder()
    start_scope = f"diagnostics:{scope}" if diagnostics else scope
    builder.button(text="🔁 Пройти ещё раз", callback_data=f"histology_guess_start:{start_scope}")
    if diagnostics:
        builder.button(text="🔙 К диагностике", callback_data=f"histology_topic:{scope}")
    else:
        builder.button(text="🔙 К тренажёру", callback_data="histology_guess_menu")
    builder.adjust(1)
    return builder.as_markup()

def _histology_guess_mode(session: dict) -> str:
    scope = session["scope"]
    if session.get("diagnostics"):
        return f"Диагностика №{tb.HISTOLOGY[scope]['number']}"
    return "Работа над ошибками" if scope == "mistakes" else "Практический зачёт"


async def render_histology_guess_question(callback: CallbackQuery, user_id: int):
    session = HISTOLOGY_GUESS_SESSIONS[user_id]
    if session.get("rendering"):
        return
    session["rendering"] = True
    try:
        total = len(session["items"])
        index = session["index"]
        diag_key, spec_id = session["items"][index]
        diagnostics = session.get("diagnostics", False)
        spec = get_histology_specimen(diag_key, spec_id, exam=not diagnostics)
        caption = f"🎓 {_histology_guess_mode(session)} — {index + 1}/{total}\n\nЧто это за препарат?"
        photos = session.setdefault("photos", {})
        if index not in photos:
            quiz_photos = histology_content.diagnostic_quiz_photos if diagnostics else histology_content.quiz_photos
            photos[index] = random.choice(list(quiz_photos(spec).values()))
        photo = FSInputFile(os.path.join(tb.HISTOLOGY_IMAGES_DIR, photos[index][0]))
        sent = await callback.message.answer_photo(photo, caption=caption, reply_markup=get_histology_guess_question_keyboard(session))
        session["msg"] = sent
        session["displayed_index"] = index
        session["delivery_failed"] = False
        await safe_delete_message(callback.message)
    except BaseException:
        session["delivery_failed"] = session.get("displayed_index") != session["index"]
        raise
    finally:
        session["rendering"] = False

async def render_histology_guess_answer(user_id: int):
    session = HISTOLOGY_GUESS_SESSIONS[user_id]
    total = len(session["items"])
    diag_key, spec_id = session["items"][session["index"]]
    diagnostics = session.get("diagnostics", False)
    spec = get_histology_specimen(diag_key, spec_id, exam=not diagnostics)
    lines = [f"🎓 {_histology_guess_mode(session)} — {session['index'] + 1}/{total}", "", f"№{spec['number']}. {spec['title']}"]
    if spec.get("stain"):
        label = "Окраска по перечню диагностики" if diagnostics else "Окраска по экзаменационному перечню"
        lines.append(f"{label}: {spec['stain']}")
    _, note = session["photos"][session["index"]]
    caption, separate_note = _photo_caption("\n".join(lines), note, "Ты угадал(а)?")
    message = session["msg"]
    await message.edit_caption(caption=caption, reply_markup=get_histology_guess_answer_keyboard(session))
    await _send_photo_note(message, separate_note)

async def render_histology_guess_summary(user_id: int, aborted: bool = False):
    session = HISTOLOGY_GUESS_SESSIONS.pop(user_id, None)
    if not session:
        return
    scope = session["scope"]
    answered = session["know"] + session["dont_know"]
    title = "🛑 Прервано" if aborted else "🏁 Препараты закончились!"
    caption = (
        f"{title}\n\n"
        f"Отвечено: {answered}\n✅ Угадано: {session['know']}\n❌ Не угадано: {session['dont_know']}"
    )
    await session["msg"].edit_caption(
        caption=caption, reply_markup=get_histology_guess_summary_keyboard(scope, session.get("diagnostics", False))
    )

@router.callback_query(F.data.startswith("histology_guess_start:"))
async def cb_histology_guess_start(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    scope = callback.data.split(":", 1)[1]
    diagnostics = scope.startswith("diagnostics:")
    if diagnostics:
        scope = scope.removeprefix("diagnostics:")
    user_id = callback.from_user.id
    if not await _learning_call(start_histology_guess_session, user_id, scope, diagnostics):
        message = "Ошибок для повторения пока нет" if scope == "mistakes" else "Препаратов пока нет"
        await callback.answer(message, show_alert=True)
        return
    await callback.answer()
    await render_histology_guess_question(callback, user_id)

@router.callback_query(F.data.startswith("histology_guess_show_answer:"))
async def cb_histology_guess_show_answer(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    user_id = callback.from_user.id
    session = HISTOLOGY_GUESS_SESSIONS.get(user_id)
    fields = callback.data.split(':')
    if not session or len(fields) != 3 or fields[1:] != [session['id'], str(session['index'])] or session.get('saving') or session['index'] >= len(session['items']):
        await callback.answer("Сессия истекла, начни заново", show_alert=True)
        return
    await render_histology_guess_answer(user_id)
    await callback.answer()

@router.callback_query(F.data.startswith('histology_guess_know:') | F.data.startswith('histology_guess_dont_know:'))
async def cb_histology_guess_answer(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    user_id = callback.from_user.id
    session = HISTOLOGY_GUESS_SESSIONS.get(user_id)
    if not session:
        await callback.answer("Сессия истекла, начни заново", show_alert=True)
        return
    fields = callback.data.split(':')
    if session.get('rendering'):
        await callback.answer('Показываю текущий препарат…')
        return
    # A previous answer can be durable even if sending the next photo failed.
    # Retrying its old button resumes delivery, never records the answer again.
    if (len(fields) == 3 and fields[1] == session.get('id') and fields[2].isdigit()
            and int(fields[2]) < session['index'] < len(session['items'])
            and session.get('delivery_failed') and not session.get('saving')):
        await callback.answer('Ответ сохранён. Показываю следующий препарат.')
        await render_histology_guess_question(callback, user_id)
        return
    if len(fields) != 3 or fields[1] != session.get('id') or fields[2] != str(session['index']) or session.get('saving'):
        await callback.answer('Этот ответ уже обработан или вопрос устарел')
        return
    session['saving'] = True
    _, spec_id = session["items"][session["index"]]
    known = fields[0] == "histology_guess_know"
    try:
        if not session.get("diagnostics"):
            await _learning_call(record_histology_result, user_id, spec_id, known, f"bot:{session['id']}:{session['index']}")
        if known:
            session["know"] += 1
        else:
            session["dont_know"] += 1
        session["index"] += 1
    except Exception:
        tb.logger.exception('Не удалось сохранить попытку гистологии')
        await callback.answer('Ответ пока не сохранён. Повтори нажатие.', show_alert=True)
        return
    finally:
        session['saving'] = False
    await callback.answer()
    if HISTOLOGY_GUESS_SESSIONS.get(user_id) is not session:
        return
    if session["index"] >= len(session["items"]):
        await render_histology_guess_summary(user_id)
    else:
        await render_histology_guess_question(callback, user_id)

@router.callback_query(F.data == "histology_guess_stop")
async def cb_histology_guess_stop(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    session = HISTOLOGY_GUESS_SESSIONS.get(callback.from_user.id)
    if session and session.get('saving'):
        await callback.answer('Дождись сохранения ответа')
        return
    await callback.answer()
    if callback.from_user.id in HISTOLOGY_GUESS_SESSIONS:
        await render_histology_guess_summary(callback.from_user.id, aborted=True)


@router.callback_query(F.data == "histology_stats")
async def cb_histology_stats(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    await callback.answer()
    builder = InlineKeyboardBuilder()
    if (await _learning_call(get_histology_learning, callback.from_user.id))["mistakes"]:
        builder.button(text="🩺 Повторить ошибки", callback_data="histology_guess_start:mistakes")
    builder.button(text="🎓 Практический зачёт", callback_data="histology_guess_start:all")
    builder.button(text="🔙 К тренажёру", callback_data="histology_guess_menu")
    builder.adjust(1)
    await tb.safe_edit_text(
        callback.message,
        await _learning_call(get_histology_stats_text, callback.from_user.id),
        parse_mode="HTML",
        reply_markup=builder.as_markup(),
    )



@router.callback_query(F.data.regexp(r"^histology_theory(?::\d{1,3})?$"))
async def cb_histology_theory(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    _, _, number = callback.data.partition(":")
    sections = histology_exam.theory_catalog()
    section = next((s for s in sections if str(s["id"]) == number), None)
    if number and section is None:
        await callback.answer("Тема не найдена", show_alert=True)
        return
    await callback.answer()
    if section is None:
        count = sum(len(s["questions"]) for s in sections)
        title = (f"Теоретические вопросы · {count}\n\n"
                 "Выберите тему и вопрос. Под ответом можно открыть страницы исходного конспекта со схемами.")
        rows = [(s["title"], f"histology_theory:{s['id']}") for s in sections]
        back = "histology_exam"
    else:
        title = section["title"]
        rows = [(f"{q['number']}. {q['title'][:65]}", f"histology_theory_q:{q['number']}:{section['id']}:0")
                for q in section["questions"]]
        back = "histology_theory"
    await tb.safe_edit_text(callback.message, escape(title), reply_markup=_menu(rows, back))


def _theory_pages(question):
    pages = []
    parts, rows = [], []
    for index, paragraph in enumerate(question["paragraphs"]):
        label = paragraph["label"]
        text = escape(paragraph["text"])
        if label:
            text = f"<b>{escape(label)}</b> {text}".rstrip()
        if "image" in paragraph:
            text = f"📎 {text}"
        if parts and len("\n\n".join([*parts, text])) > 3500:
            pages.append(("\n\n".join(parts), rows))
            parts, rows = [], []
        parts.append(text)
        if "image" in paragraph:
            rows.append((text[:60], f"histology_theory_pic:{question['number']}:{index}"))
    pages.append(("\n\n".join(parts), rows))
    return pages


@router.callback_query(F.data.regexp(r"^histology_theory_q:\d{1,3}:\d{1,3}(?::\d{1,3})?$"))
async def cb_histology_theory_answer(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    number, section, *position = map(int, callback.data.split(":")[1:])
    if not position:
        # Buttons in previously sent messages used the old 100-question syllabus.
        if number == 99:
            await callback.answer("Перечень изменился. Откройте теорию заново.", show_alert=True)
            return
        if 21 <= number <= 53:
            number -= 1
        elif 54 <= number <= 81:
            number -= 2
        elif number == 94:
            number = 93  # Chorion is now covered in the extraembryonic organs table.
        elif number in (95, 96):
            number = 94
        elif number in (97, 98):
            number -= 2
        elif number == 100:
            number = 97
        section = next((s["id"] for s in reversed(histology_exam.theory_sections()) if s["id"] <= number), 1)
    page = position[0] if position else 0
    question = histology_exam.theory_questions().get(number)
    pages = _theory_pages(question) if question else []
    if not 0 <= page < len(pages):
        await callback.answer("Вопрос не найден", show_alert=True)
        return
    await callback.answer()
    title = f"<b>{number}. {escape(question['title'])}</b>"
    body, rows = pages[page]
    for source_page in question["source_pages"]:
        rows.append((f"📄 Конспект · стр. {source_page}", f"histology_theory_source:{number}:{source_page}"))
    if len(pages) > 1:
        title += f"\n<i>Страница {page + 1} из {len(pages)}</i>"
        for target, label in ((page - 1, "← Предыдущая страница"), (page + 1, "Следующая страница →")):
            if 0 <= target < len(pages):
                rows.append((label, f"histology_theory_q:{number}:{section}:{target}"))
    await tb.safe_edit_text(
        callback.message, f"{title}\n\n{body}", parse_mode="HTML",
        reply_markup=_menu(rows, f"histology_theory:{section}"),
    )


@router.callback_query(F.data.regexp(r"^histology_theory_source:\d{1,3}:\d{1,2}$"))
async def cb_histology_theory_source(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    number, page = map(int, callback.data.split(":")[1:])
    path = histology_exam.theory_source_page(number, page)
    if path is None:
        await callback.answer("Страница конспекта не найдена", show_alert=True)
        return
    await callback.answer()
    await callback.message.answer_photo(
        FSInputFile(path), caption=f"Гистология · вопрос №{number} · стр. {page} исходного конспекта",
    )


@router.callback_query(F.data.regexp(r"^histology_theory_pic:\d{1,3}:\d{1,3}$"))
async def cb_histology_theory_image(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    number, index = map(int, callback.data.split(":")[1:])
    path = histology_exam.theory_image(number, index)
    if path is None:
        await callback.answer("Иллюстрация не найдена", show_alert=True)
        return
    await callback.answer()
    caption = histology_exam.theory_questions()[number]["paragraphs"][index]["text"]
    await callback.message.answer_photo(FSInputFile(path), caption=f"№ {number} · {caption}")


_TEST_SESSIONS: dict[int, dict] = {}
_TEST_LETTERS = "АБВГ"


def _test_text(question):
    lines = [f"<b>{escape(question['question'])}</b>", ""]
    lines.extend(f"{letter}. {escape(option)}" for letter, option in zip(_TEST_LETTERS, question["options"]))
    return "\n".join(lines)


def _test_explanation(question):
    answer = histology_exam.review_answer(question)
    option = answer["correct_option"]
    source = answer["source_correct_option"]
    lines = []
    if option is None:
        lines.append("<b>Спорное задание. Балл не начисляется.</b>")
    else:
        lines.append(f"<b>Учебный ответ — {_TEST_LETTERS[option - 1]}.</b>")
    if source != option:
        lines.append(f"Ключ в сборнике — {_TEST_LETTERS[source - 1]}.")
    lines.append(escape(answer["explanation"]))
    return "\n".join(lines)


async def _render_test_question(message, session):
    index = session["index"]
    questions = session["questions"]
    q = questions[index]
    suffix = f"{session['id']}:{index}"
    title = f"Вопрос {index + 1} из {len(questions)}"
    text = f"{title}\n\n{_test_text(q)}"
    markup = InlineKeyboardBuilder()
    selected = session["answers"].get(index)
    if selected is None:
        markup.row(*[
            InlineKeyboardButton(text=letter, callback_data=f"histology_test_pick:{suffix}:{i}")
            for i, letter in enumerate(_TEST_LETTERS, 1)
        ])
    else:
        choice = _TEST_LETTERS[selected - 1]
        answer = q["correct_option"]
        verdict = "" if answer is None else (" Верно." if selected == answer else " Неверно.")
        text += f"\n\nТвой ответ — {choice}.{verdict}\n\n{_test_explanation(q)}"
        label = "Показать результат" if index + 1 == len(questions) else "Следующий вопрос →"
        markup.row(InlineKeyboardButton(text=label, callback_data=f"histology_test_next:{suffix}"))
    if index > 0:
        markup.row(InlineKeyboardButton(text="← Предыдущий вопрос", callback_data=f"histology_test_prev:{suffix}"))
    markup.row(InlineKeyboardButton(text="К меню тестов", callback_data="histology_tests"))
    await tb.safe_edit_text(message, text, parse_mode="HTML", reply_markup=markup.as_markup())


@router.callback_query(
    F.data.in_({"histology_tests", "histology_test_topics"})
    | F.data.regexp(r"^histology_test_start(?::[a-z0-9-]+)?$")
)
async def cb_histology_tests(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    user_id = callback.from_user.id
    if callback.data.startswith("histology_test_start"):
        module_id = callback.data.partition(":")[2] or None
        try:
            questions = histology_exam.start_test(module_id)
        except KeyError:
            await callback.answer("Тема не найдена", show_alert=True)
            return
        session = {
            "id": uuid.uuid4().hex[:12], "index": 0, "answers": {},
            "questions": questions, "module_id": module_id,
        }
        _TEST_SESSIONS[user_id] = session
        await callback.answer()
        await _render_test_question(callback.message, session)
        return

    await callback.answer()
    if callback.data == "histology_test_topics":
        rows = [(m["title"], f"histology_test_topic:{m['id']}") for m in histology_exam.test_topics()]
        await tb.safe_edit_text(callback.message, "Выбери тему теста", reply_markup=_menu(rows, "histology_tests"))
    else:
        _TEST_SESSIONS.pop(user_id, None)
        size = histology_exam.test_bank()["exam_rules"]["questions_per_attempt"]
        rows = [(f"Случайный тест · {size} вопросов", "histology_test_start"), ("Тесты по темам", "histology_test_topics")]
        await tb.safe_edit_text(callback.message, "Тесты по гистологии", reply_markup=_menu(rows, "histology_exam"))


@router.callback_query(F.data.regexp(r"^histology_test_(?:pick|next|prev):[a-f0-9]{12}:\d{1,2}(?::[1-4])?$"))
async def cb_histology_test_session(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    action, ident, raw_index, *selected = callback.data.split(":")
    index = int(raw_index)
    user_id = callback.from_user.id
    session = _TEST_SESSIONS.get(user_id)
    if session is None or session["id"] != ident or session["index"] != index:
        await callback.answer("Эта кнопка больше не активна")
        return
    answers = session["answers"]
    questions = session["questions"]
    if action == "histology_test_pick" and selected and index not in answers:
        answers[index] = int(selected[0])
    elif action == "histology_test_prev" and index > 0 and not selected:
        session["index"] -= 1
    elif action == "histology_test_next" and index in answers and not selected:
        if index + 1 == len(questions):
            _TEST_SESSIONS.pop(user_id, None)
            scored = sum(q["correct_option"] is not None for q in questions)
            correct = sum(q["correct_option"] == answers[i] for i, q in enumerate(questions))
            result = f"Верных ответов: {correct} из {scored}"
            restart = "histology_test_start"
            if session["module_id"] is None:
                result += f"\nОценка: {histology_exam.exam_grade(correct)}"
            else:
                restart += f":{session['module_id']}"
                if scored != len(questions):
                    result += f"\nСпорных заданий без балла: {len(questions) - scored}"
            await callback.answer()
            await tb.safe_edit_text(
                callback.message, result, reply_markup=_menu([("Пройти ещё раз", restart)], "histology_tests")
            )
            return
        session["index"] += 1
    else:
        await callback.answer("Эта кнопка больше не активна")
        return
    await callback.answer()
    await _render_test_question(callback.message, session)


@router.callback_query(F.data.regexp(r"^histology_test_topic:[a-z0-9-]+$"))
async def cb_histology_test_topic(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    module_id = callback.data.partition(":")[2]
    topic = next((m for m in histology_exam.test_topics() if m["id"] == module_id), None)
    if topic is None:
        await callback.answer("Тема не найдена", show_alert=True)
        return
    await callback.answer()
    rows = [(f"Начать тест · вопросов: {topic['question_count']}", f"histology_test_start:{module_id}")]
    await tb.safe_edit_text(callback.message, escape(topic["title"]), reply_markup=_menu(rows, "histology_test_topics"))


@router.callback_query(F.data.regexp(r"^histology_test_review:\d{1,3}$"))
async def cb_histology_test_review(callback: CallbackQuery):
    if not await histology_gate_ok(callback):
        return
    number = int(callback.data.partition(":")[2])
    q = histology_exam.test_questions().get(f"histology-2019-{number:03d}")
    if q is None:
        await callback.answer("Задание не найдено", show_alert=True)
        return
    await callback.answer()
    await tb.safe_edit_text(
        callback.message, f"{_test_text(q)}\n\n{_test_explanation(q)}", parse_mode="HTML",
        reply_markup=_menu([], f"histology_test_topic:{q['module_id']}"),
    )
