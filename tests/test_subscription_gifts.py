"""Exercise the Telegram gift flow and Stars settlement with a fake transport."""

import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.methods import AnswerPreCheckoutQuery, GetChat, SendInvoice, SendMessage
from aiogram.types import Update

from _bootstrap import tb
from handlers import subscription_gifts as ui
from services.payments import gifts

BUYER = 90100001
FRIEND = 90100002
OTHER = 90100003
BOT = {"id": 123456, "first_name": "VMEDA", "is_bot": True}
TIER = 32


async def main():
    before = copy.deepcopy(tb.stats)
    tb.stats["total_users"].update({BUYER, FRIEND, OTHER})
    tb.stats["usernames"]["friend_test"] = FRIEND
    tb.stats["user_username"][str(FRIEND)] = "friend_test"
    tb.stats["user_username"][str(BUYER)] = "gift_sender"
    requests = []

    async def transport(_bot, method, **kwargs):
        requests.append(method)
        if isinstance(method, GetChat):
            assert method.chat_id == FRIEND
            return SimpleNamespace(id=FRIEND, username="friend_test")
        return SimpleNamespace(message_id=len(requests) + 100)

    sender = {"id": BUYER, "first_name": "Gift Sender", "username": "gift_sender", "is_bot": False}
    chat = {"id": BUYER, "type": "private"}
    message = {"message_id": 1, "date": 1797300000, "from": sender, "chat": chat, "text": "Подписки"}

    async def dispatch(**payload):
        requests.clear()
        await tb.dp.feed_update(tb.bot, Update.model_validate({"update_id": 1, **payload}))
        return list(requests)

    async def click(data):
        return await dispatch(callback_query={"id": "test-gift", "data": data, "from": sender,
                                              "message": message, "chat_instance": "gift"})

    async def reply(text):
        prompt = {"message_id": ui.drafts[BUYER].prompt_id, "date": 1797300000, "from": BOT,
                  "chat": chat, "text": "Ответь"}
        return await dispatch(message={**message, "text": text, "reply_to_message": prompt})

    with patch.object(tb.bot.session, "make_request", AsyncMock(side_effect=transport)):
        assert "gift:start" in [b.callback_data for row in tb.get_subscription_course_picker_keyboard().inline_keyboard for b in row]
        await click("gift:start")
        await reply("@friend_test")
        draft = ui.drafts[BUYER]
        assert draft.recipient_id == FRIEND
        await click(f"gift:tier:{draft.token}:{TIER}")
        await reply("С днём рождения! <b>♥</b>")
        await click(f"gift:pay:{draft.token}:stars")
        invoice = next(method for method in requests if isinstance(method, SendInvoice))
        assert invoice.chat_id == BUYER and invoice.currency == "XTR"
        assert "<b>" not in invoice.payload
        await click(f"gift:pay:{draft.token}:stars")
        second_invoice = next(method for method in requests if isinstance(method, SendInvoice))
        assert second_invoice.payload == invoice.payload
        try:
            await gifts.reserve(
                tb, draft.token, buyer_id=BUYER, recipient_id=FRIEND, tier_id=TIER,
                subject=None, note=draft.note, method="codeepay", amount=gifts.price(tb, TIER, "codeepay"),
            )
        except ValueError:
            pass
        else:
            raise AssertionError("A gift with an issued Stars invoice must not open a second payment method")
        query = {"id": "pay-gift-test", "from": sender, "currency": "XTR",
                 "total_amount": invoice.prices[0].amount, "invoice_payload": invoice.payload}
        rejected = await dispatch(pre_checkout_query={**query, "from": {**sender, "id": OTHER}})
        assert any(isinstance(method, AnswerPreCheckoutQuery) and not method.ok for method in rejected)
        approved = await dispatch(pre_checkout_query=query)
        assert any(isinstance(method, AnswerPreCheckoutQuery) and method.ok for method in approved)
        paid = {"currency": "XTR", "total_amount": invoice.prices[0].amount, "invoice_payload": invoice.payload,
                "telegram_payment_charge_id": "test-gift-stars", "provider_payment_charge_id": ""}
        event = {"message_id": 2, "date": 1797300000, "from": sender, "chat": chat, "successful_payment": paid}
        # A renamed username never changes where an already confirmed invoice grants access.
        tb.stats["usernames"]["friend_test"] = OTHER
        deliveries = await dispatch(message=event)
        recipient = next(method for method in deliveries if isinstance(method, SendMessage) and method.chat_id == FRIEND)
        assert "@gift_sender" in recipient.text and "&lt;b&gt;♥&lt;/b&gt;" in recipient.text
        assert tb.get_subscription(BUYER) is None and tb.get_subscription(OTHER) is None
        assert tb.get_subscription(FRIEND)["tier"] == TIER
        expiry = tb.get_subscription(FRIEND)["expires"]
        assert not await dispatch(message=event)
        assert expiry == tb.get_subscription(FRIEND)["expires"]

        prior = copy.deepcopy(tb.get_subscription(FRIEND))
        try:
            gifts.check_offer(tb, BUYER, FRIEND, 31, None)
        except ValueError:
            pass
        else:
            raise AssertionError("A gift must not replace the friend's active different plan")
        assert tb.get_subscription(FRIEND) == prior

    tb.stats = before
    print("GIFT BOT FLOW, STARS BINDING AND SINGLE GRANT PASSED")


asyncio.run(main())
