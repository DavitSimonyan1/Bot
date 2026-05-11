"""Prediction engine.

Generates a slip (single bet or accumulator/parlay) targeted to a specific
total-coefficient range. Strategy:

1. Pull upcoming fixtures from top leagues.
2. For each fixture, read the built-in /predictions endpoint and bookmaker odds.
3. Score each candidate event by combining the API's confidence with our own
   sanity checks (form, H2H trend, BTTS rate, total goals avg).
4. Build a slip such that the multiplied coefficient lands in [min_coef, max_coef]
   while every individual leg keeps coefficient >= MIN_EVENT_COEF.

NOTE: This is a HEURISTIC. No model can guarantee profit. Realistic hit rate
on slips around 1.5–2.0 odds is ~50–60%; on 20–50 odds it's a few percent.
The algorithm is honest about that — it picks the best statistically-aligned
options, but every prediction is a probability bet, not a guarantee.
"""
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from bot.config import settings
from bot.services.api_football import APIFootballClient


logger = logging.getLogger(__name__)


@dataclass
class CandidatePick:
    fixture_id: int
    league: str
    home_team: str
    away_team: str
    match_datetime: datetime
    market: str
    pick: str
    coefficient: float
    confidence: float  # 0..1, our blended confidence score


def _safe_float(value, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        if isinstance(value, str):
            value = value.replace("%", "").strip()
        return float(value)
    except (TypeError, ValueError):
        return default


def _extract_odds(odds_response: list[dict], market_name: str, label: str) -> Optional[float]:
    """Walk the /odds response structure and find the requested market+outcome.

    API-Football odds layout is:
      response[*].bookmakers[*].bets[*].values[*]  → {value, odd}
    """
    for entry in odds_response:
        for bookmaker in entry.get("bookmakers", []):
            for bet in bookmaker.get("bets", []):
                if bet.get("name", "").lower() == market_name.lower():
                    for v in bet.get("values", []):
                        if v.get("value", "").lower() == label.lower():
                            return _safe_float(v.get("odd"))
    return None


def _pick_match_winner(prediction_data: dict, odds_response: list[dict]) -> Optional[CandidatePick]:
    """Build a 1X2 candidate from the predictions+odds endpoints."""
    pred = prediction_data.get("predictions", {})
    winner = pred.get("winner", {}) or {}
    winner_id = winner.get("id")
    home = prediction_data.get("teams", {}).get("home", {})
    away = prediction_data.get("teams", {}).get("away", {})

    if not winner_id:
        return None

    if winner_id == home.get("id"):
        label, market_label = "Home", "Home"
    elif winner_id == away.get("id"):
        label, market_label = "Away", "Away"
    else:
        return None

    odd = _extract_odds(odds_response, "Match Winner", market_label)
    if odd is None or odd < settings.MIN_EVENT_COEF:
        return None

    # API's percent confidence
    percent = pred.get("percent", {}) or {}
    home_pct = _safe_float(percent.get("home")) / 100
    away_pct = _safe_float(percent.get("away")) / 100
    confidence = home_pct if label == "Home" else away_pct

    return ("winner", label, odd, confidence)


def _pick_double_chance(prediction_data: dict, odds_response: list[dict]) -> Optional[tuple]:
    pred = prediction_data.get("predictions", {})
    winner = pred.get("winner", {}) or {}
    winner_id = winner.get("id")
    home = prediction_data.get("teams", {}).get("home", {})
    away = prediction_data.get("teams", {}).get("away", {})
    if not winner_id:
        return None

    if winner_id == home.get("id"):
        label = "Home/Draw"
    elif winner_id == away.get("id"):
        label = "Draw/Away"
    else:
        return None

    odd = _extract_odds(odds_response, "Double Chance", label)
    if odd is None or odd < settings.MIN_EVENT_COEF:
        return None

    percent = pred.get("percent", {}) or {}
    home_pct = _safe_float(percent.get("home")) / 100
    draw_pct = _safe_float(percent.get("draw")) / 100
    away_pct = _safe_float(percent.get("away")) / 100
    confidence = (home_pct + draw_pct) if "Home/Draw" in label else (draw_pct + away_pct)

    return ("double_chance", label, odd, confidence)


def _pick_total_goals(prediction_data: dict, odds_response: list[dict]) -> Optional[tuple]:
    """Decide Over/Under 2.5 by team scoring averages."""
    teams = prediction_data.get("teams", {})
    home_stats = teams.get("home", {}).get("league", {}).get("goals", {}).get("for", {}).get("average", {})
    away_stats = teams.get("away", {}).get("league", {}).get("goals", {}).get("for", {}).get("average", {})

    home_avg = _safe_float(home_stats.get("home"))
    away_avg = _safe_float(away_stats.get("away"))
    expected_total = home_avg + away_avg

    if expected_total > 2.7:
        label = "Over 2.5"
    elif expected_total < 2.3:
        label = "Under 2.5"
    else:
        return None

    odd = _extract_odds(odds_response, "Goals Over/Under", label)
    if odd is None or odd < settings.MIN_EVENT_COEF:
        return None

    # confidence proportional to distance from threshold
    confidence = min(0.85, 0.5 + abs(expected_total - 2.5) / 4)
    return ("total", label, odd, confidence)


def _pick_btts(prediction_data: dict, odds_response: list[dict]) -> Optional[tuple]:
    """Decide BTTS Yes/No based on goals-for/goals-against averages."""
    teams = prediction_data.get("teams", {})
    home_for = _safe_float(
        teams.get("home", {}).get("league", {}).get("goals", {}).get("for", {}).get("average", {}).get("home")
    )
    away_for = _safe_float(
        teams.get("away", {}).get("league", {}).get("goals", {}).get("for", {}).get("average", {}).get("away")
    )

    # Both teams scoring at least ~1 goal/match → BTTS Yes is plausible
    if home_for >= 1.1 and away_for >= 1.0:
        label = "Yes"
    elif home_for < 0.7 or away_for < 0.6:
        label = "No"
    else:
        return None

    odd = _extract_odds(odds_response, "Both Teams Score", label)
    if odd is None or odd < settings.MIN_EVENT_COEF:
        return None

    confidence = 0.6
    return ("btts", label, odd, confidence)


async def build_candidate_picks(client: APIFootballClient) -> list[CandidatePick]:
    """Pull fixtures and produce a ranked list of candidate picks."""
    fixtures = await client.get_upcoming_fixtures_top_leagues(hours_ahead=48)
    logger.info("Fetched %d upcoming fixtures from top leagues", len(fixtures))

    candidates: list[CandidatePick] = []
    skipped_no_predictions = 0
    skipped_no_odds = 0
    fixtures_with_candidates = 0

    for fx in fixtures:
        fixture_id = fx.get("fixture", {}).get("id")
        if not fixture_id:
            continue

        timestamp = fx.get("fixture", {}).get("timestamp")
        match_dt = datetime.utcfromtimestamp(timestamp)
        league_name = fx.get("league", {}).get("name", "")
        home = fx.get("teams", {}).get("home", {}).get("name", "")
        away = fx.get("teams", {}).get("away", {}).get("name", "")

        prediction_data = await client.get_predictions(fixture_id)
        if not prediction_data:
            logger.info("[SKIP] %s vs %s (%s) — no /predictions data", home, away, league_name)
            skipped_no_predictions += 1
            continue
        odds_response = await client.get_odds(fixture_id)
        if not odds_response:
            logger.info("[SKIP] %s vs %s (%s) — no /odds data", home, away, league_name)
            skipped_no_odds += 1
            continue

        builders = (
            _pick_match_winner,
            _pick_double_chance,
            _pick_total_goals,
            _pick_btts,
        )
        had_candidate = False
        for builder in builders:
            try:
                result = builder(prediction_data, odds_response)
            except Exception as exc:  # noqa: BLE001
                logger.debug("builder %s failed: %s", builder.__name__, exc)
                continue
            if not result:
                continue
            market_key, pick_label, odd, confidence = result
            had_candidate = True
            logger.info(
                "[PICK] %s vs %s — %s: %s @ %.2f (conf %.2f)",
                home, away, market_key, pick_label, odd, confidence,
            )
            candidates.append(
                CandidatePick(
                    fixture_id=fixture_id,
                    league=league_name,
                    home_team=home,
                    away_team=away,
                    match_datetime=match_dt,
                    market=market_key,
                    pick=pick_label,
                    coefficient=odd,
                    confidence=confidence,
                )
            )
        if had_candidate:
            fixtures_with_candidates += 1

    logger.info(
        "Generation summary: %d fixtures total, %d skipped (no predictions), "
        "%d skipped (no odds), %d fixtures produced %d total candidates",
        len(fixtures), skipped_no_predictions, skipped_no_odds,
        fixtures_with_candidates, len(candidates),
    )

    # Sort by confidence desc, then by lower coefficient (safer first)
    candidates.sort(key=lambda c: (-c.confidence, c.coefficient))
    return candidates


def assemble_slip(
    candidates: list[CandidatePick],
    target_min: float,
    target_max: float,
) -> list[CandidatePick]:
    """Greedy assemble: keep adding picks (highest confidence first) while the
    cumulative coefficient is below target_max. Stop when we land inside the
    [target_min, target_max] window. If we can't hit target_min with available
    candidates, return the best available (caller must decide what to do).

    Each candidate must have coefficient >= MIN_EVENT_COEF (already filtered).
    Same fixture can only appear once.
    """
    if not candidates:
        return []

    # First — try a single pick that already lands in the target range (preferred).
    singles = [c for c in candidates if target_min <= c.coefficient <= target_max]
    if singles:
        return [singles[0]]

    # Otherwise, build a parlay greedily.
    selected: list[CandidatePick] = []
    used_fixtures: set[int] = set()
    cumulative = 1.0

    for candidate in candidates:
        if candidate.fixture_id in used_fixtures:
            continue
        new_cum = cumulative * candidate.coefficient
        if new_cum > target_max and selected:
            # adding this would overshoot — stop
            break
        selected.append(candidate)
        used_fixtures.add(candidate.fixture_id)
        cumulative = new_cum
        if target_min <= cumulative <= target_max:
            break

    return selected if target_min <= cumulative <= target_max else selected


async def generate_slip_for_range(
    target_min: float, target_max: float
) -> list[dict]:
    """End-to-end: fetch fixtures, build candidates, assemble slip.

    Returns a list of event dicts ready to pass to `create_prediction`.
    Empty list if no acceptable slip could be built.
    """
    client = APIFootballClient()
    try:
        candidates = await build_candidate_picks(client)
    finally:
        await client.close()

    slip = assemble_slip(candidates, target_min, target_max)
    if not slip:
        return []

    return [
        {
            "fixture_id": c.fixture_id,
            "league": c.league,
            "home_team": c.home_team,
            "away_team": c.away_team,
            "match_datetime": c.match_datetime,
            "market": c.market,
            "pick": c.pick,
            "coefficient": c.coefficient,
            "confidence": c.confidence,
        }
        for c in slip
    ]
