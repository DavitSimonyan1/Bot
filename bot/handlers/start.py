"""Start and onboarding handlers."""
import logging
from aiogram import Router, F
from aiogram.filters import CommandStart, CommandObject
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext

from bot.config import settings
from bot.database import async_session
from bot.database.repositories import user_repo
from bot.keyboards import (
    terms_keyboard, main_menu_keyboard, admin_menu_keyboard,
)
from bot.states import Onboarding
from bot.utils.texts import TERMS_TEXT, WELCOME_TEXT


logger = logging.getLogger(__name__)
router = Router(name="start")


@router.message(CommandStart(deep_link=True))
async def cmd_start_with_ref(message: Message, command: CommandObject, state: FSMContext):
    """Handle /start with a referral payload, e.g. /start ref_ABCDEF."""
    args = command.args or ""
    referrer_id: int | None = None

    if args.startswith("ref_"):
        ref_code = args[4:]
        async with async_session() as session:
            referrer = await user_repo.get_user_by_referral_code(session, ref_code)
            if referrer and referrer.telegram_id != message.from_user.id:
                referrer_id = referrer.id

    await _start_user(message, state, referrer_id=referrer_id)


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await _start_user(message, state)


async def _start_user(message: Message, state: FSMContext, referrer_id: int | None = None):
    if message.from_user is None:
        return

    async with async_session() as session:
        user, created = await user_repo.get_or_create_user(
            session,
            telegram_id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
            language_code=message.from_user.language_code,
            referrer_id=referrer_id,
        )

        # promote to admin if listed in env
        if message.from_user.id in settings.ADMIN_IDS and not user.is_admin:
            user.is_admin = True
            await session.commit()
            await session.refresh(user)

        if user.is_banned:
            await message.answer("🚫 Вы заблокированы в этом боте.")
            return

        if not user.agreed_to_terms:
            await state.set_state(Onboarding.waiting_for_terms)
            await message.answer(TERMS_TEXT, reply_markup=terms_keyboard(), parse_mode="HTML")
            return

    await _show_main_menu(message, user.is_admin)


async def _show_main_menu(message: Message, is_admin: bool):
    keyboard = admin_menu_keyboard() if is_admin else main_menu_keyboard()
    await message.answer(WELCOME_TEXT, reply_markup=keyboard, parse_mode="HTML")


@router.callback_query(F.data == "agree_terms", Onboarding.waiting_for_terms)
async def on_agree_terms(callback: CallbackQuery, state: FSMContext):
    if callback.from_user is None or callback.message is None:
        return
    async with async_session() as session:
        user = await user_repo.get_user_by_telegram_id(session, callback.from_user.id)
        if not user:
            await callback.answer("Ошибка: пользователь не найден.")
            return
        await user_repo.set_terms_agreed(session, user.id)
        is_admin = user.is_admin

    await state.clear()
    await callback.message.edit_text("✅ Спасибо! Условия приняты.")
    keyboard = admin_menu_keyboard() if is_admin else main_menu_keyboard()
    await callback.message.answer(WELCOME_TEXT, reply_markup=keyboard, parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "decline_terms", Onboarding.waiting_for_terms)
async def on_decline_terms(callback: CallbackQuery, state: FSMContext):
    if callback.message is None:
        return
    await state.clear()
    await callback.message.edit_text(
        "Без принятия условий пользоваться сервисом нельзя.\n\n"
        "Если передумаете — нажмите /start."
    )
    await callback.answer()
