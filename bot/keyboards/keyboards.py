"""Inline and reply keyboards."""
from aiogram.types import (
    InlineKeyboardButton, InlineKeyboardMarkup,
    ReplyKeyboardMarkup, KeyboardButton,
)

from bot.config import settings


def terms_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Согласен(на)", callback_data="agree_terms")],
        [InlineKeyboardButton(text="❌ Не согласен(на)", callback_data="decline_terms")],
    ])


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎯 Бесплатный прогноз"), KeyboardButton(text="💎 Платные прогнозы")],
            [KeyboardButton(text="👤 Личный кабинет"), KeyboardButton(text="🤝 Реферальная программа")],
            [KeyboardButton(text="ℹ️ О сервисе"), KeyboardButton(text="📞 Поддержка")],
        ],
        resize_keyboard=True,
    )


def admin_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎯 Бесплатный прогноз"), KeyboardButton(text="💎 Платные прогнозы")],
            [KeyboardButton(text="👤 Личный кабинет"), KeyboardButton(text="🤝 Реферальная программа")],
            [KeyboardButton(text="🛠 Админ-панель")],
        ],
        resize_keyboard=True,
    )


def tiers_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"⚪ Кэф {settings.TIER_1_COEF_MIN}–{settings.TIER_1_COEF_MAX} — ${settings.PRICE_TIER_1:.0f}",
            callback_data="tier_1"
        )],
        [InlineKeyboardButton(
            text=f"🔵 Кэф {settings.TIER_2_COEF_MIN}–{settings.TIER_2_COEF_MAX} — ${settings.PRICE_TIER_2:.0f}",
            callback_data="tier_2"
        )],
        [InlineKeyboardButton(
            text=f"🟣 Кэф {settings.TIER_3_COEF_MIN}–{settings.TIER_3_COEF_MAX} — ${settings.PRICE_TIER_3:.0f}",
            callback_data="tier_3"
        )],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_main")],
    ])


def payment_check_keyboard(payment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Я оплатил(а)", callback_data=f"check_payment:{payment_id}")],
        [InlineKeyboardButton(text="❌ Отменить", callback_data=f"cancel_payment:{payment_id}")],
    ])


def cabinet_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Мои прогнозы", callback_data="my_predictions")],
        [InlineKeyboardButton(text="💳 История платежей", callback_data="my_payments")],
        [InlineKeyboardButton(text="🎁 Использовать бонусный прогноз", callback_data="use_bonus")],
    ])


def admin_panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 Список пользователей", callback_data="admin_users")],
        [InlineKeyboardButton(text="🏆 Топ участников", callback_data="admin_top")],
        [InlineKeyboardButton(text="📈 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton(text="💳 Последние платежи", callback_data="admin_payments")],
        [InlineKeyboardButton(text="🚫 Забанить", callback_data="admin_ban_prompt")],
        [InlineKeyboardButton(text="✅ Разбанить", callback_data="admin_unban_prompt")],
        [InlineKeyboardButton(text="📢 Рассылка", callback_data="admin_broadcast")],
    ])
