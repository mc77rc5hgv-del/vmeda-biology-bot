"""A daily report counts verified payments by Moscow confirmation day."""

import asyncio
from datetime import datetime
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from _bootstrap import tb
from handlers import admin
from services.payments.daily_report import (
    MOSCOW, day_bounds, estimated_net_minor, parse_report_date, plain_report, report_text,
)
from services.payments.ledger import BillingLedger


def make_order(ledger, order_id, created, amount, kind='subscription', username=None):
    row = {'id': order_id, 'user_id': 123, 'request_key': order_id,
           'tier_id': 0 if kind != 'subscription' else 26,
           'subject': 'Заказ A' if kind != 'subscription' else None,
           'amount_minor': amount, 'proof': 'proof', 'source': 'bot',
           'username': username, 'kind': kind}
    with patch('services.payments.ledger.time.time', return_value=created):
        return ledger.create(row)


def mark(ledger, order_id, state, at, **values):
    with patch('services.payments.ledger.time.time', return_value=at):
        ledger.update(order_id, state, **values)


async def main():
    day = parse_report_date('14.12.2026')
    assert day == parse_report_date('2026-12-14')
    for bad in ('14.13.2026', '31.02.2026', '14.12.26', 'not-a-date'):
        try:
            parse_report_date(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f'Accepted invalid date: {bad}')
    start, end = day_bounds(day)
    assert end - start == 86400
    assert datetime.fromtimestamp(start, MOSCOW).strftime('%d.%m %H:%M') == '14.12 00:00'

    with TemporaryDirectory() as folder:
        ledger = BillingLedger(Path(folder) / 'billing.sqlite3')
        make_order(ledger, 'paid-after-midnight', start - 60, 10000, username='<name>')
        mark(ledger, 'paid-after-midnight', 'confirmed', start,
             charge_id='charge-1', net_minor=9530, fee_minor=470)
        mark(ledger, 'paid-after-midnight', 'applied', end + 60)
        make_order(ledger, 'manual', start + 40, 44900, kind='manual')
        mark(ledger, 'manual', 'applied', end - 1,
             charge_id='charge-2', net_minor=42790, fee_minor=2110)
        make_order(ledger, 'tomorrow', start + 50, 12000, kind='badge')
        mark(ledger, 'tomorrow', 'confirmed', end,
             charge_id='charge-3', net_minor=11436, fee_minor=564)
        make_order(ledger, 'unpaid', start + 100, 59900)
        mark(ledger, 'unpaid', 'pending', start + 101)
        make_order(ledger, 'yesterday', start - 100, 129000)
        mark(ledger, 'yesterday', 'confirmed', start - 1,
             charge_id='charge-4', net_minor=122937, fee_minor=6063)
        rows = ledger.paid_for_interval(start, end)
        assert [row['id'] for row in rows] == ['paid-after-midnight', 'manual']
        assert [row['paid_at'] for row in rows] == [start, end - 1]
        text = report_text(day, rows, {26: 'До конца 2 курса'})
        assert '00:00' in text and '23:59' in text
        assert '&lt;name&gt;' in text and '<name>' not in text
        assert 'Оплат: 2' in text and '549 ₽' in text
        assert estimated_net_minor(54900) == 52320
        assert '523,20 ₽' in text and '4,7%' in text
        assert '<b>' not in plain_report(text)
        assert 'Подтверждённых оплат' in report_text(day, [], {})

    buttons = [button for row in admin.get_admin_menu().inline_keyboard for button in row]
    assert any(button.callback_data == 'admin_codeepay_day:today' for button in buttons)
    admin_id = next(iter(tb.ADMIN_IDS))
    callback = SimpleNamespace(from_user=SimpleNamespace(id=admin_id),
                               message=SimpleNamespace(chat=SimpleNamespace(type='private')),
                               data='admin_codeepay_day:2026-12-14', answer=AsyncMock())
    with patch.object(admin, 'send_codeepay_daily_report', AsyncMock()) as send:
        await admin.cb_admin_codeepay_day(callback)
    assert send.await_args.args[1] == day
    assert send.await_args.kwargs['edit'] is True

    message = SimpleNamespace(answer=AsyncMock(), answer_document=AsyncMock())
    service = SimpleNamespace(ledger=SimpleNamespace(paid_for_interval=lambda *_: rows))
    with patch('services.payments.runtime.runtime', return_value=service):
        await admin.send_codeepay_daily_report(message, day)
    assert message.answer.await_count == 1
    assert 'Оплат: 2' in message.answer.await_args.args[0]
    assert message.answer_document.await_count == 0

    long_rows = rows * 200
    service.ledger.paid_for_interval = lambda *_: long_rows
    message.answer.reset_mock()
    with patch('services.payments.runtime.runtime', return_value=service):
        await admin.send_codeepay_daily_report(message, day)
    assert message.answer.await_count == 0
    assert message.answer_document.await_count == 1
    assert 'Оплат: 400' in message.answer_document.await_args.kwargs['caption']


if __name__ == '__main__':
    asyncio.run(main())
    print('CODEEPAY DAILY REPORT PASSED')
