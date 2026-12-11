"""Winter announcement fits a Telegram photo and points to real purchase flows."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import FSInputFile, InputMediaPhoto

from _bootstrap import tb
from handlers import admin
from services import admin_broadcast, study_announcements
from services.biochemistry_credit import ticket_catalog


async def main():
    text = study_announcements.winter_session_text()
    tickets = ticket_catalog()["tickets"]
    assert len(tickets) == 22
    assert sum(ticket["status"] == "confirmed" for ticket in tickets) == 17
    assert "22 билета" in text and "5 прошлогодних" in text
    assert admin_broadcast.visible_length(text) <= 1024
    assert study_announcements.WINTER_SESSION_IMAGE.is_file()

    markup = study_announcements.winter_session_keyboard("https://example.com/app")
    buttons = [row[0] for row in markup.inline_keyboard]
    assert [button.callback_data for button in buttons[:4]] == [
        f"announce_offer:{tier_id}" for tier_id in study_announcements.OFFER_TIER_IDS
    ]
    assert buttons[2].style == "primary" and buttons[3].style == "success"
    assert buttons[4].url == "https://t.me/vmeda_examen_bot" and buttons[4].style == "primary"
    assert buttons[5].web_app.url == "https://example.com/app" and buttons[5].style == "success"

    callback = SimpleNamespace(data="admin_announce_exam_updates")
    with patch.object(admin_broadcast, "preview_text_preset", AsyncMock()) as preview:
        await admin.cb_admin_announce_exam_updates(callback)
    assert preview.await_args.args[0] is tb
    assert preview.await_args.kwargs["photo_path"] == study_announcements.WINTER_SESSION_IMAGE
    assert preview.await_args.args[2]() == text

    photo = InputMediaPhoto(
        media=FSInputFile(study_announcements.WINTER_SESSION_IMAGE),
        caption=text,
        parse_mode="HTML",
    )
    draft = admin_broadcast.Draft("winter", "", [photo], markup)
    stages = list(admin_broadcast.delivery_stages(SimpleNamespace(send_photo=object()), 123, draft))
    assert len(stages) == 1
    assert stages[0][2]["reply_markup"] == markup
    assert not draft.activates_subscription_sale


if __name__ == "__main__":
    asyncio.run(main())
    print("WINTER ANNOUNCEMENT PASSED")

