"""FSM states."""
from aiogram.fsm.state import State, StatesGroup


class Onboarding(StatesGroup):
    waiting_for_terms = State()


class Payment(StatesGroup):
    waiting_for_confirmation = State()


class AdminBroadcast(StatesGroup):
    waiting_for_message = State()


class AdminBan(StatesGroup):
    waiting_for_user_id = State()
    waiting_for_unban_id = State()


class AdminPrediction(StatesGroup):
    """Manual prediction entry by admin."""
    waiting_for_daily_free = State()       # /free_today flow
    waiting_for_user_prediction = State()  # /send <payment_id> flow
    waiting_for_settle = State()           # /settle <prediction_id> flow
