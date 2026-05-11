"""Handlers for prediction issuance and payments (manual mode)."""
import logging

from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery
from sqlalchemy.orm import selectinload
from sqlalchemy import select

from bot.config import settings
from bot.database import async_session
from bot.database.models import (
    PredictionTier, PaymentStatus, User, Prediction,
)
from bot.database.repositories import (
    user_repo, prediction_repo, payment_repo,
)
from bot.keyboards import tiers_keyboard, payment_check_keyboard
from bot.services.admin_service import (
    get_daily_free_prediction_id, notify_admins,
)
from bot.utils.rate_limit import limiter
from bot.utils.texts import (
    format_prediction,
    get_payment_instructions, PAYMENT_NOT_FOUND_YET, PAYMENT_CONFIRMED,
    already_used_free_trial,
)


logger = logging.getLogger(__name__)
router = Router(name="predictions")


# Cooldowns (seconds) — prevent spam-clicking
FREE_PREDICTION_COOLDOWN = 30


# ===== FREE PREDICTION =====

@router.message(F.text == "🎯 Бесплатный прогноз")
async def free_prediction_request(message: Message):
    if message.from_user is None:
        return

    # Rate limit
    allowed, wait = limiter.check(message.from_user.id, "free_prediction", FREE_PREDICTION_COOLDOWN)
    if not allowed:
        await message.answer(f"⏳ Подождите ещё {int(wait)} сек.")
        return

    async with async_session() as session:
        user = await user_repo.get_user_by_telegram_id(session, message.from_user.id)
        if not user or not user.agreed_to_terms:
            await message.answer("Сначала примите условия — /start")
            return

        # Decide source (bonus first, then trial)
        if user.bonus_predictions > 0:
            source = "bonus"
        elif not user.used_free_trial:
            source = "trial"
        else:
            await message.answer(already_used_free_trial())
            return

    # Fetch the current daily free prediction (set by admin via /free_today)
    daily_pred_id = await get_daily_free_prediction_id()
    if daily_pred_id is None:
        await message.answer(
            "📭 Сегодня бесплатный прогноз ещё не опубликован.\n\n"
            "Прогнозы выходят ежедневно — загляните чуть позже."
        )
        return

    async with async_session() as session:
        result = await session.execute(
            select(Prediction)
            .where(Prediction.id == daily_pred_id)
            .options(selectinload(Prediction.events))
        )
        prediction = result.scalar_one_or_none()
        if not prediction:
            await message.answer(
                "📭 Прогноз дня не найден. Свяжитесь с поддержкой."
            )
            return

        user = await user_repo.get_user_by_telegram_id(session, message.from_user.id)

        # Has this user already received this exact daily prediction?
        from bot.database.models import UserPrediction
        already = await session.execute(
            select(UserPrediction).where(
                UserPrediction.user_id == user.id,
                UserPrediction.prediction_id == prediction.id,
            )
        )
        if already.scalar_one_or_none():
            await message.answer(
                "ℹ️ Вы уже получили прогноз на сегодня.\n\n"
                "Загляните завтра — будет новый!"
            )
            return

        await prediction_repo.assign_prediction_to_user(
            session, user_id=user.id, prediction_id=prediction.id,
        )
        if source == "trial":
            await user_repo.mark_free_trial_used(session, user.id)
        elif source == "bonus":
            await user_repo.consume_bonus_prediction(session, user.id)

    limiter.record(message.from_user.id, "free_prediction")

    await message.answer(
        format_prediction(prediction, prediction.events),
        parse_mode="HTML",
    )


# ===== PAID PREDICTIONS =====

TIER_MAP = {
    "tier_1": (PredictionTier.TIER_1, settings.PRICE_TIER_1),
    "tier_2": (PredictionTier.TIER_2, settings.PRICE_TIER_2),
    "tier_3": (PredictionTier.TIER_3, settings.PRICE_TIER_3),
}


@router.message(F.text == "💎 Платные прогнозы")
async def paid_predictions_menu(message: Message):
    await message.answer(
        "Выберите тариф — диапазон коэффициентов и цена:\n\n"
        "После оплаты администратор подберёт для вас персональный прогноз "
        "и пришлёт его в течение нескольких минут.",
        reply_markup=tiers_keyboard(),
    )


@router.callback_query(F.data.in_({"tier_1", "tier_2", "tier_3"}))
async def on_tier_selected(callback: CallbackQuery):
    if callback.from_user is None or callback.message is None:
        return

    tier_data = TIER_MAP.get(callback.data)
    if not tier_data:
        await callback.answer()
        return

    tier, price = tier_data

    if not settings.PAYMENT_WALLET_ADDRESS:
        await callback.message.answer(
            "❌ Сервис оплаты временно недоступен. Свяжитесь с поддержкой."
        )
        await callback.answer()
        return

    async with async_session() as session:
        user = await user_repo.get_user_by_telegram_id(session, callback.from_user.id)
        if not user:
            await callback.answer()
            return

        # Admin doesn't need to pay
        if user.is_admin:
            await callback.message.answer(
                "ℹ️ Вы админ. Используйте /send <payment_id> для отправки прогноза "
                "конкретному пользователю или /free_today для прогноза дня."
            )
            await callback.answer()
            return

        payment = await payment_repo.create_payment(
            session=session,
            user_id=user.id,
            tier=tier,
            amount_usdt=price,
            wallet_address=settings.PAYMENT_WALLET_ADDRESS,
        )

    text = get_payment_instructions(
        amount=payment.expected_amount,
        wallet=payment.wallet_address,
        payment_id=payment.id,
    )
    await callback.message.answer(
        text,
        parse_mode="HTML",
        reply_markup=payment_check_keyboard(payment.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("check_payment:"))
async def on_check_payment(callback: CallbackQuery, bot: Bot):
    if callback.from_user is None or callback.message is None:
        return

    payment_id = int(callback.data.split(":")[1])

    async with async_session() as session:
        payment = await payment_repo.get_payment(session, payment_id)
        if not payment:
            await callback.answer("Платёж не найден.", show_alert=True)
            return
        user = await user_repo.get_user_by_telegram_id(session, callback.from_user.id)
        if not user or payment.user_id != user.id:
            await callback.answer("Это не ваш платёж.", show_alert=True)
            return

        if payment.status == PaymentStatus.AWAITING:
            await callback.answer(PAYMENT_NOT_FOUND_YET, show_alert=True)
            return
        if payment.status == PaymentStatus.EXPIRED:
            await callback.answer("Платёж просрочен. Создайте новый.", show_alert=True)
            return
        if payment.status != PaymentStatus.CONFIRMED:
            await callback.answer("Не удалось подтвердить платёж.", show_alert=True)
            return

        already_notified = payment.prediction_sent

    if not already_notified:
        await _notify_admin_about_payment(bot, payment, user)

    await callback.message.answer(
        "✅ <b>Оплата подтверждена!</b>\n\n"
        "Администратор уже уведомлён и подберёт для вас персональный прогноз. "
        "Обычно это занимает 5–30 минут. Вы получите его прямо сюда.",
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cancel_payment:"))
async def on_cancel_payment(callback: CallbackQuery):
    if callback.message is None:
        return
    await callback.message.edit_text("❌ Платёж отменён.")
    await callback.answer()


async def _notify_admin_about_payment(bot: Bot, payment, user) -> None:
    """Notify all admins about a new confirmed payment."""
    tier_label = {
        PredictionTier.TIER_1: f"Кэф {settings.TIER_1_COEF_MIN}–{settings.TIER_1_COEF_MAX} (${settings.PRICE_TIER_1:.0f})",
        PredictionTier.TIER_2: f"Кэф {settings.TIER_2_COEF_MIN}–{settings.TIER_2_COEF_MAX} (${settings.PRICE_TIER_2:.0f})",
        PredictionTier.TIER_3: f"Кэф {settings.TIER_3_COEF_MIN}–{settings.TIER_3_COEF_MAX} (${settings.PRICE_TIER_3:.0f})",
    }.get(payment.tier, payment.tier.value)

    name = user.first_name or "—"
    username_str = f"@{user.username}" if user.username else "—"

    text = (
        f"💰 <b>НОВАЯ ОПЛАТА</b>\n\n"
        f"👤 {name} ({username_str})\n"
        f"🆔 Telegram ID: <code>{user.telegram_id}</code>\n"
        f"💵 Тариф: <b>{tier_label}</b>\n"
        f"📦 Платёж #<code>{payment.id}</code>\n"
        f"💎 Сумма: <code>{payment.amount_usdt:.2f}</code> USDT "
        f"(точно поступило: <code>{payment.expected_amount:.4f}</code>)\n\n"
        f"➡️ Отправь прогноз командой:\n"
        f"<code>/send {payment.id}</code>"
    )
    await notify_admins(bot, text)

    # Mark notification sent
    async with async_session() as session:
        from bot.database.models import Payment
        p = await session.get(Payment, payment.id)
        if p:
            p.prediction_sent = True
            await session.commit()
