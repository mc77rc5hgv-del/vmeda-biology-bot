"""Administrator-only media drafts. Nothing is sent to users before confirmation."""
import asyncio
import json
import re
import secrets
import time
from dataclasses import dataclass, replace
from datetime import datetime
from html import unescape
from urllib.parse import urlsplit

from aiogram.exceptions import (
    TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError,
    TelegramRetryAfter, TelegramServerError,
)
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, InputMediaVideo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from services.account_blocks import AccountDeliveryBlocked, is_blocked
from services.broadcast_journal import Journal


@dataclass
class Draft:
    token: str
    text: str
    media: list
    reply_markup: InlineKeyboardMarkup | None = None
    allow_payment_admin: bool = False
    activates_subscription_sale: bool = False
    subscription_sale_rate: float | None = None
    exclude_subscribers: bool = False
    subscription_sale_hours: int = 24


drafts: dict[int, Draft] = {}
albums: dict[tuple, dict] = {}
jobs: set = set()
busy = False
ALBUM_DELAY = 1.5
BUTTON_LIMIT = 12
SKIPPED_SUBSCRIBER = object()


def without_command(text):
    return re.sub(r'^/broadcast(?:@[A-Za-z0-9_]+)?(?:\s+|$)', '', text or '', count=1).strip()


def visible_length(text):
    return len(unescape(re.sub(r'<[^>]*>', '', text)).encode('utf-16-le')) // 2


def parse_buttons(raw):
    from services.study_announcements import QUICK_ACTIONS

    rows = []
    if raw.strip().casefold() == 'без кнопок':
        return None
    for line in raw.splitlines():
        if not line.strip():
            continue
        label, _, target = line.partition('|')
        label, target = label.strip(), target.strip()
        if not label or not target or len(label) > 64:
            raise ValueError('Укажи каждую кнопку в формате «Название | Ссылка или действие». Название — до 64 символов.')
        action = QUICK_ACTIONS.get(target.casefold())
        if action:
            button = InlineKeyboardButton(text=label, callback_data=action)
        else:
            try:
                url = urlsplit(target)
                valid = url.scheme == 'https' and url.hostname and not url.username and not url.password
                _ = url.port
            except ValueError:
                valid = False
            if not valid or any(char.isspace() or ord(char) < 32 for char in target) or '\\' in target:
                raise ValueError('Укажи полную HTTPS-ссылку или одно из действий VMEDA из подсказки.')
            button = InlineKeyboardButton(text=label, url=target)
        rows.append([button])
    if not 1 <= len(rows) <= BUTTON_LIMIT:
        raise ValueError(f'Добавь от 1 до {BUTTON_LIMIT} кнопок или напиши «без кнопок».')
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_draft(messages, override=None):
    media = []
    text = ''
    for message in sorted(messages, key=lambda m: m.message_id):
        caption = without_command(message.html_text)
        if message.photo or message.video:
            if override is not None:
                caption = override if not media else ''
            if visible_length(caption) > 1024:
                raise ValueError('Подпись к фото или видео должна быть не длиннее 1024 символов.')
            cls = InputMediaPhoto if message.photo else InputMediaVideo
            file_id = message.photo[-1].file_id if message.photo else message.video.file_id
            media.append(cls(media=file_id, caption=caption or None, parse_mode='HTML'))
        else:
            text = override if override is not None else caption
    if not media and not text:
        raise ValueError('Пришли текст, фото или видео с подписью.')
    if len(media) > 10:
        raise ValueError('В альбоме может быть не больше 10 фото и видео.')
    if not media and visible_length(text) > 4096:
        raise ValueError('Текст сообщения должен быть не длиннее 4096 символов.')
    return Draft(secrets.token_hex(8), text, media)


async def _send_stage(method, args, kwargs, *, skip_subscriber=None):
    for attempt in range(2):
        # Recheck after rate-limit waits as well as on a resumed or multi-message delivery.
        if skip_subscriber and skip_subscriber(args[0]):
            return SKIPPED_SUBSCRIBER
        try:
            return await method(*args, **kwargs)
        except TelegramRetryAfter as exc:
            if attempt:
                raise
            await asyncio.sleep(exc.retry_after + 0.1)


def delivery_stages(bot, chat_id, draft):
    separate_text = bool(draft.media and (draft.text or (len(draft.media) > 1 and draft.reply_markup)))
    if len(draft.media) > 1:
        yield bot.send_media_group, (chat_id,), {'media': draft.media}
    elif draft.media:
        item = draft.media[0]
        method = bot.send_photo if isinstance(item, InputMediaPhoto) else bot.send_video
        kwargs = {'caption': item.caption, 'parse_mode': 'HTML'}
        if draft.reply_markup and not separate_text:
            kwargs['reply_markup'] = draft.reply_markup
        yield method, (chat_id, item.media), kwargs
    if separate_text or not draft.media:
        kwargs = {'parse_mode': 'HTML'}
        if draft.reply_markup:
            kwargs.update(reply_markup=draft.reply_markup, link_preview_options={'is_disabled': True})
        yield bot.send_message, (chat_id, draft.text or 'Открыть ссылки'), kwargs


async def deliver(bot, chat_id, draft):
    messages = []
    for stage, (method, args, kwargs) in enumerate(delivery_stages(bot, chat_id, draft)):
        sent = await _send_stage(method, args, kwargs)
        if stage == 0 and draft.media:
            messages = sent if len(draft.media) > 1 else [sent]
    return messages


def pack_draft(draft):
    return json.dumps({
        'text': draft.text,
        'media': [dict(item.model_dump(mode='json', exclude_unset=True), type=item.type) for item in draft.media],
        'reply_markup': draft.reply_markup.model_dump(mode='json', exclude_unset=True) if draft.reply_markup else None,
        'allow_payment_admin': draft.allow_payment_admin,
        'activates_subscription_sale': draft.activates_subscription_sale,
        'subscription_sale_rate': draft.subscription_sale_rate,
        'exclude_subscribers': draft.exclude_subscribers,
        'subscription_sale_hours': draft.subscription_sale_hours,
    }, ensure_ascii=False)


def unpack_draft(token, data):
    data = json.loads(data)
    media_types = {'photo': InputMediaPhoto, 'video': InputMediaVideo}
    media = [media_types[item['type']].model_validate(item) for item in data['media']]
    markup = InlineKeyboardMarkup.model_validate(data['reply_markup']) if data['reply_markup'] else None
    return Draft(token, data['text'], media, markup, data['allow_payment_admin'],
                 data.get('activates_subscription_sale', False), data.get('subscription_sale_rate'),
                 exclude_subscribers=data.get('exclude_subscribers', False),
                 subscription_sale_hours=data.get('subscription_sale_hours', 24))


async def preview(tb, message, messages, override=None):
    admin_id = message.from_user.id
    if not tb.is_admin(admin_id):
        return
    try:
        draft = build_draft(messages, override)
    except ValueError as exc:
        await message.answer(str(exc))
        return
    await preview_preset(tb, message, draft, admin_id)


def can_confirm(tb, admin_id, draft=None):
    return tb.is_admin(admin_id) or bool(draft and draft.allow_payment_admin and tb.is_payment_admin(admin_id))


def recipients_for(tb, draft):
    users = tb.stats['total_users']
    if not draft.exclude_subscribers:
        return tuple(users)
    return tuple(uid for uid in users if not tb.has_active_subscription(uid))


def preview_controls(tb, admin_id, draft):
    count = len(recipients_for(tb, draft))
    builder = InlineKeyboardBuilder()
    for action, label, selected in (
        ('all', 'Всем пользователям', not draft.exclude_subscribers),
        ('unsubscribed', 'Без действующей подписки', draft.exclude_subscribers),
    ):
        mark = '✅' if selected else '⬜'
        builder.button(text=f'{mark} {label}', callback_data=f'admin_broadcast_edit:{action}:{draft.token}')
    builder.button(text=f'📤 Отправить · {count}', style='success', callback_data='admin_broadcast_go:' + draft.token)
    builder.button(text='Редактировать текст', callback_data=f'admin_broadcast_edit:text:{draft.token}')
    if tb.is_admin(admin_id):
        builder.button(text='Настроить кнопки' if draft.reply_markup else 'Добавить кнопки',
                       callback_data=f'admin_broadcast_edit:buttons:{draft.token}')
    builder.button(text='Добавить фото или видео', callback_data=f'admin_broadcast_edit:media:{draft.token}')
    if draft.media:
        builder.button(text='Удалить вложения', callback_data=f'admin_broadcast_edit:clear:{draft.token}')
    builder.button(text='❌ Отмена', callback_data='admin_broadcast_cancel:' + draft.token)
    builder.adjust(1)
    button_count = sum(map(len, draft.reply_markup.inline_keyboard)) if draft.reply_markup else 0
    text = (f'Предпросмотр анонса · получателей: {count}\n'
            f'Кнопок: {button_count} · Вложений: {len(draft.media)} из 10\n\n'
            'Кому отправить?')
    return text, builder.as_markup()


async def preview_text_preset(tb, callback, text, keyboard, *, activates_subscription_sale=False,
                              subscription_sale_rate=None, subscription_sale_hours=24, photo_path=None):
    user_id = callback.from_user.id
    if not (tb.is_admin(user_id) or tb.is_payment_admin(user_id)):
        await callback.answer('Нет доступа', show_alert=True)
        return
    if getattr(getattr(callback.message, 'chat', None), 'type', None) != 'private':
        await callback.answer('Открой анонс в личном чате с ботом.', show_alert=True)
        return
    await callback.answer()
    body = text()
    if photo_path:
        if not photo_path.is_file():
            await callback.message.answer('Изображение анонса недоступно. Попробуй позже.')
            return
        if visible_length(body) > 1024:
            await callback.message.answer('Текст анонса не помещается в подпись к фото.')
            return
        media = [InputMediaPhoto(media=FSInputFile(photo_path), caption=body, parse_mode='HTML')]
        body = ''
    else:
        media = []
    draft = Draft(secrets.token_hex(8), body, media, reply_markup=keyboard(), allow_payment_admin=True,
                  activates_subscription_sale=activates_subscription_sale,
                  subscription_sale_rate=subscription_sale_rate, subscription_sale_hours=subscription_sale_hours)
    await preview_preset(tb, callback.message, draft, user_id)


async def preview_preset(tb, message, draft, admin_id):
    if not can_confirm(tb, admin_id, draft):
        return False
    previous = tb.ADMIN_PENDING.get(admin_id)
    pending = {'action': 'broadcast_preview'}
    tb.ADMIN_PENDING[admin_id] = pending
    try:
        sent = await deliver(tb.bot, message.chat.id, draft)
        # Reuse Telegram's file IDs for preset uploads. Attachments from chat already have IDs.
        cached = []
        for item, delivered in zip(draft.media, sent, strict=True):
            if not isinstance(item.media, str):
                file_id = delivered.photo[-1].file_id if isinstance(item, InputMediaPhoto) else delivered.video.file_id
                item = item.model_copy(update={'media': file_id})
            cached.append(item)
        draft.media = cached
        if tb.ADMIN_PENDING.get(admin_id) is not pending:
            return False
        text, controls = preview_controls(tb, admin_id, draft)
        await message.answer(text, reply_markup=controls)
    except Exception:
        tb.logger.exception('Preset broadcast preview failed')
        if tb.ADMIN_PENDING.get(admin_id) is pending:
            if previous is None:
                tb.ADMIN_PENDING.pop(admin_id, None)
            else:
                tb.ADMIN_PENDING[admin_id] = previous
            await message.answer('Не удалось показать предпросмотр. Попробуй ещё раз.')
        return False
    if tb.ADMIN_PENDING.get(admin_id) is not pending:
        return False
    drafts[admin_id] = draft
    tb.ADMIN_PENDING.pop(admin_id, None)
    return True


async def edit(tb, callback):
    from services.study_announcements import QUICK_ACTIONS

    admin_id = callback.from_user.id
    action, _, token = callback.data.removeprefix('admin_broadcast_edit:').partition(':')
    draft = drafts.get(admin_id)
    if not can_confirm(tb, admin_id, draft):
        await callback.answer('Нет доступа', show_alert=True)
        return
    if (not draft or draft.token != token
            or getattr(getattr(callback.message, 'chat', None), 'type', None) != 'private'):
        await callback.answer('Открой актуальный предпросмотр в личном чате с ботом.', show_alert=True)
        return
    if tb.ADMIN_PENDING.get(admin_id, {}).get('action') == 'broadcast_preview':
        await callback.answer('Дождись предпросмотра.', show_alert=True)
        return
    if action in ('all', 'unsubscribed'):
        if tb.ADMIN_PENDING.get(admin_id, {}).get('action') == 'broadcast_edit':
            await callback.answer('Сначала заверши редактирование.', show_alert=True)
            return
        # Invalidate the previous send button before yielding to Telegram.
        updated = replace(draft, token=secrets.token_hex(8), exclude_subscribers=action == 'unsubscribed')
        text, controls = preview_controls(tb, admin_id, updated)
        drafts[admin_id] = updated
        try:
            await tb.safe_edit_text(callback.message, text, reply_markup=controls)
        except TelegramAPIError:
            await callback.answer('Не удалось обновить выбор. Открой анонс заново.', show_alert=True)
            return
        await callback.answer()
        return
    if action in ('back', 'clear'):
        if action == 'clear' and not draft.text.strip():
            await callback.answer('Сначала добавь текст, чтобы анонс не оказался пустым.', show_alert=True)
            return
        previous = tb.ADMIN_PENDING.get(admin_id)
        updated = replace(draft, token=secrets.token_hex(8), media=[] if action == 'clear' else draft.media)
        await callback.answer()
        if drafts.get(admin_id) is draft and tb.ADMIN_PENDING.get(admin_id) is previous:
            await preview_preset(tb, callback.message, updated, admin_id)
        return
    if action == 'buttons' and not tb.is_admin(admin_id):
        await callback.answer('Нет доступа', show_alert=True)
        return
    if action not in ('text', 'media', 'buttons'):
        await callback.answer()
        return
    pending = {'action': 'broadcast_edit', 'mode': action, 'draft': draft}
    tb.ADMIN_PENDING[admin_id] = pending
    builder = InlineKeyboardBuilder()
    builder.button(text='Назад к предпросмотру', callback_data=f'admin_broadcast_edit:back:{token}')
    await callback.answer()
    if tb.ADMIN_PENDING.get(admin_id) is pending:
        prompts = {
            'text': 'Пришли новый текст одним сообщением. Telegram-форматирование сохранится.',
            'media': 'Пришли фото, видео или альбом. Всего можно прикрепить до 10 файлов.',
            'buttons': (
                f'<b>Кнопки анонса</b>\n\nПришли до {BUTTON_LIMIT} строк в одном сообщении. '
                'Новый список заменит текущий. Кнопки появятся в порядке строк.\n\n'
                '<code>Оплатить тесты | тесты</code>\n'
                '<code>Открыть материалы | https://example.com</code>\n\n'
                'Действия VMEDA\n'
                + ', '.join(f'<code>{key}</code>' for key in QUICK_ACTIONS)
                + '\n\n<code>без кнопок</code> удалит все кнопки.'
            ),
        }
        await callback.message.answer(prompts[action], parse_mode='HTML', reply_markup=builder.as_markup())


async def apply_edit(tb, message, messages, pending):
    admin_id = message.from_user.id
    draft = pending['draft']
    if (tb.ADMIN_PENDING.get(admin_id) is not pending or drafts.get(admin_id) is not draft
            or not can_confirm(tb, admin_id, draft)):
        return
    if pending['mode'] == 'text':
        updated_text = (message.html_text or '').strip() if message.text else ''
        if not updated_text or visible_length(updated_text) > 4096:
            await message.answer('Пришли текст одним сообщением, до 4096 символов.')
            return
        media = draft.media
        if media and not draft.text:
            caption = updated_text if visible_length(updated_text) <= 1024 else None
            media = [media[0].model_copy(update={'caption': caption}), *media[1:]]
            if caption:
                updated_text = ''
        updated = replace(draft, token=secrets.token_hex(8), text=updated_text, media=media)
    elif pending['mode'] == 'buttons':
        if not tb.is_admin(admin_id):
            return
        try:
            markup = parse_buttons(message.text or '')
        except ValueError as exc:
            await message.answer(str(exc))
            return
        updated = replace(draft, token=secrets.token_hex(8), reply_markup=markup)
    else:
        if not all(item.photo or item.video for item in messages):
            await message.answer('Пришли фото, видео или альбом.')
            return
        if len(draft.media) + len(messages) > 10:
            await message.answer(f'В анонсе уже {len(draft.media)} вложений. Лимит — 10. Лишние файлы не добавлены.')
            return
        try:
            attached = build_draft(messages).media
        except ValueError as exc:
            await message.answer(str(exc))
            return
        media = [*draft.media, *attached]
        text = draft.text
        if (draft.activates_subscription_sale and len(media) == 1
                and isinstance(media[0], InputMediaPhoto) and text and visible_length(text) <= 1024):
            media[0] = media[0].model_copy(update={'caption': text})
            text = ''
        updated = replace(draft, token=secrets.token_hex(8), text=text, media=media)
    await preview_preset(tb, message, updated, admin_id)


async def collect(tb, message, *, selected=False):
    """Cache out-of-order album parts, including parts preceding the command caption."""
    key = (message.chat.id, message.media_group_id)
    bucket = albums.setdefault(key, {'messages': {}, 'selected': False, 'task': None})
    bucket['messages'][message.message_id] = message
    bucket['selected'] |= selected
    if selected:
        bucket['admin'] = message.from_user.id
        bucket['message'] = message
        bucket['pending'] = tb.ADMIN_PENDING.get(message.from_user.id)
    if bucket['task']:
        bucket['task'].cancel()

    async def flush():
        try:
            await asyncio.sleep(ALBUM_DELAY)
            albums.pop(key, None)
            if bucket['selected'] and tb.ADMIN_PENDING.get(bucket['admin']) is bucket['pending']:
                messages = list(bucket['messages'].values())
                if bucket['pending']['action'] == 'broadcast_edit':
                    await apply_edit(tb, bucket['message'], messages, bucket['pending'])
                else:
                    await preview(tb, bucket['message'], messages)
        except asyncio.CancelledError:
            pass
        except Exception:
            tb.logger.exception('Broadcast album preview failed')

    bucket['task'] = asyncio.create_task(flush())


async def receive(tb, message, *, command=False):
    admin_id = message.from_user.id
    pending = tb.ADMIN_PENDING.get(admin_id, {})
    if not command and pending.get('action') == 'broadcast_edit':
        if message.chat.type != 'private' or not can_confirm(tb, admin_id, pending['draft']):
            return False
        if message.media_group_id and pending['mode'] == 'media':
            await collect(tb, message, selected=True)
        else:
            await apply_edit(tb, message, [message], pending)
        return True
    if not tb.is_admin(admin_id):
        return False
    selected = command or tb.ADMIN_PENDING.get(admin_id, {}).get('action') == 'broadcast_content'
    if command:
        drafts.pop(admin_id, None)
        tb.ADMIN_PENDING[admin_id] = {'action': 'broadcast_content'}
    if message.media_group_id:
        await collect(tb, message, selected=selected)
        return selected or albums.get((message.chat.id, message.media_group_id), {}).get('selected', False)
    if not selected:
        return False
    if command and message.reply_to_message:
        source = message.reply_to_message
        if source.media_group_id:
            await message.answer('Чтобы отправить весь альбом, нажми «Создать рассылку» и перешли туда все его фото и видео вместе.')
            return True
        await preview(tb, message, [source], without_command(message.html_text) or None)
    elif not message.photo and not message.video and not without_command(message.html_text):
        await message.answer('Пришли текст, фото, видео или альбом с подписью.\nДля отмены открой /admin.')
    else:
        await preview(tb, message, [message])
    return True


def delivery_failure(exc):
    if isinstance(exc, AccountDeliveryBlocked):
        return 'vmeda_blocked'
    message = exc.message.casefold()
    if isinstance(exc, TelegramRetryAfter):
        return 'temporary'
    if isinstance(exc, TelegramForbiddenError):
        if 'blocked by the user' in message:
            return 'blocked'
        if 'user is deactivated' in message:
            return 'deactivated'
    if isinstance(exc, (TelegramBadRequest, TelegramForbiddenError)) and (
        'chat not found' in message or "can't initiate conversation" in message
    ):
        return 'unavailable'
    if isinstance(exc, (TelegramNetworkError, TelegramServerError)):
        return 'uncertain'
    return 'rejected'


def report(journal, token):
    counts = journal.counts(token)
    delivered = counts.get('sent', 0)
    waiting = counts.get('pending', 0) + counts.get('in_flight', 0)
    lines = [f'Доставлено: {delivered} из {sum(counts.values())}']
    for state, label in (
        ('subscribed', 'Пропущено из-за действующей подписки'),
        ('vmeda_blocked', 'Аккаунт заблокирован администратором VMEDA'),
        ('blocked', 'Бот заблокирован пользователем'),
        ('deactivated', 'Аккаунт деактивирован'),
        ('unavailable', 'Личный чат недоступен'),
        ('temporary', 'Лимит Telegram, можно повторить'),
        ('uncertain', 'Telegram не подтвердил результат'),
        ('rejected', 'Telegram отклонил сообщение'),
    ):
        if counts.get(state):
            lines.append(f'{label}: {counts[state]}')
    if waiting:
        lines.append(f'В очереди: {waiting}')
    return '\n'.join(lines), bool(waiting or counts.get('temporary'))


def report_buttons(token, can_resume):
    builder = InlineKeyboardBuilder()
    if can_resume:
        builder.button(text='Продолжить / повторить временные', callback_data='admin_broadcast_resume:' + token)
    builder.button(text='Отчёты о рассылках', callback_data='admin_broadcast_reports')
    builder.adjust(1)
    return builder.as_markup()


async def send_all(tb, status, draft, journal, *, resume=False):
    global busy
    token = draft.token
    heading = '✅ Проход по получателям завершён'
    try:
        skip_subscriber = tb.has_active_subscription if draft.exclude_subscribers else None
        for recipient in journal.recipients(token, resume=resume):
            user_id, next_stage = recipient
            if is_blocked(tb.stats, user_id):
                journal.checkpoint(token, user_id, next_stage, 'vmeda_blocked')
                continue
            stages = list(delivery_stages(tb.bot, user_id, draft))
            for stage in range(next_stage, len(stages)):
                journal.checkpoint(token, user_id, stage, 'in_flight')
                method, args, kwargs = stages[stage]
                try:
                    result = await _send_stage(method, args, kwargs, skip_subscriber=skip_subscriber)
                    if result is SKIPPED_SUBSCRIBER:
                        journal.checkpoint(token, user_id, stage, 'subscribed')
                        break
                except TelegramAPIError as exc:
                    journal.checkpoint(token, user_id, stage, delivery_failure(exc))
                    if isinstance(exc, TelegramRetryAfter):
                        await asyncio.sleep(exc.retry_after + 0.1)
                    break
                journal.checkpoint(token, user_id, stage + 1, 'sent' if stage + 1 == len(stages) else 'pending')
            await asyncio.sleep(0.06 * max(1, len(draft.media)))
        details, can_resume = report(journal, token)
        if not can_resume and journal.finish(token):
            tb.stats['broadcast_count'] = tb.stats.get('broadcast_count', 0) + 1
            tb.save_stats()
    except Exception:
        tb.logger.exception('Broadcast job interrupted')
        heading = 'Рассылка прервана. Открой отчёт, чтобы продолжить.'
        details, can_resume = report(journal, token)
    finally:
        busy = False
    await tb.safe_edit_text(status, f'{heading}\n\n{details}', reply_markup=report_buttons(token, can_resume))


async def show_reports(tb, callback, resume=False):
    global busy
    owner = callback.from_user.id
    if not (tb.is_admin(owner) or tb.is_payment_admin(owner)):
        await callback.answer('Нет доступа', show_alert=True)
        return
    if getattr(getattr(callback.message, 'chat', None), 'type', None) != 'private':
        await callback.answer('Открой отчёты в личном чате с ботом.', show_alert=True)
        return
    journal = Journal(tb.STATS_DIR)
    if not resume:
        await callback.answer()
        campaigns = journal.latest(owner)
        if not campaigns:
            await callback.message.answer('Отчёты появятся после первой рассылки с учётом доставок.')
            return
        for campaign in campaigns:
            token = campaign['token']
            created = datetime.fromtimestamp(campaign['created'], tz=tb.APP_TIMEZONE).strftime('%d.%m.%Y %H:%M')
            details, can_resume = report(journal, token)
            builder = InlineKeyboardBuilder()
            if can_resume:
                builder.button(text='Продолжить / повторить временные', callback_data='admin_broadcast_resume:' + token)
            await callback.message.answer(f'Рассылка от {created} МСК\n\n{details}',
                                          reply_markup=builder.as_markup() if can_resume else None)
        return
    token = callback.data.split(':', 1)[1]
    campaign = journal.campaign(token, owner)
    if not campaign:
        await callback.answer('Рассылка недоступна.', show_alert=True)
        return
    draft = unpack_draft(token, campaign['draft'])
    if not can_confirm(tb, owner, draft):
        await callback.answer('Нет доступа', show_alert=True)
        return
    if busy:
        await callback.answer('Дождись завершения текущей рассылки.', show_alert=True)
        return
    if not report(journal, token)[1]:
        await callback.answer('Очередь рассылки уже обработана.', show_alert=True)
        return
    busy = True
    try:
        status = await callback.message.answer('⏳ Продолжаем рассылку…')
    except Exception:
        busy = False
        raise
    start_job(send_all(tb, status, draft, journal, resume=True))
    await callback.answer('Рассылка продолжена')


def start_job(coro):
    task = asyncio.create_task(coro)
    jobs.add(task)
    task.add_done_callback(jobs.discard)


async def confirm(tb, callback):
    global busy
    admin_id = callback.from_user.id
    draft = drafts.get(admin_id)
    if not can_confirm(tb, admin_id, draft):
        await callback.answer('Нет доступа', show_alert=True)
        return
    if getattr(getattr(callback.message, 'chat', None), 'type', None) != 'private':
        await callback.answer('Открой рассылку в личном чате с ботом.', show_alert=True)
        return
    token = callback.data.split(':', 1)[1]
    if not draft or draft.token != token:
        await callback.answer('Этот предпросмотр уже неактуален.', show_alert=True)
        return
    if tb.ADMIN_PENDING.get(admin_id, {}).get('action') in ('broadcast_edit', 'broadcast_preview'):
        await callback.answer('Заверши редактирование и открой новый предпросмотр.', show_alert=True)
        return
    if busy:
        await callback.answer('Дождись завершения текущей рассылки.', show_alert=True)
        return
    recipients = recipients_for(tb, draft)
    if not recipients:
        await callback.answer('Нет получателей. Выбери другую аудиторию.', show_alert=True)
        return
    busy = True
    drafts.pop(admin_id, None)
    try:
        status = await callback.message.answer(f'⏳ Рассылка запущена · получателей: {len(recipients)}')
        journal = Journal(tb.STATS_DIR)
        journal.create(token, admin_id, pack_draft(draft), recipients)
        if draft.activates_subscription_sale:
            previous = tb.stats.get('subscription_sale_until')
            previous_rate = tb.stats.get('subscription_sale_rate')
            tb.stats['subscription_sale_until'] = time.time() + draft.subscription_sale_hours * 60 * 60
            tb.stats['subscription_sale_rate'] = draft.subscription_sale_rate or 0.10
            try:
                await asyncio.wrap_future(tb.save_stats())
            except Exception:
                if previous is None:
                    tb.stats.pop('subscription_sale_until', None)
                else:
                    tb.stats['subscription_sale_until'] = previous
                if previous_rate is None:
                    tb.stats.pop('subscription_sale_rate', None)
                else:
                    tb.stats['subscription_sale_rate'] = previous_rate
                raise
    except Exception:
        drafts.setdefault(admin_id, draft)
        busy = False
        raise
    start_job(send_all(tb, status, draft, journal))
    await callback.answer('Рассылка запущена')


async def cancel(tb, callback):
    draft = drafts.get(callback.from_user.id)
    if not can_confirm(tb, callback.from_user.id, draft):
        await callback.answer('Нет доступа', show_alert=True)
        return
    draft = drafts.get(callback.from_user.id)
    if draft and draft.token == callback.data.split(':', 1)[1]:
        drafts.pop(callback.from_user.id, None)
        if tb.ADMIN_PENDING.get(callback.from_user.id, {}).get('action') in ('broadcast_edit', 'broadcast_preview'):
            tb.ADMIN_PENDING.pop(callback.from_user.id, None)
        await callback.answer('Рассылка отменена')
    else:
        await callback.answer('Этот предпросмотр уже неактуален.')
