"""Global error handler — catches all unhandled exceptions in handlers."""
import logging

from aiogram import Router
from aiogram.types import ErrorEvent, Message, CallbackQuery


logger = logging.getLogger(__name__)
router = Router(name="errors")


@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    """Catch-all for handler exceptions.

    Returns True to mark the error as handled (so the framework doesn't retry).
    """
    logger.exception(
        "Unhandled exception in handler: %s | update=%s",
        event.exception, event.update.update_id if event.update else None,
    )

    # Try to notify the user gracefully
    try:
        update = event.update
        if update is None:
            return True

        if update.message:
            await update.message.answer(
                "⚠️ Что-то пошло не так. Попробуйте ещё раз через минуту "
                "или свяжитесь с поддержкой."
            )
        elif update.callback_query:
            await update.callback_query.answer(
                "⚠️ Ошибка. Попробуйте ещё раз.",
                show_alert=True,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to notify user about error: %s", exc)

    return True
