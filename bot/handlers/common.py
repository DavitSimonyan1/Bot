"""Common commands available everywhere: /help, /cancel."""
from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.utils.texts import HELP_TEXT


router = Router(name="common")


@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(HELP_TEXT, parse_mode="HTML")


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    current_state = await state.get_state()
    if current_state is None:
        await message.answer("Нечего отменять. Откройте /start для главного меню.")
        return
    await state.clear()
    await message.answer("✅ Действие отменено. Откройте /start для главного меню.")
