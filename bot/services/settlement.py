"""Settles predictions whose matches have ended and notifies users.

For each unsettled prediction:
1. Check via API-Football if all fixtures are FT (full-time) or finished.
2. For each event, evaluate the pick against the actual result.
3. If all events are decided — set prediction status (won if all won, else lost).
4. Notify each user who received this prediction.
"""
import logging
from datetime import datetime
from typing import Optional

from aiogram import Bot
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from bot.database import async_session
from bot.database.models import (
    Prediction, PredictionEvent, PredictionStatus, User, UserPrediction,
)
from bot.database.repositories import prediction_repo, user_repo
from bot.services.api_football import APIFootballClient


logger = logging.getLogger(__name__)


# Statuses that mean the match is fully over (api-football short codes)
FINISHED_STATUSES = {"FT", "AET", "PEN"}
CANCELLED_STATUSES = {"PST", "CANC", "ABD", "AWD", "WO"}


def _evaluate_event(event: PredictionEvent, fixture_data: dict) -> Optional[PredictionStatus]:
    status_short = fixture_data.get("fixture", {}).get("status", {}).get("short", "")
    if status_short in CANCELLED_STATUSES:
        return PredictionStatus.CANCELLED
    if status_short not in FINISHED_STATUSES:
        return None  # not ready yet

    goals = fixture_data.get("goals", {})
    home_goals = goals.get("home")
    away_goals = goals.get("away")
    if home_goals is None or away_goals is None:
        return None

    teams = fixture_data.get("teams", {})
    home_winner = teams.get("home", {}).get("winner")
    away_winner = teams.get("away", {}).get("winner")
    total = home_goals + away_goals
    btts = home_goals > 0 and away_goals > 0

    market = event.market
    pick = event.pick.lower()

    if market == "winner":
        if "home" in pick and home_winner is True:
            return PredictionStatus.WON
        if "away" in pick and away_winner is True:
            return PredictionStatus.WON
        return PredictionStatus.LOST

    if market == "double_chance":
        # Home/Draw — wins if home wins OR draw
        # Draw/Away — wins if draw OR away wins
        is_draw = home_winner is None and away_winner is None
        if "home/draw" in pick and (home_winner is True or is_draw):
            return PredictionStatus.WON
        if "draw/away" in pick and (away_winner is True or is_draw):
            return PredictionStatus.WON
        return PredictionStatus.LOST

    if market == "total":
        # "over 2.5" / "under 2.5"
        try:
            threshold = float(pick.split()[-1])
        except ValueError:
            return None
        if "over" in pick and total > threshold:
            return PredictionStatus.WON
        if "under" in pick and total < threshold:
            return PredictionStatus.WON
        return PredictionStatus.LOST

    if market == "btts":
        if "yes" in pick and btts:
            return PredictionStatus.WON
        if "no" in pick and not btts:
            return PredictionStatus.WON
        return PredictionStatus.LOST

    return None


async def settle_pending_predictions(bot: Bot) -> int:
    """Run one settlement cycle. Returns number of predictions settled."""
    async with async_session() as session:
        candidates = await prediction_repo.get_pending_predictions_to_settle(session)

    if not candidates:
        return 0

    client = APIFootballClient()
    settled_count = 0
    try:
        for prediction in candidates:
            all_ready = True
            for event in prediction.events:
                if event.status != PredictionStatus.PENDING:
                    continue
                if not event.fixture_id:
                    all_ready = False
                    continue
                resp = await client._request("/fixtures", {"id": event.fixture_id})
                items = resp.get("response", [])
                if not items:
                    all_ready = False
                    continue
                fixture_data = items[0]
                outcome = _evaluate_event(event, fixture_data)
                if outcome is None:
                    all_ready = False
                    continue
                async with async_session() as session:
                    actual = (
                        f"{fixture_data.get('goals', {}).get('home')}:"
                        f"{fixture_data.get('goals', {}).get('away')}"
                    )
                    await prediction_repo.settle_event(session, event.id, outcome, actual)

            if not all_ready:
                continue

            async with async_session() as session:
                final_status = await prediction_repo.settle_prediction(session, prediction.id)
                if final_status is None:
                    continue
                user_predictions = await prediction_repo.get_unnotified_user_predictions(
                    session, prediction.id
                )

            for up in user_predictions:
                async with async_session() as session:
                    user = await session.get(User, up.user_id)
                if not user:
                    continue
                await _notify_user(bot, user.telegram_id, prediction, final_status)
                async with async_session() as session:
                    await prediction_repo.mark_user_prediction_notified(session, up.id)

            settled_count += 1
    finally:
        await client.close()

    return settled_count


async def _notify_user(
    bot: Bot,
    telegram_id: int,
    prediction: Prediction,
    status: PredictionStatus,
) -> None:
    if status == PredictionStatus.WON:
        text = (
            f"✅ <b>Прогноз #{prediction.id} зашёл!</b>\n"
            f"Общий кэф: <b>{prediction.total_coefficient:.2f}</b>\n\n"
            f"Поздравляем! Загляните в личный кабинет — там вся история."
        )
    elif status == PredictionStatus.LOST:
        text = (
            f"❌ <b>Прогноз #{prediction.id} не зашёл.</b>\n\n"
            f"К сожалению, на этот раз не получилось. Помните: спортивные ставки — "
            f"это игра вероятностей. Удача обязательно вернётся!"
        )
    else:
        text = (
            f"🚫 <b>Прогноз #{prediction.id} отменён.</b>\n\n"
            f"Один или несколько матчей были отменены или перенесены."
        )

    try:
        await bot.send_message(telegram_id, text, parse_mode="HTML")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to notify %s about prediction %s: %s", telegram_id, prediction.id, exc)
