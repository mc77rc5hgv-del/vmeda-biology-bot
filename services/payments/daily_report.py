"""Compact, read-only CodeePay reports for a selected Moscow calendar day."""

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from html import escape, unescape
import re


MOSCOW = timezone(timedelta(hours=3))
FEE_RATE = Decimal('0.047')


def parse_report_date(value: str) -> date:
    value = value.strip()
    for pattern in ('%d.%m.%Y', '%Y-%m-%d'):
        try:
            parsed = datetime.strptime(value, pattern).date()
        except ValueError:
            pass
        else:
            if 2020 <= parsed.year <= 2099:
                return parsed
    raise ValueError('Укажи дату в формате 14.12.2026.')


def day_bounds(day: date) -> tuple[float, float]:
    start = datetime.combine(day, time.min, tzinfo=MOSCOW)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=MOSCOW)
    return start.timestamp(), end.timestamp()


def rubles(minor: int) -> str:
    major, kopecks = divmod(minor, 100)
    return f'{major:,}'.replace(',', ' ') + (f',{kopecks:02d}' if kopecks else '')


def estimated_net_minor(gross_minor: int) -> int:
    return int((Decimal(gross_minor) * (1 - FEE_RATE)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def report_summary(day: date, rows: list[dict]) -> str:
    gross = sum(row['amount_minor'] for row in rows)
    return (f'<b>Оплат: {len(rows)}</b> · сумма <b>{rubles(gross)} ₽</b>\n'
            f'После расчётной комиссии 4,7%: <b>{rubles(estimated_net_minor(gross))} ₽</b>')


def report_text(day: date, rows: list[dict], tier_titles: dict[int, str] | None = None) -> str:
    lines = [f'🏦 <b>CodeePay · {day:%d.%m.%Y}</b>',
             '<i>Подтверждения с 00:00 до 00:00 МСК; время фиксации ботом.</i>', '']
    tier_titles = tier_titles or {}
    for number, row in enumerate(rows, 1):
        at = datetime.fromtimestamp(row['paid_at'], MOSCOW).strftime('%H:%M')
        kind = row.get('kind', 'subscription')
        if kind == 'badge':
            product = 'бейджики'
        elif kind == 'manual':
            reference = ' '.join((row.get('subject') or '').split())[:28]
            product = 'ручной счёт' + (f' · {escape(reference)}' if reference else '')
        else:
            product = escape(tier_titles.get(row['tier_id'], f"тариф {row['tier_id']}"))
            if kind == 'gift':
                product = 'подарок · ' + product
        buyer = '@' + escape(row['username']) if row.get('username') else str(row['user_id'])
        lines.append(f'{number}. {at} · <b>{rubles(row["amount_minor"])} ₽</b> · {product} · {buyer}')
    if not rows:
        lines.append('Подтверждённых оплат за эти сутки нет.')
    lines.extend(['', report_summary(day, rows)])
    return '\n'.join(lines)


def plain_report(html_text: str) -> str:
    return unescape(re.sub(r'<[^>]+>', '', html_text))
