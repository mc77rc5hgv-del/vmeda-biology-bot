"""Mocked Telegram delivery; isolated statistics from _bootstrap."""
import asyncio
import copy
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from _bootstrap import tb
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.methods import SendPhoto
from aiogram.types import Message
from services import admin_broadcast as b
from services import study_announcements as study
from services import vpn_announcement

ADMIN = next(iter(tb.ADMIN_IDS))


def message(mid, *, kind=None, caption=None, group=None, user=ADMIN, text=None):
    data = dict(message_id=mid, date=1700000000, chat={'id':user,'type':'private'},
                from_user={'id':user,'is_bot':False,'first_name':'Admin'}, media_group_id=group)
    if text is not None:
        data['text'] = text
    if kind == 'photo':
        data['photo'] = [{'file_id':f'photo-{mid}', 'file_unique_id':str(mid),'width':100,'height':100}]
    if kind == 'video':
        data['video'] = {'file_id':f'video-{mid}','file_unique_id':str(mid),'width':100,'height':100,'duration':1}
    if caption:
        data['caption'] = caption
    return Message.model_validate(data)


async def main():
    mocked = SimpleNamespace(send_message=AsyncMock(),send_photo=AsyncMock(),send_video=AsyncMock(),send_media_group=AsyncMock())
    tb.bot = mocked
    b.ALBUM_DELAY = 0.01
    b.drafts.clear(); b.albums.clear(); tb.ADMIN_PENDING.clear()
    original = copy.deepcopy(tb.stats)
    tb.stats['total_users'] = {111, 222, 333, 444}
    tb.stats['subscriptions'] = {
        '111': {'tier': 31, 'expires': tb.time.time() + 3600},
        '222': {'tier': 21, 'expires': None},
        '333': {'tier': 21, 'expires': tb.time.time() - 1},
    }
    tb.stats['exam_trial_access']['444'] = tb.time.time() + 3600
    # Photo and video captions remain attached; no extra text message to recipients.
    photo = b.build_draft([message(1,kind='photo',caption='Фото & текст')])
    await b.deliver(mocked,10,photo)
    assert mocked.send_photo.await_args.args == (10,'photo-1')
    assert mocked.send_photo.await_args.kwargs['caption'] == 'Фото &amp; текст'
    assert not mocked.send_message.called
    video = b.build_draft([message(2,kind='video',caption='/broadcast Видео')])
    await b.deliver(mocked,10,video)
    assert mocked.send_video.await_args.kwargs['caption'] == 'Видео'
    mixed = b.build_draft([message(4,kind='video'),message(3,kind='photo',caption='/broadcast Альбом')])
    await b.deliver(mocked,10,mixed)
    assert [m.type for m in mocked.send_media_group.await_args.kwargs['media']] == ['photo','video']
    assert mixed.media[0].caption == 'Альбом'
    assert mixed.media[1].caption is None
    # Reject excessive UTF-16 captions before sending; keep the draft editable.
    try:
        b.build_draft([message(1,kind='photo',caption='🙂'*513)])
        raise AssertionError('Oversized caption accepted')
    except ValueError:
        pass
    # A part arriving before the command caption is still included, exactly once.
    previews = []
    async def capture(tb_,source,messages,override=None):
        previews.append(b.build_draft(messages,override))
    with patch.object(b,'preview',capture):
        assert not await b.receive(tb,message(8,kind='video',group='album'))
        await b.receive(tb,message(7,kind='photo',caption='/broadcast Подпись',group='album'),command=True)
        await b.receive(tb,message(8,kind='video',group='album'))
        await asyncio.sleep(0.03)
        assert len(previews)==1 and len(previews[0].media)==2
        assert previews[0].media[0].caption=='Подпись'
        await b.receive(tb,message(9,kind='photo',caption='/broadcast Отмена',group='cancel'),command=True)
        tb.ADMIN_PENDING.pop(ADMIN,None)
        await asyncio.sleep(0.03)
        assert len(previews)==1
    # Non-admin commands/callbacks never send or obtain a draft.
    outsider = 987654321
    assert not await b.receive(tb,message(10,kind='photo',user=outsider),command=True)
    assert outsider not in b.drafts and outsider not in tb.ADMIN_PENDING
    status=SimpleNamespace(chat=SimpleNamespace(id=ADMIN, type="private"), answer=AsyncMock())
    cb=SimpleNamespace(from_user=SimpleNamespace(id=outsider),data='admin_broadcast_go:x',message=status,answer=AsyncMock())
    await b.confirm(tb,cb)
    assert cb.answer.await_args.kwargs['show_alert'] is True
    # Preset photos are previewed only to the admin; buttons and text follow the album.
    from services.badge_announcement import build_preset, PHOTOS
    from aiogram.types import FSInputFile
    preset = build_preset()
    assert len(PHOTOS) == 2 and all(path.is_file() for path in PHOTOS)
    assert all(isinstance(item.media, FSInputFile) for item in preset.media)
    assert '530' in preset.text and '430' in preset.text and '6450' in preset.text
    assert preset.reply_markup.inline_keyboard[0][0].callback_data == 'badges:menu'
    assert preset.reply_markup.inline_keyboard[1][0].url == 'https://t.me/vmeda_helper'
    menu = tb.get_admin_announcements_keyboard()
    assert any(button.callback_data == 'admin_announce_badges_confirm' for row in menu.inline_keyboard for button in row)
    for method in vars(mocked).values():
        method.reset_mock()
    mocked.send_media_group.return_value = [message(20, kind='photo'), message(21, kind='photo')]
    preview_message = SimpleNamespace(chat=SimpleNamespace(id=ADMIN), answer=AsyncMock())
    before_preview = copy.deepcopy(tb.stats)
    await b.preview_preset(tb, preview_message, preset, ADMIN)
    assert mocked.send_media_group.await_count == 1
    assert mocked.send_message.await_count == 1
    assert mocked.send_media_group.await_args.args[0] == ADMIN
    assert mocked.send_message.await_args.args[0] == ADMIN
    assert mocked.send_message.await_args.kwargs['reply_markup'] == preset.reply_markup
    assert [item.media for item in preset.media] == ['photo-20', 'photo-21']
    assert b.drafts[ADMIN] is preset and tb.stats == before_preview
    assert not b.jobs and not b.busy
    # An outsider cannot reach even the preset preview, despite forging callback data.
    outsider_cb = SimpleNamespace(from_user=SimpleNamespace(id=outsider), data='admin_announce_badges_confirm',
                                  message=preview_message, answer=AsyncMock())
    count = mocked.send_media_group.await_count
    await tb.admin_handlers.cb_admin_announce_badges_confirm(outsider_cb)
    assert mocked.send_media_group.await_count == count
    assert outsider_cb.answer.await_args.kwargs['show_alert'] is True
    # The exam announcement previews the exact text and buttons in the admin's private chat.
    exam_action = 'admin_announce_exam_updates'
    assert any(button.callback_data == exam_action for row in menu.inline_keyboard for button in row)
    exam_preview = SimpleNamespace(chat=SimpleNamespace(id=ADMIN, type='private'), answer=AsyncMock())
    exam_cb = SimpleNamespace(from_user=SimpleNamespace(id=outsider), data=exam_action,
                              message=exam_preview, answer=AsyncMock())
    mocked.send_message.reset_mock()
    mocked.send_photo.return_value = message(22, kind='photo')
    await tb.admin_handlers.cb_admin_announce_exam_updates(exam_cb)
    assert not mocked.send_message.called and not mocked.send_photo.called and outsider not in b.drafts
    exam_cb.from_user.id = ADMIN
    with patch.object(tb, 'MINIAPP_URL', 'https://example.com/app'):
        await tb.admin_handlers.cb_admin_announce_exam_updates(exam_cb)
    exam = b.drafts[ADMIN]
    shortcuts = [[button.callback_data for button in row] for row in exam.reply_markup.inline_keyboard]
    assert shortcuts[:4] == [[f'announce_offer:{tier}'] for tier in study.OFFER_TIER_IDS]
    assert shortcuts[4] == ['announce_offer:28']
    assert exam.reply_markup.inline_keyboard[4][0].style == 'danger'
    assert exam.reply_markup.inline_keyboard[5][0].url == 'https://t.me/vmeda_examen_bot'
    assert exam.reply_markup.inline_keyboard[6][0].web_app.url == 'https://example.com/app'
    assert exam.reply_markup.inline_keyboard[2][0].style == 'primary'
    assert exam.reply_markup.inline_keyboard[3][0].style == 'success'
    assert exam.media[0].caption == study.winter_session_text() and exam.text == ''
    assert exam.media[0].media == 'photo-22'
    assert 24 in tb.ACTIVE_SUBSCRIPTION_TIERS
    assert sum(len(part['questions']) for part in tb.ANATOMY_EXAM_TEST_PARTS) == 1073
    assert mocked.send_photo.await_args.args[0] == ADMIN
    assert mocked.send_photo.await_args.kwargs['reply_markup'] == exam.reply_markup
    assert not mocked.send_message.called
    assert mocked.send_media_group.await_count == count
    def buttons(call):
        return {button.callback_data: button.text for row in call.kwargs['reply_markup'].inline_keyboard
                for button in row}
    controls = buttons(exam_preview.answer.await_args)
    assert controls['admin_broadcast_edit:all:' + exam.token].startswith('✅')
    assert controls['admin_broadcast_go:' + exam.token].endswith('4')
    # Switching a photo preset refreshes only the private controls and retires the old send button.
    exam_preview.edit_text = AsyncMock()
    exam_cb.data = 'admin_broadcast_edit:unsubscribed:' + exam.token
    await tb.admin_handlers.cb_admin_broadcast_edit(exam_cb)
    filtered = b.drafts[ADMIN]
    controls = buttons(exam_preview.edit_text.await_args)
    assert filtered.exclude_subscribers and filtered.token != exam.token
    assert controls['admin_broadcast_edit:unsubscribed:' + filtered.token].startswith('✅')
    assert controls['admin_broadcast_go:' + filtered.token].endswith('2')
    assert mocked.send_photo.await_count == 1 and not mocked.send_message.called
    assert filtered.reply_markup == exam.reply_markup and filtered.media == exam.media
    exam_cb.data = 'admin_broadcast_go:' + exam.token
    await b.confirm(tb, exam_cb)
    assert b.drafts[ADMIN] is filtered and not b.jobs and not b.busy
    exam_cb.data = 'admin_broadcast_edit:all:' + filtered.token
    await b.edit(tb, exam_cb)
    assert not b.drafts[ADMIN].exclude_subscribers
    assert tb.stats == before_preview and not b.jobs and not b.busy

    vpn_action = 'admin_announce_med_vpn'
    assert any(button.callback_data == vpn_action for row in menu.inline_keyboard for button in row)
    exam_cb.data = vpn_action
    await tb.admin_handlers.cb_admin_announce_med_vpn(exam_cb)
    vpn = b.drafts[ADMIN]
    sent_vpn = mocked.send_photo.await_args
    assert sent_vpn.args[0] == ADMIN
    assert sent_vpn.args[1].path == vpn_announcement.IMAGE
    assert vpn.media[0].caption.startswith('<b>Заработай на самом стабильном VPN сервисе</b>')
    assert '10%' in vpn.media[0].caption and not vpn.activates_subscription_sale
    assert [(row[0].text, row[0].url) for row in vpn.reply_markup.inline_keyboard] == [
        ('Пользоваться VPN', 'https://t.me/Medical_vpn_bot?start=plans'),
        ('Заработать на VPN', 'https://t.me/Medical_vpn_bot?start=plans'),
    ]
    assert not b.jobs and not b.busy

    # Each text template enters the same editor with its own public navigation.
    for key in ('support', 'subscription', 'anatomy', 'anatomy_exam', 'anatomy_latin', 'ai', 'rollcall'):
        exam_cb.data = f'admin_announce_{key}_confirm'
        with patch.object(tb, 'ai_provider_available', return_value=True):
            await getattr(tb, f'cb_admin_announce_{key}_confirm')(exam_cb)
        template = b.drafts[ADMIN]
        assert template.text == getattr(tb, f'get_{key}_announcement_text')()
        assert template.reply_markup == getattr(tb, f'get_{key}_announcement_keyboard')()
        controls = exam_preview.answer.await_args.kwargs['reply_markup'].inline_keyboard
        assert f'admin_broadcast_edit:media:{template.token}' in [button.callback_data for row in controls for button in row]
    exam_cb.data = 'admin_announce_subscription_confirm'
    await tb.cb_admin_announce_subscription_confirm(exam_cb)
    exam = b.drafts[ADMIN]

    def incoming(mid, *, text=None, kind=None, group=None):
        source = message(mid, text=text, kind=kind, group=group)
        return SimpleNamespace(
            message_id=mid, chat=source.chat, from_user=source.from_user, text=source.text, html_text=source.html_text,
            media_group_id=source.media_group_id, photo=source.photo, video=source.video, answer=AsyncMock(),
        )

    exam_cb.data = f'admin_broadcast_edit:text:{exam.token}'
    await tb.admin_handlers.cb_admin_broadcast_edit(exam_cb)
    exam_cb.data = f'admin_broadcast_go:{exam.token}'
    await b.confirm(tb, exam_cb)
    assert not b.jobs and b.drafts[ADMIN] is exam
    await tb.handle_admin_pending_action(incoming(24, text='Обновлённый текст & детали'))
    edited = b.drafts[ADMIN]
    assert edited.text == 'Обновлённый текст &amp; детали'
    assert edited.reply_markup == exam.reply_markup and edited.token != exam.token
    await b.confirm(tb, exam_cb)
    assert not b.jobs
    exam_cb.data = f'admin_broadcast_edit:media:{edited.token}'
    await b.edit(tb, exam_cb)
    await tb.handle_admin_broadcast_media(incoming(25, kind='video'))
    with_video = b.drafts[ADMIN]
    assert [item.media for item in with_video.media] == ['video-25']
    assert mocked.send_video.await_args.args == (ADMIN, 'video-25')
    assert mocked.send_message.await_args.kwargs['reply_markup'] == exam.reply_markup

    exam_cb.data = f'admin_broadcast_edit:media:{with_video.token}'
    await b.edit(tb, exam_cb)
    mocked.send_media_group.return_value = [message(25, kind='video'), message(26, kind='photo'), message(27, kind='video')]
    await tb.handle_admin_broadcast_media(incoming(27, kind='video', group='edited'))
    await tb.handle_admin_broadcast_media(incoming(26, kind='photo', group='edited'))
    await asyncio.sleep(0.04)
    complete = b.drafts[ADMIN]
    assert [item.media for item in complete.media] == ['video-25', 'photo-26', 'video-27']
    assert complete.reply_markup == exam.reply_markup and complete.text == edited.text
    exam_cb.data = f'admin_broadcast_edit:media:{complete.token}'
    await b.edit(tb, exam_cb)
    oversized = incoming(28, kind='photo')
    await b.apply_edit(tb, oversized, [oversized] * 8, tb.ADMIN_PENDING[ADMIN])
    assert b.drafts[ADMIN] is complete and oversized.answer.await_count == 1
    exam_cb.data = f'admin_broadcast_edit:back:{complete.token}'
    await b.edit(tb, exam_cb)
    complete = b.drafts[ADMIN]
    assert len(complete.media) == 3
    await b.deliver(mocked, 111, complete)
    assert mocked.send_media_group.await_args.args == (111,)
    assert mocked.send_message.await_args.args == (111, complete.text)
    assert mocked.send_message.await_args.kwargs['reply_markup'] == exam.reply_markup
    exam_cb.data = f'admin_broadcast_edit:clear:{complete.token}'
    await b.edit(tb, exam_cb)
    cleared = b.drafts[ADMIN]
    assert not cleared.media and cleared.reply_markup == complete.reply_markup and cleared.text == complete.text
    exam_cb.data = f'admin_broadcast_go:{complete.token}'
    await b.confirm(tb, exam_cb)
    assert not b.jobs
    exam_cb.data = f'admin_broadcast_go:{cleared.token}'
    with patch.object(b, 'send_all', AsyncMock()) as sent:
        await b.confirm(tb, exam_cb)
        await b.confirm(tb, exam_cb)
        await asyncio.gather(*b.jobs)
        assert sent.await_count == 1 and sent.await_args.args[2] is cleared
    b.busy = False
    assert tb.stats == before_preview

    # Text-stage rate limiting must not resend the two photos.
    mocked.send_media_group.reset_mock(); mocked.send_message.reset_mock()
    mocked.send_message.side_effect = [TelegramRetryAfter(method=SendPhoto(chat_id=111,photo='photo'),message='Retry',retry_after=0),None]
    async def instant(_): pass
    with patch.object(b.asyncio, 'sleep', instant):
        await b.deliver(mocked,111,preset)
    assert mocked.send_media_group.await_count == 1 and mocked.send_message.await_count == 2
    # Even persistent throttling never replays a delivered album through send_all's retry.
    mocked.send_media_group.reset_mock(); mocked.send_message.reset_mock()
    mocked.send_message.side_effect = TelegramRetryAfter(method=SendPhoto(chat_id=111,photo='photo'),message='Retry',retry_after=0)
    with patch.object(b.asyncio, 'sleep', instant), patch.object(tb, 'safe_edit_text', AsyncMock()), patch.object(tb, 'save_stats', Mock()):
        journal = b.Journal(tb.STATS_DIR)
        partial = replace(preset, token=b.secrets.token_hex(8), media=mixed.media)
        journal.create(partial.token, ADMIN, b.pack_draft(partial), (111, 555, 666))
        journal.checkpoint(partial.token, 555, 0, 'sent')
        journal.checkpoint(partial.token, 666, 0, 'in_flight')
        await b.send_all(tb, status, partial, journal)
        assert mocked.send_media_group.await_count == 1 and mocked.send_message.await_count == 2
        assert journal.counts(partial.token) == {'in_flight': 1, 'sent': 1, 'temporary': 1}
        mocked.send_message.side_effect = None
        restarted = b.Journal(tb.STATS_DIR)
        stored = restarted.campaign(partial.token, ADMIN)
        assert restarted.campaign(partial.token, ADMIN + 1) is None
        await b.send_all(tb, status, b.unpack_draft(partial.token, stored['draft']), restarted, resume=True)
        assert restarted.counts(partial.token) == {'sent': 2, 'uncertain': 1}
        assert mocked.send_media_group.await_count == 1 and mocked.send_message.await_count == 3
    tb.stats.clear(); tb.stats.update(copy.deepcopy(before_preview))
    # Payment admins can confirm a ready-made badge ad, but not arbitrary broadcasts.
    payment_admin = 7654321
    payment_cb = SimpleNamespace(from_user=SimpleNamespace(id=payment_admin),message=status,
                                 data='admin_broadcast_go:' + preset.token,answer=AsyncMock())
    with patch.object(tb, 'is_payment_admin', lambda uid: uid == payment_admin):
        b.drafts[payment_admin] = photo
        await b.confirm(tb, payment_cb)
        assert payment_cb.answer.await_args.kwargs['show_alert'] is True
        b.drafts[payment_admin] = replace(preset, media=mixed.media)
        done_preset = AsyncMock()
        with patch.object(b, 'send_all', done_preset):
            await b.confirm(tb, payment_cb)
            await b.confirm(tb, payment_cb)
            await asyncio.gather(*b.jobs)
            assert done_preset.await_count == 1
    b.busy = False
    b.drafts.clear()

    # The two new templates preview the messages and buttons only to the admin.
    assert [row[0].callback_data for row in menu.inline_keyboard[:3]] == [
        'admin_announce_anatomy_campaign', 'admin_announce_study_offers', 'admin_announce_study_trial',
    ]
    exam_cb.data = 'admin_announce_study_offers'
    await tb.admin_handlers.cb_admin_announce_study(exam_cb)
    offers = b.drafts[ADMIN]
    assert '<b>' in offers.text and '<i>' in offers.text
    assert all(f'{price} ⭐' in offers.text for price in (149, 449, 599, 1290))
    assert mocked.send_message.await_args.args == (ADMIN, offers.text)
    *offer_rows, miniapp_row = offers.reply_markup.inline_keyboard
    assert miniapp_row == tb.get_miniapp_keyboard().inline_keyboard[0]
    assert miniapp_row[0].web_app.url == tb.MINIAPP_URL
    assert not miniapp_row[0].url and not miniapp_row[0].callback_data
    for price, tier_id, row in zip((149, 449, 599, 1290), study.OFFER_TIER_IDS, offer_rows, strict=True):
        button = row[0]
        assert str(price) in button.text and button.callback_data == f'announce_offer:{tier_id}'
        checkout = SimpleNamespace(from_user=SimpleNamespace(id=outsider), data=button.callback_data,
                                   message=exam_preview, answer=AsyncMock())
        with patch('services.payments.runtime.available', return_value=True), patch.object(tb.time, 'time', return_value=tb.MAR_1_2027_CUTOFF - 7200):
            await tb.cb_sub_tier(checkout)
        text, = exam_preview.answer.await_args.args
        assert tb.SUBSCRIPTION_TIERS[tier_id]['title'] in text
        payment_buttons = exam_preview.answer.await_args.kwargs['reply_markup'].inline_keyboard
        payment_actions = {item.callback_data or '' for row in payment_buttons for item in row}
        assert f'buy_sub_stars:{tier_id}' in payment_actions
        assert f'buy_sub_sbp:{tier_id}' in payment_actions
        assert not any(item.startswith('buy_sub_rubles:') for item in payment_actions)

    exam_cb.data = 'admin_announce_study_trial'
    await tb.admin_handlers.cb_admin_announce_study(exam_cb)
    trial = b.drafts[ADMIN]
    assert '<b>' in trial.text and '<i>' in trial.text and '12 часов' in trial.text
    assert mocked.send_message.await_args.args == (ADMIN, trial.text)
    *trial_rows, trial_miniapp_row = trial.reply_markup.inline_keyboard
    assert trial_miniapp_row == miniapp_row
    assert mocked.send_message.await_args.kwargs['reply_markup'].inline_keyboard[-1] == miniapp_row
    for announcement in (offers, trial):
        await b.deliver(mocked, outsider, announcement)
        assert mocked.send_message.await_args.args == (outsider, announcement.text)
        assert mocked.send_message.await_args.kwargs['reply_markup'].inline_keyboard[-1] == miniapp_row
    trial_buttons = [row[0].callback_data for row in trial_rows]
    assert trial_buttons == ['study_trial:histology', 'study_sample:anatomy_tests:0', 'study_sample:histology:0']
    trial_chat = SimpleNamespace(answer_photo=AsyncMock(), delete=AsyncMock())
    trial_cb = SimpleNamespace(from_user=SimpleNamespace(id=outsider), message=trial_chat, answer=AsyncMock())
    with patch.object(tb, 'safe_edit_text', AsyncMock()) as sample:
        trial_cb.data = trial_buttons[1]
        await tb.cb_study_sample(trial_cb)
        assert 'Пример 1 из 3' in sample.await_args.args[1]
    trial_cb.data = trial_buttons[2]
    await tb.cb_study_sample(trial_cb)
    assert 'Пример 1 из 1' in trial_chat.answer_photo.await_args.kwargs['caption']
    assert str(outsider) not in tb.stats['exam_trial_access']
    trial_cb.data = trial_buttons[0]
    with patch.object(tb, 'save_stats', Mock()), patch.object(tb, 'cb_histology_menu', AsyncMock()) as content:
        await tb.cb_study_trial(trial_cb)
        expires = tb.stats['exam_trial_access'][str(outsider)]
        await tb.cb_study_trial(trial_cb)
        assert tb.stats['exam_trial_access'].pop(str(outsider)) == expires
    assert content.await_count == 2 and abs(expires - tb.time.time() - 12 * 3600) < 5
    assert not b.jobs and not b.busy and tb.stats == before_preview

    # A custom photo broadcast keeps its caption and uses admin-configured actions and URLs.
    custom = incoming(30, kind='photo')
    tb.ADMIN_PENDING[ADMIN] = {'action': 'broadcast_content'}
    await tb.handle_admin_broadcast_media(custom)
    draft = b.drafts[ADMIN]
    exam_cb.data = f'admin_broadcast_edit:text:{draft.token}'
    await b.edit(tb, exam_cb)
    await tb.handle_admin_pending_action(incoming(31, text='Новый анонс & фото'))
    draft = b.drafts[ADMIN]
    assert not draft.text and draft.media[0].caption == 'Новый анонс &amp; фото'
    exam_cb.data = f'admin_broadcast_edit:buttons:{draft.token}'
    await b.edit(tb, exam_cb)
    for invalid in ('Заголовок без разделителя', 'Админ | admin_panel', 'Ссылка | https://name@vmeda.example'):
        bad = incoming(32, text=invalid)
        await tb.handle_admin_pending_action(bad)
        assert bad.answer.await_count == 1 and b.drafts[ADMIN] is draft
    await tb.handle_admin_pending_action(incoming(33, text='Оплатить тесты | тесты\nМатериалы | https://t.me/vmeda_helper'))
    draft = b.drafts[ADMIN]
    assert [row[0].callback_data for row in draft.reply_markup.inline_keyboard] == ['announce_offer:31', None]
    assert draft.reply_markup.inline_keyboard[1][0].url == 'https://t.me/vmeda_helper'
    assert mocked.send_photo.await_args.args == (ADMIN, 'photo-30')
    assert mocked.send_photo.await_args.kwargs['reply_markup'] == draft.reply_markup
    exam_cb.data = f'admin_broadcast_edit:buttons:{draft.token}'
    await b.edit(tb, exam_cb)
    await tb.handle_admin_pending_action(incoming(34, text='без кнопок'))
    assert b.drafts[ADMIN].reply_markup is None and 'reply_markup' not in mocked.send_photo.await_args.kwargs
    assert not b.jobs and tb.stats == before_preview

    # "All" still reaches subscribers. In filtered mode only the expired and trial users qualify.
    with patch.object(tb, 'safe_edit_text', AsyncMock()), patch.object(tb, 'save_stats', Mock()), \
            patch.object(b.asyncio, 'sleep', instant):
        for exclude, expected in ((False, [111, 222, 333, 444]), (True, [333, 444])):
            sample = replace(photo, token=b.secrets.token_hex(8), exclude_subscribers=exclude)
            b.drafts[ADMIN] = sample
            exam_cb.data = 'admin_broadcast_go:' + sample.token
            mocked.send_photo.reset_mock()
            await b.confirm(tb, exam_cb)
            await asyncio.gather(*b.jobs)
            assert [call.args[0] for call in mocked.send_photo.await_args_list] == expected
        # A subscription can start while Telegram is asking the bot to wait before retrying.
        async def subscribe_during_wait(_):
            tb.stats['subscriptions']['333']['expires'] = None
        retry = replace(photo, token=b.secrets.token_hex(8), exclude_subscribers=True)
        journal.create(retry.token, ADMIN, b.pack_draft(retry), [333])
        limited = TelegramRetryAfter(method=SendPhoto(chat_id=333, photo='photo'), message='Retry', retry_after=0)
        with patch.object(b.asyncio, 'sleep', subscribe_during_wait), \
                patch.object(mocked, 'send_photo', AsyncMock(side_effect=limited)) as attempt:
            await b.send_all(tb, status, retry, journal)
            assert attempt.await_count == 1 and journal.counts(retry.token) == {'subscribed': 1}
    tb.stats.clear(); tb.stats.update(copy.deepcopy(before_preview))

    # A filtered custom campaign keeps its audience during edits and after restarting the worker.
    b.drafts[ADMIN] = draft
    exam_cb.data = f'admin_broadcast_edit:unsubscribed:{draft.token}'
    await b.edit(tb, exam_cb)
    filtered = b.drafts[ADMIN]
    exam_cb.data = f'admin_broadcast_edit:text:{filtered.token}'
    await b.edit(tb, exam_cb)
    await tb.handle_admin_pending_action(incoming(35, text='Изменённая подпись'))
    filtered = b.drafts[ADMIN]
    assert filtered.exclude_subscribers and set(b.recipients_for(tb, filtered)) == {333, 444}
    legacy = json.loads(b.pack_draft(filtered))
    legacy.pop('exclude_subscribers')
    assert not b.unpack_draft('old', json.dumps(legacy)).exclude_subscribers
    tb.stats['subscriptions']['333']['expires'] = None  # Purchased after preview.
    exam_cb.data = f'admin_broadcast_go:{filtered.token}'
    with patch.object(b, 'send_all', AsyncMock()) as sent:
        await b.confirm(tb, exam_cb)
        await asyncio.gather(*b.jobs)
        journal = sent.await_args.args[3]
        assert [row['user_id'] for row in journal.recipients(filtered.token)] == [444]
    b.busy = False
    tb.stats['subscriptions']['444'] = {'tier': 31, 'expires': None}
    mocked.send_photo.reset_mock()
    with patch.object(tb, 'safe_edit_text', AsyncMock()) as summary, patch.object(tb, 'save_stats', Mock()):
        exam_cb.data = 'admin_broadcast_resume:' + filtered.token
        await b.show_reports(tb, exam_cb, resume=True)
        await asyncio.gather(*b.jobs)
        assert not mocked.send_photo.called
        assert journal.counts(filtered.token) == {'subscribed': 1}
        assert 'Пропущено из-за действующей подписки: 1' in summary.await_args.args[1]
    # No empty campaign, discount activation or silent fallback to the full list.
    empty = replace(filtered, token=b.secrets.token_hex(8), activates_subscription_sale=True)
    b.drafts[ADMIN] = empty
    exam_cb.data = 'admin_broadcast_go:' + empty.token
    with patch.object(tb, 'save_stats', Mock()) as saved:
        await b.confirm(tb, exam_cb)
        assert not saved.called and not b.jobs and not b.busy
        assert b.drafts[ADMIN] is empty and journal.campaign(empty.token, ADMIN) is None
    tb.stats.clear(); tb.stats.update(copy.deepcopy(before_preview))

    # Rate limits retry the same recipient; failures never remove users/data.
    tb.stats['total_users'] = {111, 222, 333, 444, 555}
    tb.stats['blocked_users'] = {'555': {'admin_id': ADMIN}}
    before = copy.deepcopy(tb.stats)
    attempts = []
    async def simulated(uid, *_args, **_kwargs):
        attempts.append(uid)
        method = SendPhoto(chat_id=uid, photo='photo')
        if uid == 111 and attempts.count(uid) == 1:
            raise TelegramRetryAfter(method=method, message='Retry', retry_after=0)
        if uid == 222:
            raise TelegramForbiddenError(method=method, message='bot was blocked by the user')
        if uid == 333:
            raise TelegramBadRequest(method=method, message='chat not found')
        if uid == 444:
            raise TelegramForbiddenError(method=method, message='user is deactivated')
    edit = AsyncMock()
    journal = b.Journal(tb.STATS_DIR)
    journal.create(photo.token, ADMIN, b.pack_draft(photo), tb.stats['total_users'])
    with patch.object(mocked, 'send_photo', simulated), patch.object(b.asyncio, 'sleep', instant), patch.object(tb, 'safe_edit_text', edit), patch.object(tb, 'save_stats', Mock()) as persisted:
        await b.send_all(tb, status, photo, journal)
        persisted.assert_called_once()
    assert attempts == [111, 111, 222, 333, 444]
    assert journal.counts(photo.token) == {'sent': 1, 'blocked': 1, 'unavailable': 1, 'deactivated': 1, 'vmeda_blocked': 1}
    assert 'Доставлено: 1 из 5' in edit.await_args.args[1]
    assert 'Бот заблокирован пользователем: 1' in edit.await_args.args[1]
    before['broadcast_count'] = before.get('broadcast_count', 0) + 1
    assert tb.stats == before
    # Confirmation consumes only this admin's token; a duplicate cannot send twice.
    new_photo = replace(photo, token=b.secrets.token_hex(8))
    b.drafts[ADMIN]=new_photo
    cb.from_user.id=ADMIN;cb.data='admin_broadcast_go:'+new_photo.token
    done=AsyncMock()
    with patch.object(b,'send_all',done):
        await b.confirm(tb,cb)
        await b.confirm(tb,cb)
        await asyncio.gather(*b.jobs)
        assert done.await_count==1
    b.busy=False
    tb.stats.clear();tb.stats.update(original)
    print('ALL ADMIN MEDIA BROADCAST TESTS PASSED')


asyncio.run(main())
