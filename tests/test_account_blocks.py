"""Block access across the Dispatcher, Telegram delivery and admin workflow."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from _bootstrap import tb
from aiogram.methods import AnswerPreCheckoutQuery, SendMessage
from aiogram.types import Update
from services.account_blocks import AccountDeliveryBlocked, is_blocked


async def main():
    admin = next(iter(tb.ADMIN_IDS))
    user_id = 987654433
    permissions = tb.admin_handlers
    user = {"id": user_id, "is_bot": False, "first_name": "Learner"}
    incoming = {"message_id": 8, "chat": {"id": user_id, "type": "private"}, "from": user, "date": 1700000000}
    chat = SimpleNamespace(type="private", id=admin)
    message = SimpleNamespace(chat=chat, from_user=SimpleNamespace(id=admin), text="@learner",
                              answer=AsyncMock(), edit_text=AsyncMock())
    admin_query = SimpleNamespace(from_user=message.from_user, message=message, data="admin_account_block",
                                  answer=AsyncMock())
    assert any(btn.callback_data == "admin_account_blocks"
               for row in tb.get_admin_menu().inline_keyboard for btn in row)
    tb.stats["usernames"]["learner"] = user_id
    tb.grant_subscription(user_id, 31, "stars", 149, persist=False)
    subscription = tb.get_subscription(user_id).copy()

    await permissions.cb_admin_account_block_prompt(admin_query)
    with patch.object(tb.bot, "get_chat", AsyncMock(return_value=SimpleNamespace(id=user_id, username="new_name"))):
        await tb.handle_admin_pending_action(message)
    assert tb.ADMIN_PENDING[admin]["action"] == "account_block"
    with patch.object(tb.bot, "get_chat", AsyncMock(return_value=SimpleNamespace(id=user_id, username="learner"))):
        await tb.handle_admin_pending_action(message)
    assert not is_blocked(tb.stats, user_id), "preview changed access"
    confirm_data = message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    admin_query.data = confirm_data
    outsider = SimpleNamespace(from_user=SimpleNamespace(id=user_id), message=message,
                               data=confirm_data, answer=AsyncMock())
    await permissions.cb_admin_account_confirm(outsider)
    assert not is_blocked(tb.stats, user_id)
    await permissions.cb_admin_account_confirm(admin_query)
    assert is_blocked(tb.stats, user_id) and is_blocked(tb.load_stats(), user_id)
    assert tb.get_subscription(user_id) == subscription

    with patch.object(tb.bot.session, "make_request", AsyncMock(return_value=True)) as transport:
        for i, body in enumerate((
            {"message": {**incoming, "text": "/start"}},
            {"message": {**incoming, "text": "/app"}},
            {"message": {**incoming, "text": "Расскажи о тестах"}},
            {"callback_query": {"id": "test", "from": user, "chat_instance": "chat",
                                "message": incoming, "data": "anatomy_exam_test_menu"}},
        ), start=10):
            await tb.dp.feed_update(tb.bot, Update.model_validate({"update_id": i, **body}))
        transport.assert_not_awaited()
        assert user_id not in tb.stats["total_users"]
        await tb.dp.feed_update(tb.bot, Update.model_validate({
            "update_id": 20, "pre_checkout_query": {"id": "test-pay", "from": user,
                "currency": "XTR", "total_amount": 149, "invoice_payload": "test"},
        }))
        query = transport.await_args.args[1]
        assert isinstance(query, AnswerPreCheckoutQuery) and query.ok is False
        transport.reset_mock()
        try:
            await tb.bot(SendMessage(chat_id=user_id, text="Это сообщение не отправляется"))
        except AccountDeliveryBlocked:
            pass
        else:
            raise AssertionError("Blocked outgoing Telegram message was accepted")
        transport.assert_not_awaited()

    admin_query.data = "admin_account_unblock"
    await permissions.cb_admin_account_block_prompt(admin_query)
    message.text = str(user_id)
    await tb.handle_admin_pending_action(message)
    admin_query.data = message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    await permissions.cb_admin_account_confirm(admin_query)
    assert not is_blocked(tb.stats, user_id) and not is_blocked(tb.load_stats(), user_id)
    assert tb.get_subscription(user_id) == subscription
    admin_query.data = "admin_account_block"
    await permissions.cb_admin_account_block_prompt(admin_query)
    message.text = str(admin)
    await tb.handle_admin_pending_action(message)
    assert "защищены" in message.answer.await_args.args[0]
    assert not is_blocked(tb.stats, admin)
    print("Account blocks: admin confirmation, persistence, no bot replies, denied checkout, protected subscriptions and unblock OK")


asyncio.run(main())
