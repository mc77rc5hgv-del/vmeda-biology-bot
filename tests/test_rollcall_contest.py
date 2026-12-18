"""Голосование и закрытый список через настоящий dispatcher и подменённый Telegram."""

import asyncio
import copy
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import Update

from _bootstrap import tb
from handlers.admin import get_admin_announcements_keyboard, get_admin_menu
from services import admin_broadcast, rollcall_contest as store

ADMIN = next(iter(tb.ADMIN_IDS))
ALICE, BOB, ASSISTANT, PAYMENT_ADMIN = 770000001, 770000002, 770000003, 770000004
ENV = {
    "ROLLCALL_CONTEST_ENABLED": "1",
    "ROLLCALL_CONTEST_ID": "winter-test",
    "ROLLCALL_CONTEST_GROUPS": "",
    "ROLLCALL_CONTEST_ENDS_AT": "",
}


def buttons(method):
    return [button for row in method.reply_markup.inline_keyboard for button in row]


async def main():
    def user(uid, username):
        return {"id": uid, "is_bot": False, "first_name": "Test", "username": username}

    def message(uid, username=None, text="Экран бота", group=False, protected=False):
        chat = {"id": -55, "type": "group", "title": "Test"} if group else {"id": uid, "type": "private"}
        return {"message_id": 711, "date": 1797300000, "text": text, "chat": chat,
                "from": user(uid, username), "has_protected_content": protected}

    async def send(**body):
        transport.reset_mock()
        await tb.dp.feed_update(tb.bot, Update.model_validate({"update_id": 1, **body}))
        return [c.args[1] for c in transport.await_args_list]

    async def click(data, uid, username=None, *, group=False, protected=False):
        callback = {"id": "contest", "from": user(uid, username), "chat_instance": "test", "data": data,
                    "message": message(uid, username, group=group, protected=protected)}
        return await send(callback_query=callback)

    before = copy.deepcopy(tb.stats)
    with patch.dict(os.environ, ENV), patch.object(tb.bot.session, "make_request", AsyncMock(return_value=True)) as transport, \
            patch.object(tb, "save_stats"), patch.object(tb, "is_subscribed", AsyncMock(return_value=False)) as member, \
            patch.dict(tb.stats, {"assistant_admins": [ASSISTANT], "payment_admins": [PAYMENT_ADMIN]}):
        contest = store.configured_contest()
        first, second, *remaining = contest.groups
        dentistry = ("25-СТ-31", "25-СТ-32", "25-СТ-33", "25-СТ-34")
        assert len(remaining) == 42 and tuple(contest.groups.values())[-4:] == dentistry
        first_vote, second_vote = (f"rc_vote:{contest.id}:{key}" for key in (first, second))
        admin_group = f"admin_rc_group:{contest.id}:{first}:0"
        old_groups = list(contest.groups.values())
        with patch.dict(os.environ, ROLLCALL_CONTEST_GROUPS=",".join(reversed(old_groups))):
            assert store.configured_contest().groups == contest.groups
        with patch.dict(os.environ, ROLLCALL_CONTEST_ENABLED=""):
            assert store.configured_contest() is None
            assert tuple(store.configured_contest(preview=True).groups.values())[-4:] == dentistry
            announce = "admin_announce_rollcall_contest"
            assert any(button.callback_data == announce
                       for row in get_admin_announcements_keyboard().inline_keyboard for button in row)
            preview = (await click(announce, ADMIN))[-1]
            assert "Предпросмотр" in preview.text and "<b>44</b>" in preview.text
            assert "Зимняя сессия" in preview.text
            assert buttons(preview)[0].url.endswith("?start=rollcall")
            assert [b.callback_data for b in buttons(preview)] == [None, "admin_announcements_menu"]
            assert ADMIN not in admin_broadcast.drafts
            assert isinstance((await click(announce, BOB))[-1], AnswerCallbackQuery)
        with patch.object(admin_broadcast, "preview_text_preset", AsyncMock()) as preset:
            await click("admin_announce_rollcall_contest", ADMIN)
            preset.assert_awaited_once()
            _, _, content, markup = preset.await_args.args
            assert "<b>44</b>" in content() and markup().inline_keyboard[0][0].url.endswith("?start=rollcall")
            with patch.dict(os.environ, ROLLCALL_CONTEST_ENDS_AT="2000-01-01T00:00:00+03:00"):
                assert "Предпросмотр" in (await click("admin_announce_rollcall_contest", ADMIN))[-1].text
            assert preset.await_count == 1
        menu = await click("rollcall_menu", ALICE, "test_student")
        assert isinstance(menu[-1], EditMessageText)
        label_buttons = buttons(menu[-1])
        assert len(label_buttons) == 45
        assert label_buttons[0].text == "25-ЛД-1 · 0"
        assert label_buttons[39].text == "25-ЛД-40 · 0"
        assert tuple(label.text for label in label_buttons[40:44]) == tuple(f"{name} · 0" for name in dentistry)

        card = (await click(label_buttons[0].callback_data, ALICE, "test_student"))[-1]
        assert "Голосов: <b>0</b>" in card.text
        assert buttons(card)[0].callback_data == first_vote
        shared_url = parse_qs(urlsplit(buttons(card)[1].url).query)["url"][0]
        payload = parse_qs(urlsplit(shared_url).query)["start"][0]
        # /start с карточкой конкурса проходит даже при активном черновике бейджа.
        tb.stats["badge_drafts"][str(ALICE)] = {"active": True}
        start = (await send(message=message(ALICE, "test_student", text=f"/start {payload}")))[-1]
        assert isinstance(start, SendMessage) and "25-ЛД-1" in start.text
        assert ALICE in tb.stats["total_users"] and member.await_count == 0
        assert tb.stats["badge_drafts"].pop(str(ALICE)) == {"active": True}
        assert store.counts(tb.STATS_DIR, contest.id) == {}

        done = await click(first_vote, ALICE, "test_student")
        assert "засчитан" in done[0].text and "Голосов: <b>1</b>" in done[-1].text
        assert not any(b.callback_data == first_vote for b in buttons(done[-1]))
        for replay in (first_vote, second_vote):
            result = await click(replay, ALICE, "test_student")
            assert "уже учтён" in result[0].text
        await click(first_vote, BOB)
        await click(second_vote, ALICE, "test_student", group=True)
        assert store.counts(tb.STATS_DIR, contest.id) == {first: 2}
        assert isinstance((await click("rollcall_confirm:1:770000002", ADMIN))[-1], AnswerCallbackQuery)
        assert tb.stats["rollcall_confirmed"] == before["rollcall_confirmed"]
        assert tb.stats["temporary_access"] == before["temporary_access"]

        # Проверяем защиту списка и пагинации при прямом вызове callback.
        for uid, group in [(BOB, False), (ASSISTANT, False), (PAYMENT_ADMIN, False), (ADMIN, True)]:
            for route in ("admin_rollcall", admin_group):
                result = await click(route, uid, group=group)
                assert len(result) == 1 and isinstance(result[0], AnswerCallbackQuery)
        assert any(button.callback_data == "admin_rollcall"
                   for row in get_admin_menu().inline_keyboard for button in row)
        admin_menu = (await click("admin_rollcall", ADMIN))[-1]
        assert buttons(admin_menu)[0].text == "25-ЛД-1 · 2"
        roster = (await click(admin_group, ADMIN))[-1]
        assert isinstance(roster, SendMessage) and roster.protect_content
        assert "@test_student" in roster.text and f'tg://user?id={BOB}' in roster.text

        for uid in range(BOB + 10, BOB + 26):
            assert store.cast_vote(tb.STATS_DIR, contest, first, uid)
        roster = (await click(admin_group, ADMIN))[-1]
        next_page = next(button.callback_data for button in buttons(roster) if button.text == "Далее →")
        next_result = (await click(next_page, ADMIN, protected=True))[-1]
        assert isinstance(next_result, EditMessageText) and "Страница 2 из 2" in next_result.text
        assert "18." in next_result.text and "@test_student" not in next_result.text

        async def reject_old_edit(bot, method, **kwargs):
            if isinstance(method, EditMessageText):
                raise TelegramBadRequest(method=method, message="message can't be edited")
            return True

        transport.side_effect = reject_old_edit
        fallback = (await click(next_page, ADMIN, protected=True))[-1]
        transport.side_effect = None
        assert isinstance(fallback, SendMessage) and fallback.protect_content

        with patch.dict(os.environ, ROLLCALL_CONTEST_ENDS_AT="2000-01-01T00:00:00+03:00"):
            denied = await click(first_vote, BOB + 80)
            assert "завершено" in denied[0].text
            assert store.counts(tb.STATS_DIR, contest.id) == {first: 18}
            assert "Проголосовали: <b>18</b>" in (await click(admin_group, ADMIN))[-1].text

        # Два одновременных нажатия в разных группах дают только одну запись.
        race_id = BOB + 100
        results = await asyncio.gather(*(asyncio.to_thread(store.cast_vote, tb.STATS_DIR, contest, key, race_id)
                                         for key in (first, second)))
        assert sorted(results) == [False, True]
        assert sum(store.counts(tb.STATS_DIR, contest.id).values()) == 19
        closed = store.Contest(contest.id, contest.groups, datetime(2000, 1, 1, tzinfo=timezone.utc))
        assert store.cast_vote(tb.STATS_DIR, closed, first, race_id + 1) is None
        assert store.counts(tb.STATS_DIR, "different-contest") == {}
        assert (Path(tb.STATS_DIR) / "rollcall_votes.sqlite3").is_file()
        assert tb.stats["subscriptions"] == before["subscriptions"]

    print("GROUP CONTEST AND ADMIN ROSTER PASSED")


asyncio.run(main())
