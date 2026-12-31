"""Winter announcement fits a Telegram photo and points to real purchase flows."""

import asyncio
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import Update

from _bootstrap import tb
from handlers import admin
from services import admin_broadcast, study_announcements
from services.biochemistry_credit import ticket_catalog


async def check_winter_link():
    user = {"id": 771101, "is_bot": False, "first_name": "Learner"}
    message = {"message_id": 1, "chat": {"id": user["id"], "type": "private"},
               "from": user, "date": 1797300000, "text": "/start winter"}
    now = tb.NOV_1_2026_CUTOFF + 86400
    until = now + 3600

    def check_offers(sent, discounted):
        assert isinstance(sent, (SendMessage, EditMessageText)) and sent.chat_id == user["id"]
        assert "Зимняя сессия · 2 курс" in sent.text
        assert len(sent.text) < 4096 and ("−10%" in sent.text) == discounted
        buttons = [b for row in sent.reply_markup.inline_keyboard for b in row
                   if b.callback_data and b.callback_data.startswith("sub_tier:")]
        assert [b.callback_data for b in buttons] == [f"sub_tier:{t}" for t in study_announcements.OFFER_TIER_IDS]
        for button, tier in zip(buttons, study_announcements.OFFER_TIER_IDS, strict=True):
            price = tb.SUBSCRIPTION_TIERS[tier]["price_stars"]
            expected = round(price * 0.9) if discounted else price
            assert f"{expected}⭐" in button.text

    with patch.object(tb.bot.session, "make_request", AsyncMock(return_value=True)) as transport, \
         patch.object(tb, "save_stats"), patch.object(tb, "is_subscribed", AsyncMock(return_value=True)) as member, \
         patch.object(tb.time, "time", return_value=now) as clock, \
         patch.dict(tb.stats, subscription_sale_until=until, subscription_sale_rate=0.10):
        async def send_update(number, **body):
            transport.reset_mock()
            await tb.dp.feed_update(tb.bot, Update.model_validate({"update_id": number, **body}))
            return transport.await_args.args[1] if transport.await_count else None

        check_offers(await send_update(1, message=message), True)
        member.return_value = False
        prompt = await send_update(2, message=message)
        retry = prompt.reply_markup.inline_keyboard[-1][0].callback_data
        assert retry == "subscription_course:winter"
        callback = {"id": "check", "from": user, "chat_instance": "test", "message": message, "data": retry}
        denied = await send_update(3, callback_query=callback)
        assert isinstance(denied, AnswerCallbackQuery) and denied.show_alert
        member.return_value = True
        check_offers(await send_update(4, callback_query=callback), True)
        academy, = study_announcements.winter_session_keyboard().inline_keyboard[4]
        offer = await send_update(40, callback_query={**callback, "data": academy.callback_data})
        assert isinstance(offer, SendMessage) and "Вся академия" in offer.text
        assert any(b.callback_data == "buy_sub_stars:28" for row in offer.reply_markup.inline_keyboard for b in row)
        denied = await send_update(41, callback_query={**callback, "data": "announce_offer:27"})
        assert isinstance(denied, AnswerCallbackQuery) and denied.show_alert
        assert tb.access.subscription_sale_until() == until
        clock.return_value = until
        check_offers(await send_update(5, message=message), False)
        assert not tb.access.subscription_sale_active()
        assert await send_update(6, message={**message, "chat": {"id": -77, "type": "group"}}) is None
        clock.return_value = tb.NOV_1_2026_CUTOFF - 86400
        assert tb._course_tier_ids("winter") == study_announcements.OFFER_TIER_IDS


async def main():
    await check_winter_link()
    text = study_announcements.winter_session_text()
    tickets = ticket_catalog()["tickets"]
    assert len(tickets) == 22
    assert sum(ticket["status"] == "confirmed" for ticket in tickets) == 17
    assert "22 билета" in text and "5 прошлогодних" in text
    assert text.startswith('❄️ <b>Всё к зимней сессии уже готово</b>')
    assert '100 случайных вопросов' in text and '12 разделов' in text
    assert all(subject in text for subject in ('Химия', 'Анатомия', 'Гистология', 'Биохимия', 'Физиология', 'Биология', 'Физика'))
    assert '<b>Новогодняя скидка −27% на все подписки · 48 часов</b>' in text
    assert '25%' not in text and 'Суббот' not in text
    assert admin_broadcast.visible_length(text) <= 1024
    assert study_announcements.WINTER_SESSION_IMAGE.is_file()

    markup = study_announcements.winter_session_keyboard("https://example.com/app")
    buttons = [row[0] for row in markup.inline_keyboard]
    assert [button.callback_data for button in buttons[:4]] == [
        f"announce_offer:{tier_id}" for tier_id in study_announcements.OFFER_TIER_IDS
    ]
    assert buttons[2].style == "primary" and buttons[3].style == "success"
    assert len(buttons) == 7 and all(len(row) == 1 for row in markup.inline_keyboard)
    assert buttons[4].text == "💎 Вся академия" and buttons[4].style == "danger"
    assert buttons[4].callback_data == "announce_offer:28"
    assert buttons[5].url == "https://t.me/vmeda_examen_bot" and buttons[5].style == "primary"
    assert buttons[6].web_app.url == "https://example.com/app" and buttons[6].style == "success"

    admin_id = next(iter(tb.ADMIN_IDS))
    callback = SimpleNamespace(from_user=SimpleNamespace(id=admin_id), data="admin_announce_exam_updates",
                               message=SimpleNamespace(chat=SimpleNamespace(id=admin_id, type='private')),
                               answer=AsyncMock())
    with patch.object(tb, 'MINIAPP_URL', 'https://example.com/app'), \
         patch.object(admin_broadcast, "preview_preset", AsyncMock()) as preview:
        await admin.cb_admin_announce_exam_updates(callback)
    draft = preview.await_args.args[2]
    assert draft.activates_subscription_sale and draft.subscription_sale_rate == 0.27
    assert draft.subscription_sale_hours == 48
    assert not tb.access.subscription_sale_active()
    photo, = draft.media
    assert photo.media.path == study_announcements.WINTER_SESSION_IMAGE
    assert photo.media.path.name == 'winter-session-exam.jpg'
    assert photo.caption == text and photo.parse_mode == 'HTML' and not draft.text
    draft.media[0] = photo.model_copy(update={'media': 'preview-file-id'})
    draft = admin_broadcast.unpack_draft(draft.token, admin_broadcast.pack_draft(draft))
    assert draft.subscription_sale_rate == 0.27 and draft.subscription_sale_hours == 48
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
        assert tb.access.subscription_sale_rate() == 0.27
        until = tb.access.subscription_sale_until()
        assert 172790 < until - tb.time.time() <= 172800
        for tier_id, regular in tb.ACTIVE_SUBSCRIPTION_TIERS.items():
            assert tb.access.subscription_price(admin_id, tier_id, 'rubles') == round(regular['price_rub'] * .73)
            assert tb.access.subscription_price(admin_id, tier_id, 'stars') == round(regular['price_stars'] * .73)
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
