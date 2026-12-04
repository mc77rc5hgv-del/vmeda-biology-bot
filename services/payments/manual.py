"""Notify the administrator who created a standalone invoice."""
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError


async def flush_notifications(service):
    statuses = {
        'applied': 'Оплата по СБП подтверждена. Подписку можно выдать вручную.',
        'failed': 'Платёж по СБП не прошёл.',
        'cancelled': 'Счёт СБП отменён или истёк.',
    }
    for row in service.ledger.manual_notices():
        admin_id = row['user_id']
        delivery = 'unavailable'
        if service.tb.is_admin(admin_id):
            reference = f'\nЗаметка: {row["subject"]}' if row['subject'] else ''
            text = (f'{statuses[row["state"]]}\nСумма: {row["amount_minor"] // 100} ₽'
                    f'\nСчёт: {row["id"]}{reference}')
            try:
                await service.tb.bot.send_message(admin_id, text, parse_mode=None)
                delivery = 'sent'
            except (TelegramBadRequest, TelegramForbiddenError):
                pass
            except Exception:
                service.tb.logger.warning('Manual SBP notification will retry for order %s', row['id'])
                continue
        service.ledger.record_event(row['id'], f'manual_notice_{row["state"]}', {'delivery': delivery})
