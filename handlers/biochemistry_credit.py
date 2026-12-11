"""Telegram navigation and answer delivery for the biochemistry credit."""

import html
import re
from contextlib import suppress

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from handlers.dynamic_courses import deny_maintenance_course, get_dynamic_item
from services import biochemistry_credit as credit
import telegram_bot as tb

router = Router()
PAGE_SIZE = 8


def button(text: str, data: str, *, style: str | None = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data, style=style)


def answer_text(question: dict) -> str:
    heading = html.escape(f"{question['number']}. {question['title']}")
    paragraphs = [
        re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(value))
        for value in question["paragraphs"]
    ]
    return f"<b>{heading}</b>\n\n" + "\n\n".join(paragraphs)


async def show_answer(message: Message, answer: dict, prefix: str, ticket_number: int | None = None) -> None:
    number = answer["number"]
    topic = credit.catalog()["topics"][answer["topic"]]
    page = next(i for i, item in enumerate(topic["questions"]) if item["number"] == number) // PAGE_SIZE
    keyboard = InlineKeyboardBuilder()
    arrows = []
    if ticket_number is None and number > 1:
        arrows.append(button("← Предыдущий", f"{prefix}:a:{number - 1}"))
    if ticket_number is None and number < credit.catalog()["question_count"]:
        arrows.append(button("Следующий →", f"{prefix}:a:{number + 1}"))
    if arrows:
        keyboard.row(*arrows)
    if ticket_number is None:
        keyboard.row(button("К списку вопросов", f"{prefix}:l:{answer['topic']}:{page}"))
    else:
        keyboard.row(button(f"К билету {ticket_number}", f"{prefix}:b:{ticket_number}"))
    media_failed = False
    for index, diagram in enumerate(answer["diagrams"], start=1):
        path = credit.diagram_path(number, index)
        if path is None:
            media_failed = True
            continue
        caption = f"Вопрос {number} · {diagram['caption']}"
        try:
            await message.answer_photo(FSInputFile(path), caption=caption, parse_mode=None)
        except TelegramBadRequest:
            try:
                await message.answer_document(FSInputFile(path), caption=caption, parse_mode=None)
            except TelegramBadRequest:
                media_failed = True
    if media_failed:
        retry = f"{prefix}:x:{number}:{ticket_number}" if ticket_number is not None else f"{prefix}:a:{number}"
        keyboard.row(button("Повторить загрузку схем", retry, style="primary"))
    await message.answer(answer_text(answer), parse_mode="HTML", reply_markup=keyboard.as_markup())
    with suppress(TelegramBadRequest):
        await message.edit_reply_markup(reply_markup=None)


@router.callback_query(F.data.startswith("bio_credit:"))
async def open_credit(callback: CallbackQuery) -> None:
    if not isinstance(callback.message, Message):
        await callback.answer("Откройте раздел заново", show_alert=True)
        return
    try:
        _, index, view, *args = callback.data.split(":")
        course_index = int(index)
        if len(args) != {"m": 0, "q": 0, "t": 0, "p": 1, "b": 1, "x": 2, "l": 2, "a": 1}[view]:
            raise ValueError
        course = get_dynamic_item(course_index)
        if not course or course.get("id") != "biochemistry":
            raise ValueError
        topics = credit.catalog()["topics"]
        if view in ("a", "x"):
            answer = credit.question(int(args[0]))
            if answer is None:
                raise ValueError
        if view in ("b", "x"):
            ticket_number = int(args[-1])
            selected_ticket = credit.ticket(ticket_number)
            if selected_ticket is None:
                raise ValueError
            if view == "x" and int(args[0]) not in [item["answer_number"] for item in selected_ticket["items"]]:
                raise ValueError
        if view == "p" and not 0 <= int(args[0]) * PAGE_SIZE < credit.ticket_catalog()["ticket_count"]:
            raise ValueError
        if view == "l":
            topic_index, page = map(int, args)
            if not 0 <= topic_index < len(topics) or not 0 <= page * PAGE_SIZE < len(topics[topic_index]["questions"]):
                raise ValueError
    except (ValueError, KeyError):
        await callback.answer("Раздел не найден", show_alert=True)
        return
    if await deny_maintenance_course(callback, course_index):
        return
    await callback.answer()
    prefix = f"bio_credit:{course_index}"
    if view in ("a", "x"):
        await show_answer(callback.message, answer, prefix, ticket_number if view == "x" else None)
        return

    keyboard = InlineKeyboardBuilder()
    detail = ""
    if view == "m":
        title = "Зачёт по биохимии"
        keyboard.row(button("Вопросы", f"{prefix}:q"))
        keyboard.row(button("Билеты", f"{prefix}:t", style="primary"))
        keyboard.row(button("К биохимии", f"dyn_c:{course_index}"))
    elif view in ("t", "p"):
        title = "Билеты к зачёту"
        page = int(args[0]) if view == "p" else 0
        tickets = credit.ticket_catalog()["tickets"]
        detail = "\n\n✅ — подтверждённые билеты. Остальные — прошлогодние, пока не проверены."
        for item in tickets[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
            marker = "✅" if item["status"] == "confirmed" else "○"
            keyboard.row(button(f"{marker} Билет {item['number']}", f"{prefix}:b:{item['number']}"))
        pages = (len(tickets) + PAGE_SIZE - 1) // PAGE_SIZE
        navigation = [button(f"{page + 1}/{pages}", "noop")]
        if page:
            navigation.insert(0, button("←", f"{prefix}:p:{page - 1}"))
        if page + 1 < pages:
            navigation.append(button("→", f"{prefix}:p:{page + 1}"))
        keyboard.row(*navigation)
        keyboard.row(button("К зачёту", f"{prefix}:m"))
    elif view == "b":
        title = f"Билет {ticket_number}"
        status = "Подтверждён реальными данными" if selected_ticket["status"] == "confirmed" else "Прошлогодний билет · пока не проверен"
        lines = [f"<i>{status}</i>"]
        for item in selected_ticket["items"]:
            number = item["answer_number"]
            question = credit.question(number) if number else None
            title_text = item.get("wording") or (question["title"] if question else item["note"])
            lines.append(f"{item['position']}. {html.escape(title_text)}")
            if question:
                keyboard.row(button(f"Ответ и схемы · {item['position']}", f"{prefix}:x:{number}:{ticket_number}", style="success"))
            if item.get("alternatives"):
                for alternative in item["alternatives"]:
                    if alternative != number:
                        keyboard.row(button(f"Альтернатива · {credit.question(alternative)['short_title']}", f"{prefix}:a:{alternative}"))
            if item.get("note") and question:
                lines.append(f"<i>{html.escape(item['note'])}</i>")
        detail = "\n\n" + "\n\n".join(lines)
        keyboard.row(button("К билетам", f"{prefix}:p:{(ticket_number - 1) // PAGE_SIZE}"))
    elif view == "q":
        title = f"Вопросы к зачёту · {credit.catalog()['question_count']}"
        for i, topic in enumerate(topics):
            keyboard.row(button(topic["title"], f"{prefix}:l:{i}:0"))
        keyboard.row(button("К зачёту", f"{prefix}:m"))
    else:
        topic = topics[topic_index]
        title = html.escape(topic["title"])
        questions = topic["questions"]
        start = page * PAGE_SIZE
        for question in questions[start:start + PAGE_SIZE]:
            keyboard.row(button(f"{question['number']}. {question['short_title']}", f"{prefix}:a:{question['number']}"))
        pages = (len(questions) + PAGE_SIZE - 1) // PAGE_SIZE
        if pages > 1:
            navigation = [button(f"{page + 1}/{pages}", "noop")]
            if page:
                navigation.insert(0, button("←", f"{prefix}:l:{topic_index}:{page - 1}"))
            if page + 1 < pages:
                navigation.append(button("→", f"{prefix}:l:{topic_index}:{page + 1}"))
            keyboard.row(*navigation)
        keyboard.row(button("К темам зачёта", f"{prefix}:q"))
    await tb.safe_edit_text(callback.message, f"<b>{title}</b>{detail}", parse_mode="HTML",
                            reply_markup=keyboard.as_markup())
