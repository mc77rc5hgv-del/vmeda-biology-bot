"""Winter announcement fits a Telegram photo and points to real purchase flows."""

import asyncio
from concurrent.futures import Future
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
    assert text.startswith('🔥 <b>Субботняя скидка −25%')
    assert 'повышение цен' not in text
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
    assert preview.await_args.kwargs["activates_subscription_sale"] is True
    assert preview.await_args.kwargs["subscription_sale_rate"] == 0.25
    assert preview.await_args.args[2]() == text

    photo = InputMediaPhoto(
        media=FSInputFile(study_announcements.WINTER_SESSION_IMAGE),
        caption=text,
        parse_mode="HTML",
    )
    draft = admin_broadcast.Draft("winter", "", [photo.model_copy(update={'media': 'preview-file-id'})], markup, activates_subscription_sale=True,
                                  subscription_sale_rate=0.25)
    stages = list(admin_broadcast.delivery_stages(SimpleNamespace(send_photo=object()), 123, draft))
    assert len(stages) == 1
    assert stages[0][2]["reply_markup"] == markup
    assert admin_broadcast.unpack_draft(draft.token, admin_broadcast.pack_draft(draft)).subscription_sale_rate == 0.25

    admin_id = next(iter(tb.ADMIN_IDS))
    tb.stats['total_users'].add(admin_id)
    before_until = tb.stats.get('subscription_sale_until')
    before_rate = tb.stats.get('subscription_sale_rate')
    saved = Future()
    saved.set_result(None)
    class Journal:
        def __init__(self, _):
            pass
        def create(self, *_):
            pass
    callback = SimpleNamespace(from_user=SimpleNamespace(id=admin_id), data='admin_broadcast_go:winter',
                               message=SimpleNamespace(chat=SimpleNamespace(id=admin_id, type='private'),
                                                       answer=AsyncMock()), answer=AsyncMock())
    admin_broadcast.drafts[admin_id] = draft
    try:
        with patch.object(admin_broadcast, 'Journal', Journal), \
             patch.object(admin_broadcast, 'send_all', AsyncMock()), \
             patch.object(tb, 'save_stats', return_value=saved):
            await admin_broadcast.confirm(tb, callback)
            await asyncio.gather(*admin_broadcast.jobs)
        assert tb.access.subscription_sale_active()
        assert tb.access.subscription_sale_rate() == 0.25
        for tier_id in study_announcements.OFFER_TIER_IDS:
            regular = tb.SUBSCRIPTION_TIERS[tier_id]
            assert tb.access.subscription_price(admin_id, tier_id, 'rubles') == round(regular['price_rub'] * .75)
            assert tb.access.subscription_price(admin_id, tier_id, 'stars') == round(regular['price_stars'] * .75)
    finally:
        admin_broadcast.drafts.pop(admin_id, None)
        if before_until is None:
            tb.stats.pop('subscription_sale_until', None)
        else:
            tb.stats['subscription_sale_until'] = before_until
        if before_rate is None:
            tb.stats.pop('subscription_sale_rate', None)
        else:
            tb.stats['subscription_sale_rate'] = before_rate


if __name__ == "__main__":
    asyncio.run(main())
    print("WINTER ANNOUNCEMENT PASSED")
