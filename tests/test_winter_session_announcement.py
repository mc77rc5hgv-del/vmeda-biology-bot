"""Winter announcement fits a Telegram photo and points to real purchase flows."""

import asyncio
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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
    assert text.startswith('🚨 <b>Экзаменационный тест по анатомии стартует завтра!</b>')
    assert '100 случайных вопросов' in text and '12 разделов' in text
    assert all(subject in text for subject in ('Гистология', 'Биохимия', 'Физиология'))
    assert '<b>−10% на все тарифы · только 24 часа</b>' in text
    assert '25%' not in text and 'Суббот' not in text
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

    admin_id = next(iter(tb.ADMIN_IDS))
    callback = SimpleNamespace(from_user=SimpleNamespace(id=admin_id), data="admin_announce_exam_updates",
                               message=SimpleNamespace(chat=SimpleNamespace(id=admin_id, type='private')),
                               answer=AsyncMock())
    with patch.object(tb, 'MINIAPP_URL', 'https://example.com/app'), \
         patch.object(admin_broadcast, "preview_preset", AsyncMock()) as preview:
        await admin.cb_admin_announce_exam_updates(callback)
    draft = preview.await_args.args[2]
    assert draft.activates_subscription_sale and draft.subscription_sale_rate == 0.10
    assert not tb.access.subscription_sale_active()
    photo, = draft.media
    assert photo.media.path == study_announcements.WINTER_SESSION_IMAGE
    assert photo.media.path.name == 'winter-session-exam.jpg'
    assert photo.caption == text and photo.parse_mode == 'HTML' and not draft.text
    draft.media[0] = photo.model_copy(update={'media': 'preview-file-id'})
    draft = admin_broadcast.unpack_draft(draft.token, admin_broadcast.pack_draft(draft))
    assert draft.subscription_sale_rate == 0.10
    stages = list(admin_broadcast.delivery_stages(SimpleNamespace(send_photo=object()), 123, draft))
    assert len(stages) == 1
    assert stages[0][2]["reply_markup"] == markup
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
    callback = SimpleNamespace(from_user=SimpleNamespace(id=admin_id), data='admin_broadcast_go:' + draft.token,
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
        assert tb.access.subscription_sale_rate() == 0.10
        until = tb.access.subscription_sale_until()
        assert 86390 < until - tb.time.time() <= 86400
        for tier_id, regular in tb.ACTIVE_SUBSCRIPTION_TIERS.items():
            assert tb.access.subscription_price(admin_id, tier_id, 'rubles') == round(regular['price_rub'] * .90)
            assert tb.access.subscription_price(admin_id, tier_id, 'stars') == round(regular['price_stars'] * .90)
        with patch('services.access.time.time', return_value=until):
            assert not tb.access.subscription_sale_active()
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
