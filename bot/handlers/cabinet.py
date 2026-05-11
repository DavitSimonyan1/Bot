"""Personal cabinet and referral handlers."""
import logging

from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery

from bot.config import settings
from bot.database import async_session
from bot.database.models import PredictionStatus, PaymentStatus
from bot.database.repositories import user_repo, prediction_repo, payment_repo
from bot.keyboards import cabinet_keyboard
from bot.utils.texts import (
    REFERRAL_TEXT, ABOUT_TEXT, SUPPORT_TEXT, format_prediction,
)


logger = logging.getLogger(__name__)
router = Router(name="cabinet")


@router.message(F.text == "👤 Личный кабинет")
async def cabinet(message: Message):
    if message.from_user is None:
        return
    async with async_session() as session:
        user = await user_repo.get_user_by_telegram_id(session, message.from_user.id)
        if not user:
            await message.answer("Сначала /start")
            return
        stats = await user_repo.get_user_stats(session, user.id)

    won_count = await _count_won(message.from_user.id)

    text = (
        f"👤 <b>Личный кабинет</b>\n\n"
        f"🆔 Ваш ID: <code>{user.telegram_id}</code>\n"
        f"📅 С нами с: {user.created_at.strftime('%d.%m.%Y')}\n\n"
        f"📊 <b>Статистика</b>\n"
        f"• Получено прогнозов: <b>{stats['total_predictions']}</b>\n"
        f"• Из них зашло: <b>{won_count}</b>\n"
        f"• Платных покупок: <b>{stats['total_payments']}</b>\n"
        f"• Потрачено: <b>${stats['total_spent_usdt']:.2f}</b>\n\n"
        f"🎁 Бонусных прогнозов: <b>{user.bonus_predictions}</b>\n"
        f"🤝 Приглашено: <b>{stats['referrals_count']}</b>"
    )
    await message.answer(text, reply_markup=cabinet_keyboard(), parse_mode="HTML")


async def _count_won(telegram_id: int) -> int:
    async with async_session() as session:
        user = await user_repo.get_user_by_telegram_id(session, telegram_id)
        if not user:
            return 0
        ups = await prediction_repo.get_user_predictions(session, user.id, limit=500)
        return sum(1 for up in ups if up.prediction.status == PredictionStatus.WON)


@router.callback_query(F.data == "my_predictions")
async def my_predictions(callback: CallbackQuery):
    if callback.from_user is None or callback.message is None:
        return
    async with async_session() as session:
        user = await user_repo.get_user_by_telegram_id(session, callback.from_user.id)
        if not user:
            await callback.answer()
            return
        ups = await prediction_repo.get_user_predictions(session, user.id, limit=10)

    if not ups:
        await callback.message.answer("📭 У вас пока нет прогнозов.")
        await callback.answer()
        return

    for up in ups:
        status_emoji = {
            PredictionStatus.PENDING: "⏳",
            PredictionStatus.WON: "✅",
            PredictionStatus.LOST: "❌",
            PredictionStatus.CANCELLED: "🚫",
            PredictionStatus.REFUNDED: "↩️",
        }.get(up.prediction.status, "•")
        text = (
            f"{status_emoji} <b>Прогноз #{up.prediction.id}</b> "
            f"({up.delivered_at.strftime('%d.%m.%Y %H:%M')})\n"
            + format_prediction(up.prediction, up.prediction.events)
        )
        await callback.message.answer(text, parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "my_payments")
async def my_payments(callback: CallbackQuery):
    if callback.from_user is None or callback.message is None:
        return
    async with async_session() as session:
        user = await user_repo.get_user_by_telegram_id(session, callback.from_user.id)
        if not user:
            await callback.answer()
            return
        payments = await payment_repo.get_user_payments(session, user.id, limit=10)

    if not payments:
        await callback.message.answer("💳 У вас пока нет платежей.")
        await callback.answer()
        return

    status_emoji = {
        PaymentStatus.AWAITING: "⏳",
        PaymentStatus.CONFIRMED: "✅",
        PaymentStatus.EXPIRED: "⌛",
        PaymentStatus.FAILED: "❌",
    }
    tier_label = {
        "tier_1": f"Кэф {settings.TIER_1_COEF_MIN}–{settings.TIER_1_COEF_MAX}",
        "tier_2": f"Кэф {settings.TIER_2_COEF_MIN}–{settings.TIER_2_COEF_MAX}",
        "tier_3": f"Кэф {settings.TIER_3_COEF_MIN}–{settings.TIER_3_COEF_MAX}",
    }

    lines = ["💳 <b>История платежей</b> (последние 10):\n"]
    for p in payments:
        emoji = status_emoji.get(p.status, "•")
        label = tier_label.get(p.tier.value, p.tier.value)
        date_str = p.created_at.strftime("%d.%m.%Y %H:%M")
        line = f"{emoji} <b>#{p.id}</b> {date_str} • {label} • ${p.amount_usdt:.2f}"
        if p.tx_hash:
            line += f"\n   <i>tx: {p.tx_hash[:10]}…{p.tx_hash[-6:]}</i>"
        lines.append(line)

    await callback.message.answer("\n".join(lines), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "use_bonus")
async def use_bonus(callback: CallbackQuery):
    if callback.message:
        await callback.message.answer(
            "🎁 Чтобы использовать бонусный прогноз, нажмите «🎯 Бесплатный прогноз» в меню."
        )
    await callback.answer()


@router.message(F.text == "🤝 Реферальная программа")
async def referral(message: Message, bot: Bot):
    if message.from_user is None:
        return
    async with async_session() as session:
        user = await user_repo.get_user_by_telegram_id(session, message.from_user.id)
        if not user:
            return
        stats = await user_repo.get_user_stats(session, user.id)

    bot_info = await bot.get_me()
    link = f"https://t.me/{bot_info.username}?start=ref_{user.referral_code}"

    text = REFERRAL_TEXT.format(
        link=link,
        referrals_count=stats["referrals_count"],
        bonus_predictions=user.bonus_predictions,
    )
    await message.answer(text, parse_mode="HTML")


@router.message(F.text == "ℹ️ О сервисе")
async def about(message: Message):
    await message.answer(ABOUT_TEXT, parse_mode="HTML")


@router.message(F.text == "📞 Поддержка")
async def support(message: Message):
    await message.answer(SUPPORT_TEXT, parse_mode="HTML")
