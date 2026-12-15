"""The preview does not start the sale; a confirmed photo campaign does."""
import asyncio
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from _bootstrap import tb
from services import admin_broadcast as broadcast
from services import study_announcements as announcement
from web_api.subscriptions import invoice_fields, make_payload, pre_checkout


async def main():
    admin = next(iter(tb.ADMIN_IDS))
    tb.stats['total_users'].add(admin)
    text = announcement.anatomy_test_campaign_text()
    buttons = announcement.anatomy_test_campaign_keyboard().inline_keyboard
    assert broadcast.visible_length(text) <= 1024
    assert [row[0].callback_data for row in buttons[:4]] == [
        f'announce_offer:{tier}' for tier in announcement.OFFER_TIER_IDS]
    assert [134, 404, 539, 1161] == [tb.access.discount_price(tb.SUBSCRIPTION_TIERS[tier]['price_rub'])
                                     for tier in announcement.OFFER_TIER_IDS]
    assert 'билетов' not in text or 'публикации' in text
    assert not tb.access.subscription_sale_active()

    preset_callback = SimpleNamespace(from_user=SimpleNamespace(id=admin),
                                      message=SimpleNamespace(chat=SimpleNamespace(id=admin, type='private')),
                                      answer=AsyncMock())
    with patch.object(broadcast, 'preview_preset', AsyncMock()) as preset_preview:
        await broadcast.preview_text_preset(tb, preset_callback, announcement.anatomy_test_campaign_text,
                                            announcement.anatomy_test_campaign_keyboard,
                                            activates_subscription_sale=True,
                                            photo_path=announcement.ANATOMY_CAMPAIGN_IMAGE)
    preset = preset_preview.await_args.args[2]
    assert preset.media[0].caption == text and not preset.text
    assert preset.media[0].media.path == announcement.ANATOMY_CAMPAIGN_IMAGE
    assert preset.activates_subscription_sale

    draft = broadcast.Draft('campaign-test', text, [], announcement.anatomy_test_campaign_keyboard(),
                            allow_payment_admin=True, activates_subscription_sale=True)
    broadcast.drafts[admin] = draft
    pending = {'action': 'broadcast_edit', 'mode': 'media', 'draft': draft}
    tb.ADMIN_PENDING[admin] = pending
    photo_message = SimpleNamespace(message_id=1, photo=[SimpleNamespace(file_id='test-file-id')],
                                    video=None, html_text=None, text=None, answer=AsyncMock(),
                                    from_user=SimpleNamespace(id=admin))
    with patch.object(broadcast, 'preview_preset', AsyncMock()) as preview:
        await broadcast.apply_edit(tb, photo_message, [photo_message], pending)
    photo_draft = preview.await_args.args[2]
    assert not photo_draft.text and photo_draft.media[0].caption == text
    assert photo_draft.activates_subscription_sale
    assert not tb.access.subscription_sale_active()
    tb.ADMIN_PENDING.pop(admin, None)
    assert broadcast.unpack_draft(draft.token, broadcast.pack_draft(draft)).activates_subscription_sale
    broadcast.drafts[admin] = draft
    status = SimpleNamespace(chat=SimpleNamespace(id=admin, type='private'), answer=AsyncMock())
    callback = SimpleNamespace(from_user=SimpleNamespace(id=admin), data='admin_broadcast_go:' + draft.token,
                               message=status, answer=AsyncMock())
    saved = Future()
    saved.set_result(None)
    class Journal:
        def __init__(self, _):
            pass
        def create(self, *args):
            assert args[0] == draft.token

    with patch.object(broadcast, 'Journal', Journal), patch.object(broadcast, 'send_all', AsyncMock()) as send, \
            patch.object(tb, 'save_stats', return_value=saved):
        await broadcast.confirm(tb, callback)
        await asyncio.gather(*broadcast.jobs)
    assert send.await_count == 1
    assert tb.access.subscription_sale_active()
    until = tb.access.subscription_sale_until()
    assert 86390 < until - tb.time.time() <= 86400
    for tier, expected in zip(announcement.OFFER_TIER_IDS, (134, 404, 539, 1161)):
        assert tb.access.subscription_price(admin, tier, 'rubles') == expected
        assert tb.access.subscription_price(admin, tier, 'stars') == expected
        _, invoice = invoice_fields(tb, admin, tier, None)
        assert invoice['prices'][0]['amount'] == expected
    async def check(amount):
        payload, _ = make_payload(tb, admin, tb.access.ANATOMY_TEST_TIER_ID, None, amount=amount)
        query = SimpleNamespace(invoice_payload=payload, from_user=SimpleNamespace(id=admin),
                                total_amount=amount, currency='XTR', id=f'checkout-{amount}', answer=AsyncMock())
        await pre_checkout(tb, query)
        return query.answer.await_args.kwargs
    assert (await check(149))['ok'] is False
    assert (await check(134))['ok'] is True
    with patch('services.access.time.time', return_value=until + 1):
        assert not tb.access.subscription_sale_active()
        assert tb.access.subscription_price(admin, tb.access.ANATOMY_TEST_TIER_ID, 'rubles') == 149

    # One screenshot is a single Telegram photo with caption and tariff buttons.
    stages = list(broadcast.delivery_stages(SimpleNamespace(send_photo=object()), admin, photo_draft))
    assert len(stages) == 1 and stages[0][2]['reply_markup'] == photo_draft.reply_markup


if __name__ == '__main__':
    asyncio.run(main())
    print('ANATOMY CAMPAIGN PASSED')
