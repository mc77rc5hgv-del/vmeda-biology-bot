"""MED VPN announcement for the admin broadcast editor."""

from pathlib import Path

from aiogram.utils.keyboard import InlineKeyboardBuilder

IMAGE = Path(__file__).resolve().parents[1] / "images" / "announcements" / "med-vpn-referrals.jpg"
PLANS_URL = "https://t.me/Medical_vpn_bot?start=plans"


def text():
    return (
        "<b>Заработай на самом стабильном VPN сервисе</b>\n\n"
        "🎁 Приглашай друзей в <b>MED VPN</b> и получай <b>10% с их покупок</b> в виде бонусов.\n\n"
        "🛡 <b>Ставим на стабильность.</b> Два надёжных сервера с бесперебойной работой "
        "лучше десяти, которые постоянно отключаются."
    )


def keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="Пользоваться VPN", url=PLANS_URL, style="primary")
    builder.button(text="Заработать на VPN", url=PLANS_URL, style="success")
    return builder.adjust(1).as_markup()
