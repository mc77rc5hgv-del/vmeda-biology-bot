import asyncio
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from aiogram.types import Message
from fastapi.testclient import TestClient

import telegram_bot as tb
from handlers import biochemistry_credit as bot_credit, dynamic_courses
from services import biochemistry_credit as credit
from web_api import config
from web_api.main import app
from web_api.session import create_session_token

QUESTIONS = "/api/v1/subjects/biochemistry/credit/questions"
TICKETS = "/api/v1/subjects/biochemistry/credit/tickets"
CLIENT = TestClient(app)
USER_ID = 972_328_489


def headers():
    return {"Authorization": f"Bearer {create_session_token(USER_ID, config.SESSION_SECRET)}"}


def test_credit_questions_and_all_schemes_open_through_real_api():
    catalog = CLIENT.get(QUESTIONS, headers=headers()).json()
    questions = [question for topic in catalog["topics"] for question in topic["questions"]]
    assert catalog["question_count"] == 66
    assert sorted(item["number"] for item in questions) == list(range(1, 67))
    diagram_count = 0
    for item in questions:
        response = CLIENT.get(f"{QUESTIONS}/{item['number']}", headers=headers())
        assert response.status_code == 200
        answer = response.json()
        assert answer["title"] == item["title"]
        assert all(paragraph.strip() for paragraph in answer["paragraphs"])
        assert 0 < len(bot_credit.answer_text(answer)) < 4096
        assert answer["diagrams"]
        for diagram in answer["diagrams"]:
            diagram_count += 1
            photo = CLIENT.get(diagram["url"], headers=headers())
            assert photo.status_code == 200
            assert photo.headers["content-type"] == "image/jpeg"
            assert photo.content.startswith(b"\xff\xd8\xff")
            assert diagram["width"] > 0 and diagram["height"] > 0
    assert diagram_count == 76


def test_credit_rejects_unauthenticated_and_invalid_direct_links(monkeypatch):
    diagram = f"{QUESTIONS}/1/diagrams/1"
    for route in [QUESTIONS, f"{QUESTIONS}/1", diagram, TICKETS, f"{TICKETS}/1"]:
        assert CLIENT.get(route).status_code == 401
    assert CLIENT.get(f"{QUESTIONS}/67", headers=headers()).status_code == 404
    assert CLIENT.get(f"{QUESTIONS}/1/diagrams/0", headers=headers()).status_code == 404
    assert CLIENT.get(f"{TICKETS}/23", headers=headers()).status_code == 404
    monkeypatch.setattr(tb, "dynamic_course_under_maintenance", lambda subject: subject == "biochemistry")
    for route in [QUESTIONS, f"{QUESTIONS}/1", diagram, TICKETS, f"{TICKETS}/1"]:
        assert CLIENT.get(route, headers=headers()).status_code == 503


def test_ticket_mapping_reuses_existing_answers_and_preserves_uncertainty():
    catalog = CLIENT.get(TICKETS, headers=headers()).json()
    assert catalog["ticket_count"] == len(catalog["tickets"]) == 22
    confirmed = {1, 2, 3, 4, 5, 6, 7, 8, 12, 14, 15, 16, 17, 18, 20, 21, 22}
    assert {t["number"] for t in catalog["tickets"] if t["status"] == "confirmed"} == confirmed
    for ticket in catalog["tickets"]:
        assert [item["position"] for item in ticket["items"]] == [1, 2, 3]
        assert ticket["items"][0]["answer_number"] == ticket["number"]
        for item in ticket["items"]:
            if item["answer_number"] is not None:
                assert CLIENT.get(f"{QUESTIONS}/{item['answer_number']}", headers=headers()).status_code == 200
    assert [item["answer_number"] for item in catalog["tickets"][0]["items"]] == [1, 26, 60]
    assert [item["answer_number"] for item in catalog["tickets"][17]["items"]] == [18, 66, 54]
    assert catalog["tickets"][12]["items"][2]["note"]
    assert catalog["tickets"][14]["items"][1]["note"]


def test_program_and_credit_pages_save_the_server_resume_position():
    navigation = "/api/v1/learning/navigation"
    subject = "/subjects/biochemistry"
    for suffix in ["/program", "/credit", "/credit/tickets", "/credit/tickets/22", "/credit/questions", "/credit/questions/66"]:
        response = CLIENT.post(navigation, json={"path": subject + suffix}, headers=headers())
        assert response.status_code == 200
        assert response.json()["path"] == subject + suffix
    for suffix in ["/credit/tickets/23", "/credit/questions/0", "/credit/questions/67", "/credit/unknown"]:
        assert CLIENT.post(navigation, json={"path": subject + suffix}, headers=headers()).status_code == 422
    state = CLIENT.get("/api/v1/learning/state", headers=headers()).json()
    assert state["last_step"]["path"] == subject + "/credit/questions/66"


def test_telegram_credit_menu_tickets_program_and_answer(monkeypatch):
    index = next(i for i, subject in enumerate(tb.DYNAMIC_COURSES) if subject["id"] == "biochemistry")
    prefix = f"bio_credit:{index}"
    message = MagicMock(spec=Message)
    message.answer_photo = AsyncMock()
    message.answer = AsyncMock()
    message.edit_reply_markup = AsyncMock()
    callback = SimpleNamespace(message=message, answer=AsyncMock(), from_user=SimpleNamespace(id=USER_ID))
    edit = AsyncMock()
    monkeypatch.setattr(tb, "safe_edit_text", edit)

    def buttons():
        return [item for row in edit.call_args.kwargs["reply_markup"].inline_keyboard for item in row]

    callback.data = f"dyn_c:{index}"
    asyncio.run(dynamic_courses.cb_dynamic_course(callback))
    assert [item.text for item in buttons()][:2] == ["Программа", "Зачёт"]
    assert buttons()[1].style == "primary"
    callback.data = f"dyn_p:{index}"
    asyncio.run(dynamic_courses.cb_dynamic_course(callback))
    assert any(item.callback_data.startswith(f"dyn_s:{index}:") for item in buttons())

    callback.data = f"{prefix}:m"
    asyncio.run(bot_credit.open_credit(callback))
    assert [item.text for item in buttons()][:2] == ["Вопросы", "Билеты"]
    assert buttons()[1].style == "primary"
    callback.data = f"{prefix}:t"
    asyncio.run(bot_credit.open_credit(callback))
    assert "Остальные — прошлогодние" in edit.call_args.args[1]
    assert buttons()[0].callback_data == f"{prefix}:b:1"
    callback.data = f"{prefix}:b:3"
    asyncio.run(bot_credit.open_credit(callback))
    assert "Подтверждён реальными данными" in edit.call_args.args[1]
    assert buttons()[0].callback_data == f"{prefix}:x:3:3"
    assert buttons()[0].style == "success"

    callback.data = f"{prefix}:x:3:3"
    asyncio.run(bot_credit.open_credit(callback))
    answer_buttons = [item for row in message.answer.call_args.kwargs["reply_markup"].inline_keyboard for item in row]
    assert [item.callback_data for item in answer_buttons] == [f"{prefix}:b:3"]
    message.answer_photo.reset_mock()

    callback.data = f"{prefix}:l:0:1"
    asyncio.run(bot_credit.open_credit(callback))
    assert buttons()[0].callback_data == f"{prefix}:a:9"
    callback.data = f"{prefix}:a:13"
    asyncio.run(bot_credit.open_credit(callback))
    assert message.answer_photo.await_count == 2
    rendered = message.answer.call_args.args[0]
    assert rendered.startswith("<b>13.")
    assert "нуклеотидов" in rendered
    callback.data = f"{prefix}:l:-1:0"
    asyncio.run(bot_credit.open_credit(callback))
    assert re.search("не найден", callback.answer.call_args.args[0])


def test_ticket_answer_diagram_retry_keeps_ticket_context(monkeypatch):
    message = MagicMock(spec=Message)
    message.answer = AsyncMock()
    message.edit_reply_markup = AsyncMock()
    monkeypatch.setattr(credit, "diagram_path", lambda number, index: None)
    asyncio.run(bot_credit.show_answer(message, credit.question(66), "bio_credit:0", ticket_number=18))
    buttons = [item for row in message.answer.call_args.kwargs["reply_markup"].inline_keyboard for item in row]
    assert buttons[0].callback_data == "bio_credit:0:b:18"
    assert buttons[1].callback_data == "bio_credit:0:x:66:18"
    assert buttons[1].style == "primary"
