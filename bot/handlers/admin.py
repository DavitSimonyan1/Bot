"""Admin handlers — manual prediction mode."""
import logging
from datetime import datetime

from aiogram import Router, F, Bot
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardButton, InlineKeyboardMarkup,
)
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from bot.database import async_session
from bot.database.models import (
    User, Prediction, Payment, PaymentStatus, PredictionStatus,
    PredictionTier, UserPrediction,
)
from bot.database.repositories import user_repo, prediction_repo, payment_repo
from bot.keyboards import admin_panel_keyboard
from bot.services.admin_service import (
    set_daily_free_prediction, get_daily_free_prediction_id, notify_admins,
)
from bot.states import AdminBroadcast, AdminBan, AdminPrediction
from bot.middlewares.admin_filter import AdminOnly
from bot.utils.prediction_parser import (
    parse_prediction, PredictionParseError, PREDICTION_FORMAT_EXAMPLE,
)
from bot.utils.texts import format_prediction


logger = logging.getLogger(__name__)
router = Router(name="admin")
router.message.filter(AdminOnly())
router.callback_query.filter(AdminOnly())


# ===== ADMIN PANEL =====

@router.message(F.text == "🛠 Админ-панель")
@router.message(Command("admin"))
async def admin_panel(message: Message):
    daily_id = await get_daily_free_prediction_id()
    daily_status = f"#{daily_id} установлен ✅" if daily_id else "не установлен ❌"

    text = (
        f"🛠 <b>Админ-панель</b>\n\n"
        f"📅 Прогноз дня: {daily_status}\n\n"
        f"<b>Команды:</b>\n"
        f"<code>/free_today</code> — задать прогноз дня (бесплатный)\n"
        f"<code>/send &lt;payment_id&gt;</code> — отправить прогноз оплатившему\n"
        f"<code>/settle &lt;prediction_id&gt; won|lost</code> — отметить результат\n"
        f"<code>/users</code> — список пользователей\n"
        f"<code>/user &lt;tg_id&gt;</code> — данные пользователя\n"
        f"<code>/payments</code> — последние платежи\n"
        f"<code>/help_admin</code> — формат ввода прогнозов"
    )
    await message.answer(text, reply_markup=admin_panel_keyboard(), parse_mode="HTML")


@router.message(Command("help_admin"))
async def help_admin(message: Message):
    await message.answer(PREDICTION_FORMAT_EXAMPLE, parse_mode="HTML")


# ===== USERS LIST (paginated) =====

PAGE_SIZE = 5


def _users_page_keyboard(page: int, total_pages: int) -> InlineKeyboardMarkup:
    buttons = []
    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="◀️", callback_data=f"users_page:{page-1}"))
    nav_row.append(InlineKeyboardButton(text=f"{page+1}/{total_pages}", callback_data="users_page_noop"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="▶️", callback_data=f"users_page:{page+1}"))
    if nav_row:
        buttons.append(nav_row)
    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def _render_users_page(page: int) -> tuple[str, InlineKeyboardMarkup]:
    async with async_session() as session:
        rows, total = await user_repo.get_users_page(session, page=page, page_size=PAGE_SIZE)

    if total == 0:
        return "👥 Пользователей пока нет.", InlineKeyboardMarkup(inline_keyboard=[])

    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)

    lines = [f"👥 <b>Пользователи</b> (всего: {total})\n"]
    for user, payments_count, total_spent, pred_count in rows:
        name = user.first_name or "—"
        username = f"@{user.username}" if user.username else "—"
        ban_marker = " 🚫" if user.is_banned else ""
        admin_marker = " 👑" if user.is_admin else ""
        joined = user.created_at.strftime("%d.%m.%Y")
        lines.append(
            f"<b>{name}</b>{admin_marker}{ban_marker} ({username})\n"
            f"  🆔 <code>{user.telegram_id}</code> • с {joined}\n"
            f"  📊 {pred_count} прогнозов • {payments_count} оплат на ${total_spent:.0f}\n"
            f"  🎁 Бонусов: {user.bonus_predictions}"
        )

    text = "\n\n".join(lines)
    keyboard = _users_page_keyboard(page, total_pages)
    return text, keyboard


@router.message(Command("users"))
@router.callback_query(F.data == "admin_users")
async def cmd_users(event):
    text, kb = await _render_users_page(0)
    if isinstance(event, Message):
        await event.answer(text, reply_markup=kb, parse_mode="HTML")
    else:
        if event.message:
            await event.message.answer(text, reply_markup=kb, parse_mode="HTML")
        await event.answer()


@router.callback_query(F.data.startswith("users_page:"))
async def on_users_page(callback: CallbackQuery):
    page = int(callback.data.split(":")[1])
    text, kb = await _render_users_page(page)
    if callback.message:
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:  # noqa: BLE001
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "users_page_noop")
async def on_users_page_noop(callback: CallbackQuery):
    await callback.answer()


@router.message(Command("user"))
async def lookup_user(message: Message):
    """/user <telegram_id> — show details about a specific user."""
    if not message.text:
        return
    parts = message.text.strip().split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("Использование: <code>/user &lt;telegram_id&gt;</code>", parse_mode="HTML")
        return
    target_id = int(parts[1])
    async with async_session() as session:
        target = await user_repo.get_user_by_telegram_id(session, target_id)
        if not target:
            await message.answer("Пользователь не найден.")
            return
        stats = await user_repo.get_user_stats(session, target.id)

    text = (
        f"👤 <b>{target.first_name or '—'}</b> (@{target.username or '—'})\n"
        f"🆔 <code>{target.telegram_id}</code>\n"
        f"📅 С {target.created_at.strftime('%d.%m.%Y')}\n"
        f"✅ Условия: {'да' if target.agreed_to_terms else 'нет'}\n"
        f"🎁 Бесплатный использован: {'да' if target.used_free_trial else 'нет'}\n"
        f"🎁 Бонусов: {target.bonus_predictions}\n"
        f"🤝 Приглашено: {stats['referrals_count']}\n"
        f"💎 Покупок: {stats['total_payments']} на ${stats['total_spent_usdt']:.2f}\n"
        f"🚫 Бан: {'да' if target.is_banned else 'нет'}\n"
        f"👑 Админ: {'да' if target.is_admin else 'нет'}"
    )
    await message.answer(text, parse_mode="HTML")


# ===== TOP USERS / STATS =====

@router.callback_query(F.data == "admin_top")
async def admin_top(callback: CallbackQuery):
    if callback.message is None:
        return
    async with async_session() as session:
        top = await user_repo.get_top_users(session, limit=10)
    if not top:
        await callback.message.answer("Пока нет данных.")
        await callback.answer()
        return
    lines = ["🏆 <b>Топ-10 участников по сумме покупок</b>\n"]
    medals = ["🥇", "🥈", "🥉"]
    for idx, (user, payments_count, total_spent) in enumerate(top):
        medal = medals[idx] if idx < 3 else f"{idx+1}."
        name = f"@{user.username}" if user.username else user.first_name or f"id{user.telegram_id}"
        lines.append(f"{medal} {name} — ${total_spent:.2f} ({payments_count} покупок)")
    await callback.message.answer("\n".join(lines), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "admin_stats")
async def admin_stats(callback: CallbackQuery):
    if callback.message is None:
        return
    async with async_session() as session:
        users_total = await session.scalar(select(func.count(User.id)))
        predictions_total = await session.scalar(select(func.count(Prediction.id)))
        won = await session.scalar(
            select(func.count(Prediction.id)).where(Prediction.status == PredictionStatus.WON)
        )
        lost = await session.scalar(
            select(func.count(Prediction.id)).where(Prediction.status == PredictionStatus.LOST)
        )
        pending = await session.scalar(
            select(func.count(Prediction.id)).where(Prediction.status == PredictionStatus.PENDING)
        )
        revenue = await session.scalar(
            select(func.coalesce(func.sum(Payment.amount_usdt), 0))
            .where(Payment.status == PaymentStatus.CONFIRMED)
        )
        confirmed_payments = await session.scalar(
            select(func.count(Payment.id)).where(Payment.status == PaymentStatus.CONFIRMED)
        )
    settled = (won or 0) + (lost or 0)
    win_rate = (won / settled * 100) if settled else 0
    text = (
        f"📈 <b>Статистика сервиса</b>\n\n"
        f"👥 Пользователей: <b>{users_total}</b>\n"
        f"🎯 Прогнозов выдано: <b>{predictions_total}</b>\n"
        f"  ✅ Зашло: <b>{won}</b>\n"
        f"  ❌ Не зашло: <b>{lost}</b>\n"
        f"  ⏳ Ждут результата: <b>{pending}</b>\n"
        f"  📊 Винрейт: <b>{win_rate:.1f}%</b>\n\n"
        f"💰 Выручка: <b>${float(revenue or 0):.2f}</b>\n"
        f"💳 Оплат: <b>{confirmed_payments}</b>"
    )
    await callback.message.answer(text, parse_mode="HTML")
    await callback.answer()


# ===== PAYMENTS =====

@router.message(Command("payments"))
@router.callback_query(F.data == "admin_payments")
async def admin_payments(event):
    async with async_session() as session:
        result = await session.execute(
            select(Payment).order_by(Payment.created_at.desc()).limit(15)
        )
        payments = list(result.scalars().all())

    if not payments:
        text = "Платежей пока нет."
    else:
        status_emoji = {
            PaymentStatus.AWAITING: "⏳",
            PaymentStatus.CONFIRMED: "✅",
            PaymentStatus.EXPIRED: "⌛",
            PaymentStatus.FAILED: "❌",
        }
        lines = ["💳 <b>Последние платежи</b>\n"]
        for p in payments:
            emoji = status_emoji.get(p.status, "•")
            date_str = p.created_at.strftime("%d.%m %H:%M")
            sent_marker = " 📤" if p.prediction_sent else ""
            lines.append(
                f"{emoji} <code>#{p.id}</code>{sent_marker} {date_str} • "
                f"user <code>{p.user_id}</code> • ${p.amount_usdt:.0f}"
            )
        lines.append(
            "\n💡 Команды:\n"
            "<code>/send &lt;payment_id&gt;</code> — отправить прогноз\n"
            "<code>/confirm &lt;payment_id&gt; &lt;tx&gt;</code> — подтвердить вручную"
        )
        text = "\n".join(lines)

    if isinstance(event, Message):
        await event.answer(text, parse_mode="HTML")
    else:
        if event.message:
            await event.message.answer(text, parse_mode="HTML")
        await event.answer()


@router.message(Command("confirm"))
async def admin_confirm_payment(message: Message, bot: Bot):
    if not message.text:
        return
    parts = message.text.strip().split(maxsplit=2)
    if len(parts) < 3:
        await message.answer(
            "Использование: <code>/confirm &lt;payment_id&gt; &lt;tx_hash&gt;</code>",
            parse_mode="HTML",
        )
        return
    try:
        payment_id = int(parts[1])
    except ValueError:
        await message.answer("payment_id должен быть числом.")
        return
    tx_hash = parts[2].strip()

    async with async_session() as session:
        payment = await payment_repo.confirm_payment(session, payment_id, tx_hash)
        if not payment:
            await message.answer("Платёж не найден или уже не AWAITING.")
            return
        target_user = await session.get(User, payment.user_id)

    await message.answer(f"✅ Платёж #{payment_id} подтверждён вручную.")

    if target_user:
        try:
            await bot.send_message(
                target_user.telegram_id,
                "✅ Ваш платёж подтверждён администратором. Скоро вы получите прогноз.",
            )
        except Exception:  # noqa: BLE001
            pass
        # Trigger admin notification
        from bot.handlers.predictions import _notify_admin_about_payment
        await _notify_admin_about_payment(bot, payment, target_user)


# ===== /free_today : set daily free prediction =====

@router.message(Command("free_today"))
async def cmd_free_today(message: Message, state: FSMContext):
    await state.set_state(AdminPrediction.waiting_for_daily_free)
    await message.answer(
        "📝 Отправь прогноз дня (бесплатный, кэф 1.5–2.0).\n\n"
        f"{PREDICTION_FORMAT_EXAMPLE}\n\n"
        "Или /cancel для отмены.",
        parse_mode="HTML",
    )


@router.message(AdminPrediction.waiting_for_daily_free)
async def receive_daily_free(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Нужен текст прогноза.")
        return

    try:
        events = parse_prediction(message.text)
    except PredictionParseError as exc:
        await message.answer(f"❌ {exc}")
        return

    total_coef = 1.0
    for e in events:
        total_coef *= e.coefficient

    async with async_session() as session:
        prediction = await prediction_repo.create_prediction(
            session=session,
            tier=PredictionTier.FREE,
            events=[e.as_event_dict() for e in events],
            description="Daily free prediction",
        )
    await set_daily_free_prediction(prediction.id)
    await state.clear()

    async with async_session() as session:
        result = await session.execute(
            select(Prediction)
            .where(Prediction.id == prediction.id)
            .options(selectinload(Prediction.events))
        )
        prediction = result.scalar_one()

    preview = format_prediction(prediction, prediction.events)
    await message.answer(
        f"✅ <b>Прогноз дня сохранён (#{prediction.id}, кэф {total_coef:.2f})</b>\n\n"
        f"Теперь любой пользователь, нажимающий «🎯 Бесплатный прогноз», получит:\n\n"
        f"{preview}",
        parse_mode="HTML",
    )


# ===== /send : send prediction to a paying user =====

@router.message(Command("send"))
async def cmd_send(message: Message, state: FSMContext):
    if not message.text:
        return
    parts = message.text.strip().split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("Использование: <code>/send &lt;payment_id&gt;</code>", parse_mode="HTML")
        return

    payment_id = int(parts[1])
    async with async_session() as session:
        payment = await payment_repo.get_payment(session, payment_id)
        if not payment:
            await message.answer("Платёж не найден.")
            return
        if payment.status != PaymentStatus.CONFIRMED:
            await message.answer(f"Платёж не подтверждён (статус: {payment.status.value}).")
            return
        target_user = await session.get(User, payment.user_id)
        if not target_user:
            await message.answer("Пользователь не найден.")
            return

    tier_label = {
        PredictionTier.TIER_1: f"{settings_helper('TIER_1_COEF_MIN')}–{settings_helper('TIER_1_COEF_MAX')}",
        PredictionTier.TIER_2: f"{settings_helper('TIER_2_COEF_MIN')}–{settings_helper('TIER_2_COEF_MAX')}",
        PredictionTier.TIER_3: f"{settings_helper('TIER_3_COEF_MIN')}–{settings_helper('TIER_3_COEF_MAX')}",
    }.get(payment.tier, "?")

    await state.set_state(AdminPrediction.waiting_for_user_prediction)
    await state.update_data(payment_id=payment_id, target_user_id=target_user.id, target_tg=target_user.telegram_id, tier=payment.tier.value)

    await message.answer(
        f"📝 Введи прогноз для пользователя:\n"
        f"👤 <b>{target_user.first_name or '—'}</b> (@{target_user.username or '—'})\n"
        f"💎 Тариф: <b>{payment.tier.value}</b> (диапазон {tier_label})\n\n"
        f"{PREDICTION_FORMAT_EXAMPLE}\n\n"
        f"Или /cancel для отмены.",
        parse_mode="HTML",
    )


def settings_helper(name: str) -> str:
    """Read a settings value by name as string (for label formatting)."""
    from bot.config import settings as s
    return str(getattr(s, name, "?"))


@router.message(AdminPrediction.waiting_for_user_prediction)
async def receive_user_prediction(message: Message, state: FSMContext, bot: Bot):
    if not message.text:
        await message.answer("Нужен текст прогноза.")
        return

    try:
        events = parse_prediction(message.text)
    except PredictionParseError as exc:
        await message.answer(f"❌ {exc}")
        return

    data = await state.get_data()
    payment_id = data["payment_id"]
    target_user_id = data["target_user_id"]
    target_tg = data["target_tg"]
    tier_str = data["tier"]
    tier = PredictionTier(tier_str)

    async with async_session() as session:
        prediction = await prediction_repo.create_prediction(
            session=session,
            tier=tier,
            events=[e.as_event_dict() for e in events],
            description=f"Manual prediction for payment #{payment_id}",
        )
        await prediction_repo.assign_prediction_to_user(
            session, user_id=target_user_id, prediction_id=prediction.id, payment_id=payment_id,
        )
        # Reward referrer with a bonus prediction
        target = await session.get(User, target_user_id)
        if target and target.referrer_id:
            await user_repo.add_bonus_prediction(session, target.referrer_id, count=1)

        result = await session.execute(
            select(Prediction)
            .where(Prediction.id == prediction.id)
            .options(selectinload(Prediction.events))
        )
        prediction = result.scalar_one()

    await state.clear()

    formatted = format_prediction(prediction, prediction.events)
    try:
        await bot.send_message(target_tg, formatted, parse_mode="HTML")
        await message.answer(
            f"✅ Прогноз #{prediction.id} (кэф {prediction.total_coefficient:.2f}) "
            f"отправлен пользователю <code>{target_tg}</code>.",
            parse_mode="HTML",
        )
    except Exception as exc:  # noqa: BLE001
        await message.answer(
            f"⚠️ Прогноз сохранён (#{prediction.id}), но отправка не удалась: {exc}\n"
            f"Скорее всего, пользователь заблокировал бота."
        )


# ===== /settle : mark prediction result =====

@router.message(Command("settle"))
async def cmd_settle(message: Message, bot: Bot):
    """/settle <prediction_id> <won|lost|cancelled>"""
    if not message.text:
        return
    parts = message.text.strip().split()
    if len(parts) < 3:
        await message.answer(
            "Использование: <code>/settle &lt;prediction_id&gt; &lt;won|lost|cancelled&gt;</code>",
            parse_mode="HTML",
        )
        return
    try:
        pred_id = int(parts[1])
    except ValueError:
        await message.answer("prediction_id должен быть числом.")
        return

    status_map = {
        "won": PredictionStatus.WON,
        "lost": PredictionStatus.LOST,
        "cancelled": PredictionStatus.CANCELLED,
        "win": PredictionStatus.WON,
        "loss": PredictionStatus.LOST,
        "1": PredictionStatus.WON,
        "0": PredictionStatus.LOST,
    }
    new_status = status_map.get(parts[2].lower())
    if not new_status:
        await message.answer("Статус: won / lost / cancelled")
        return

    async with async_session() as session:
        result = await session.execute(
            select(Prediction)
            .where(Prediction.id == pred_id)
            .options(selectinload(Prediction.events))
        )
        prediction = result.scalar_one_or_none()
        if not prediction:
            await message.answer("Прогноз не найден.")
            return
        prediction.status = new_status
        prediction.settled_at = datetime.utcnow()
        # also update events for consistency
        for e in prediction.events:
            if e.status == PredictionStatus.PENDING:
                e.status = new_status
        await session.commit()

        unnotified = await prediction_repo.get_unnotified_user_predictions(session, pred_id)

    # Notify each user who received this prediction
    notified = 0
    for up in unnotified:
        async with async_session() as session:
            user = await session.get(User, up.user_id)
        if not user:
            continue
        if new_status == PredictionStatus.WON:
            text = (
                f"✅ <b>Прогноз #{pred_id} зашёл!</b>\n"
                f"Общий кэф: <b>{prediction.total_coefficient:.2f}</b>\n\n"
                f"Поздравляем!"
            )
        elif new_status == PredictionStatus.LOST:
            text = (
                f"❌ <b>Прогноз #{pred_id} не зашёл.</b>\n\n"
                f"К сожалению, на этот раз не получилось. Удача обязательно вернётся!"
            )
        else:
            text = f"🚫 <b>Прогноз #{pred_id} отменён.</b>"

        try:
            await bot.send_message(user.telegram_id, text, parse_mode="HTML")
            async with async_session() as session:
                await prediction_repo.mark_user_prediction_notified(session, up.id)
            notified += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to notify user %s: %s", user.telegram_id, exc)

    await message.answer(
        f"✅ Прогноз #{pred_id} помечен как <b>{new_status.value}</b>. "
        f"Уведомлено пользователей: {notified}.",
        parse_mode="HTML",
    )


# ===== BAN / UNBAN =====

@router.callback_query(F.data == "admin_ban_prompt")
async def admin_ban_prompt(callback: CallbackQuery, state: FSMContext):
    if callback.message is None:
        return
    await state.set_state(AdminBan.waiting_for_user_id)
    await callback.message.answer("Отправьте Telegram ID пользователя для блокировки.")
    await callback.answer()


@router.message(AdminBan.waiting_for_user_id)
async def admin_ban_apply(message: Message, state: FSMContext):
    if not message.text or not message.text.strip().isdigit():
        await message.answer("Нужен числовой Telegram ID.")
        return
    target_id = int(message.text.strip())
    async with async_session() as session:
        target = await user_repo.get_user_by_telegram_id(session, target_id)
        if not target:
            await message.answer("Пользователь не найден.")
            await state.clear()
            return
        target.is_banned = True
        await session.commit()
    await state.clear()
    await message.answer(f"🚫 Пользователь {target_id} заблокирован.")


@router.callback_query(F.data == "admin_unban_prompt")
async def admin_unban_prompt(callback: CallbackQuery, state: FSMContext):
    if callback.message is None:
        return
    await state.set_state(AdminBan.waiting_for_unban_id)
    await callback.message.answer("Отправьте Telegram ID для разблокировки.")
    await callback.answer()


@router.message(AdminBan.waiting_for_unban_id)
async def admin_unban_apply(message: Message, state: FSMContext):
    if not message.text or not message.text.strip().isdigit():
        await message.answer("Нужен числовой Telegram ID.")
        return
    target_id = int(message.text.strip())
    async with async_session() as session:
        target = await user_repo.get_user_by_telegram_id(session, target_id)
        if not target:
            await message.answer("Пользователь не найден.")
            await state.clear()
            return
        target.is_banned = False
        await session.commit()
    await state.clear()
    await message.answer(f"✅ Пользователь {target_id} разблокирован.")


# ===== BROADCAST =====

@router.callback_query(F.data == "admin_broadcast")
async def admin_broadcast_prompt(callback: CallbackQuery, state: FSMContext):
    if callback.message is None:
        return
    await state.set_state(AdminBroadcast.waiting_for_message)
    await callback.message.answer(
        "📢 Отправьте сообщение для рассылки. Поддерживается HTML.\n"
        "Или /cancel для отмены."
    )
    await callback.answer()


@router.message(AdminBroadcast.waiting_for_message)
async def admin_broadcast_send(message: Message, state: FSMContext, bot: Bot):
    if not message.text:
        await message.answer("Можно отправлять только текст.")
        return
    await state.clear()
    text = message.text

    async with async_session() as session:
        result = await session.execute(
            select(User.telegram_id).where(
                User.is_banned.is_(False),
                User.agreed_to_terms.is_(True),
            )
        )
        recipients = [row[0] for row in result.all()]

    sent = 0
    failed = 0
    for tg_id in recipients:
        try:
            await bot.send_message(tg_id, text, parse_mode="HTML")
            sent += 1
        except Exception:  # noqa: BLE001
            failed += 1

    await message.answer(f"📢 Рассылка завершена.\n✅ Доставлено: {sent}\n❌ Ошибок: {failed}")
