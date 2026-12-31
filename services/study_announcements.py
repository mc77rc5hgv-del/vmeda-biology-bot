"""Audience-facing copy and shortcuts for the second-year announcement templates."""

from pathlib import Path

from aiogram.types import WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from services.access import (
    ACADEMY_TIER_ID,
    ANATOMY_HISTOLOGY_TIER_ID,
    ANATOMY_TEST_TIER_ID,
    BIOCHEMISTRY_CREDIT_BENEFIT,
    SUBSCRIPTION_TIERS,
    WINTER_TIER_ID,
    discount_price,
)
from services.content_access import EXAM_TRIAL_HOURS


ANATOMY_CAMPAIGN_IMAGE = Path(__file__).resolve().parents[1] / 'images' / 'announcements' / 'anatomy-exam-tests.png'
WINTER_SESSION_IMAGE = Path(__file__).resolve().parents[1] / 'images' / 'announcements' / 'winter-session-exam.jpg'
WINTER_SESSION_SALE_RATE = 0.27
WINTER_SESSION_SALE_HOURS = 48
OFFER_TIER_IDS = (ANATOMY_TEST_TIER_ID, ANATOMY_HISTOLOGY_TIER_ID, WINTER_TIER_ID, 26)
QUICK_ACTIONS = {
    **{key: f'announce_offer:{tier_id}'
       for key, tier_id in zip(('тесты', 'комплект', 'сессия', 'весь-курс'), OFFER_TIER_IDS, strict=True)},
    'пробный': 'study_trial:histology',
    'пример-анатомия': 'study_sample:anatomy_tests:0',
    'пример-гистология': 'study_sample:histology:0',
    'тесты-анатомия': 'anatomy_exam_test_menu',
    'тесты-гистология': 'histology_tests',
}


def offer_prices():
    return tuple(SUBSCRIPTION_TIERS[tier_id]['price_stars'] for tier_id in OFFER_TIER_IDS)


def winter_session_text():
    return (
        '❄️ <b>Всё к зимней сессии уже готово</b>\n'
        f'🎁 <b>Новогодняя скидка −{WINTER_SESSION_SALE_RATE:.0%} на все подписки · '
        f'{WINTER_SESSION_SALE_HOURS} часов</b>\n\n'
        '🧫 <b>Химия</b> — все билеты уже в боте: теория и практические задачи.\n'
        '🦴 <b>Анатомия</b> — билеты и пробный экзамен: 100 случайных вопросов из 12 разделов, оценка и разбор ошибок.\n'
        '🔬 <b>Гистология</b> — теория со схемами, тесты, препараты с протоколами и «Угадай препарат».\n'
        '🧪 <b>Биохимия</b> — 22 билета с ответами и схемами <i>(5 прошлогодних)</i>.\n'
        '🫀 <b>Физиология</b> — карточки по темам и рубежные контроли.\n'
        '🧬 <b>Биология</b> — билеты с ответами и карточки для самопроверки.\n'
        '⚡ <b>Физика</b> — теория, задачи и тестовые билеты.\n\n'
        '📚 <i>Новые предметы и материалы будут появляться по ходу обучения.</i>\n'
        '<b>Самые выгодные варианты на долгий срок</b>\n'
        '👑 <b>До конца 2 курса</b> — подготовка до конца года, включая новые разделы второго курса.\n'
        '💎 <b>Вся академия</b> — все текущие и будущие разделы на весь срок обучения.'
    )


def winter_session_keyboard(miniapp_url: str | None = None):
    builder = InlineKeyboardBuilder()
    builder.button(text='🦴 Тесты по анатомии', callback_data=QUICK_ACTIONS['тесты'])
    builder.button(text='🔬 Анатомия + гистология', callback_data=QUICK_ACTIONS['комплект'])
    builder.button(text='📚 Зимняя сессия', callback_data=QUICK_ACTIONS['сессия'], style='primary')
    builder.button(text='👑 До конца 2 курса', callback_data=QUICK_ACTIONS['весь-курс'], style='success')
    academy = SUBSCRIPTION_TIERS[ACADEMY_TIER_ID]
    builder.button(text=f"{academy['emoji']} {academy['title']}", callback_data=f'announce_offer:{ACADEMY_TIER_ID}', style='danger')
    builder.button(text='🤖 Открыть бота', url='https://t.me/vmeda_examen_bot', style='primary')
    if miniapp_url:
        builder.button(text='📱 Открыть Mini App', web_app=WebAppInfo(url=miniapp_url), style='success')
    return builder.adjust(1).as_markup()


def anatomy_test_campaign_text():
    return (
        '🦴 <b>Экзаменационные тесты по анатомии — уже на этой неделе!</b>\n'
        '<i>Самое время подготовиться.</i>\n\n'
        'Открой доступ по тарифу или пригласи <b>двух друзей</b> в бот — '
        'и занимайся бесплатно.\n\n'
        '🔥 <b>Только 24 часа после запуска рассылки: −10% на все тарифы</b> '
        'в боте и Mini App. Скидка применится при оплате автоматически.\n\n'
        '🧪 Вопросы и ответы к зачёту по биохимии уже доступны; '
        'раздел с билетами пока готовится к публикации.\n\n'
        '<i>Выбирай тариф ниже 👇</i>'
    )


def anatomy_test_campaign_keyboard():
    builder = InlineKeyboardBuilder()
    labels = (
        ('🦴 Тесты по анатомии', 'тесты', None),
        ('🔬 Анатомия + гистология', 'комплект', 'success'),
        ('📚 Зимняя сессия', 'сессия', None),
        ('👑 ЛУЧШИЙ ВЫБОР · до конца 2 курса', 'весь-курс', 'primary'),
    )
    for (label, action, style), tier_id in zip(labels, OFFER_TIER_IDS, strict=True):
        price = SUBSCRIPTION_TIERS[tier_id]['price_rub']
        builder.button(text=f'{label} · {price}→{discount_price(price)} ₽',
                       callback_data=QUICK_ACTIONS[action], style=style)
    builder.button(text='👥 Пригласить двух друзей', callback_data='referral_info')
    return builder.adjust(1).as_markup()


def subscription_text():
    tests, bundle, winter, full = offer_prices()
    return (
        '💎 <b>Подписки VMEDA для 2 курса</b>\n'
        '<i>Выбери, к чему готовишься сейчас.</i>\n\n'
        f'🦴 <b>{tests} ⭐ · Тесты по анатомии на 7 дней</b>\n'
        'Все экзаменационные тесты, карточки и работа над ошибками.\n\n'
        f'🔬 <b>{bundle} ⭐ · Анатомия и гистология на 14 дней</b>\n'
        'Вся анатомия с билетами, теорией, практикой и тестами. По гистологии — теория, тесты, '
        'диагностики 1–5 и «Угадай препарат» по списку каждой диагностики.\n\n'
        f'📚 <b>{winter} ⭐ · Зимняя сессия</b>\n'
        'Анатомия, гистология, биохимия, биология, физика и химия до конца февраля 2027 года. '
        '450 запросов VMEDA AI на весь срок.\n\n'
        f'👑 <b>{full} ⭐ · До конца 2 курса</b>\n'
        'Все шесть предметов, включая биохимию, до 31 августа 2027 года включительно. Новые разделы второго курса '
        'по мере публикации, скачивание доступных материалов и 225 запросов VMEDA AI в месяц.\n\n'
        f'🧪 <b>Подготовка к зачёту в обоих тарифах</b>\n{BIOCHEMISTRY_CREDIT_BENEFIT}\n\n'
        '<i>Выбери тариф, чтобы перейти к оплате. Доступ работает в боте и Mini App.</i>'
    )


def subscription_keyboard():
    tests, bundle, winter, full = offer_prices()
    builder = InlineKeyboardBuilder()
    builder.button(text=f'🦴 Тесты по анатомии · {tests} ⭐', callback_data=QUICK_ACTIONS['тесты'])
    builder.button(text=f'🔬 Анатомия и гистология · {bundle} ⭐', callback_data=QUICK_ACTIONS['комплект'])
    builder.button(text=f'📚 Зимняя сессия · {winter} ⭐', callback_data=QUICK_ACTIONS['сессия'])
    builder.button(text=f'👑 До конца 2 курса · {full} ⭐', callback_data=QUICK_ACTIONS['весь-курс'], style='primary')
    return builder.adjust(1).as_markup()


def trial_text():
    return (
        f'🎁 <b>Анатомия и гистология бесплатно на {EXAM_TRIAL_HOURS} часов</b>\n'
        '<i>Загляни внутрь и попробуй задания в своём темпе.</i>\n\n'
        '🦴 <b>Анатомия</b> — экзаменационные тесты, билеты, теория и практика.\n'
        '🔬 <b>Гистология</b> — тесты, теория, диагностики 1–5 и «Угадай препарат».\n\n'
        'Три вопроса по анатомии и один микропрепарат доступны сразу. '
        f'Общий таймер для бота и Mini App включится по кнопке <b>«Начать бесплатные {EXAM_TRIAL_HOURS} часов»</b>.\n\n'
        '<i>Пробный доступ выдаётся один раз. Для запуска не нужны оплата и приглашения.</i>'
    )


def trial_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text=f'🎁 Начать бесплатные {EXAM_TRIAL_HOURS} часов',
                   callback_data=QUICK_ACTIONS['пробный'], style='success')
    builder.button(text='🦴 3 пробных вопроса', callback_data=QUICK_ACTIONS['пример-анатомия'])
    builder.button(text='🔬 Угадай препарат · пример', callback_data=QUICK_ACTIONS['пример-гистология'])
    return builder.adjust(1).as_markup()
