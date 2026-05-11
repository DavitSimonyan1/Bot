"""Prediction repository."""
from datetime import datetime
from typing import Optional, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.database.models import (
    Prediction, PredictionEvent, UserPrediction,
    PredictionTier, PredictionStatus,
)


async def create_prediction(
    session: AsyncSession,
    tier: PredictionTier,
    events: List[dict],
    description: Optional[str] = None,
) -> Prediction:
    """Create a prediction with one or more events.

    `events` is a list of dicts with keys:
        fixture_id, league, home_team, away_team, match_datetime,
        market, pick, coefficient, confidence
    """
    total_coef = 1.0
    for e in events:
        total_coef *= float(e["coefficient"])

    prediction = Prediction(
        tier=tier,
        total_coefficient=round(total_coef, 2),
        description=description,
    )
    session.add(prediction)
    await session.flush()

    for e in events:
        event = PredictionEvent(
            prediction_id=prediction.id,
            fixture_id=e.get("fixture_id"),
            league=e["league"],
            home_team=e["home_team"],
            away_team=e["away_team"],
            match_datetime=e["match_datetime"],
            market=e["market"],
            pick=e["pick"],
            coefficient=float(e["coefficient"]),
            confidence=e.get("confidence"),
        )
        session.add(event)

    await session.commit()
    await session.refresh(prediction, attribute_names=["events"])
    return prediction


async def assign_prediction_to_user(
    session: AsyncSession,
    user_id: int,
    prediction_id: int,
    payment_id: Optional[int] = None,
) -> UserPrediction:
    up = UserPrediction(
        user_id=user_id,
        prediction_id=prediction_id,
        payment_id=payment_id,
    )
    session.add(up)
    await session.commit()
    await session.refresh(up)
    return up


async def get_user_predictions(
    session: AsyncSession, user_id: int, limit: int = 50
) -> List[UserPrediction]:
    result = await session.execute(
        select(UserPrediction)
        .where(UserPrediction.user_id == user_id)
        .options(
            selectinload(UserPrediction.prediction).selectinload(Prediction.events)
        )
        .order_by(UserPrediction.delivered_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def get_pending_predictions_to_settle(
    session: AsyncSession,
) -> List[Prediction]:
    """Predictions whose all events are in the past but not yet settled."""
    now = datetime.utcnow()
    result = await session.execute(
        select(Prediction)
        .where(Prediction.status == PredictionStatus.PENDING)
        .options(selectinload(Prediction.events))
    )
    candidates = list(result.scalars().all())
    return [p for p in candidates if all(e.match_datetime < now for e in p.events)]


async def settle_event(
    session: AsyncSession,
    event_id: int,
    status: PredictionStatus,
    actual_result: Optional[str] = None,
) -> None:
    event = await session.get(PredictionEvent, event_id)
    if event:
        event.status = status
        event.actual_result = actual_result
        await session.commit()


async def settle_prediction(
    session: AsyncSession,
    prediction_id: int,
) -> Optional[PredictionStatus]:
    """Compute parlay result based on event statuses. All must be WON for slip to win."""
    result = await session.execute(
        select(Prediction)
        .where(Prediction.id == prediction_id)
        .options(selectinload(Prediction.events))
    )
    prediction = result.scalar_one_or_none()
    if not prediction:
        return None

    statuses = {e.status for e in prediction.events}
    if PredictionStatus.PENDING in statuses:
        return None

    if PredictionStatus.LOST in statuses:
        prediction.status = PredictionStatus.LOST
    elif statuses == {PredictionStatus.WON}:
        prediction.status = PredictionStatus.WON
    else:
        prediction.status = PredictionStatus.CANCELLED

    prediction.settled_at = datetime.utcnow()
    await session.commit()
    return prediction.status


async def get_unnotified_user_predictions(
    session: AsyncSession,
    prediction_id: int,
) -> List[UserPrediction]:
    result = await session.execute(
        select(UserPrediction)
        .where(
            UserPrediction.prediction_id == prediction_id,
            UserPrediction.notified_result.is_(False),
        )
    )
    return list(result.scalars().all())


async def mark_user_prediction_notified(
    session: AsyncSession, user_prediction_id: int
) -> None:
    up = await session.get(UserPrediction, user_prediction_id)
    if up:
        up.notified_result = True
        await session.commit()
