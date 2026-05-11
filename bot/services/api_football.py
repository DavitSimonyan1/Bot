"""API-Football client. Docs: https://www.api-football.com/documentation-v3"""
import logging
from datetime import datetime, timedelta
from typing import Any, Optional

import aiohttp

from bot.config import settings


logger = logging.getLogger(__name__)


# Top leagues we focus on (api-football league IDs)
TOP_LEAGUE_IDS = [
    39,    # Premier League (England)
    140,   # La Liga (Spain)
    135,   # Serie A (Italy)
    78,    # Bundesliga (Germany)
    61,    # Ligue 1 (France)
    2,     # UEFA Champions League
    3,     # UEFA Europa League
    848,   # UEFA Conference League
    88,    # Eredivisie (Netherlands)
    94,    # Primeira Liga (Portugal)
]


class APIFootballClient:
    BASE_URL = "https://v3.football.api-sports.io"

    def __init__(self, api_key: str = ""):
        self.api_key = api_key or settings.API_FOOTBALL_KEY
        self.headers = {
            "x-rapidapi-key": self.api_key,
            "x-rapidapi-host": settings.API_FOOTBALL_HOST,
        }
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(headers=self.headers)
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _request(self, endpoint: str, params: dict) -> dict[str, Any]:
        if not self.api_key:
            logger.warning("API_FOOTBALL_KEY is not set — returning empty response.")
            return {"response": []}

        session = await self._get_session()
        url = f"{self.BASE_URL}{endpoint}"
        try:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    logger.error("API-Football %s returned %s: %s", endpoint, resp.status, text[:200])
                    return {"response": []}
                data = await resp.json()
                # Log API errors and rate limit info
                errors = data.get("errors")
                if errors and (isinstance(errors, dict) and errors or isinstance(errors, list) and errors):
                    logger.warning("API-Football %s reports errors: %s", endpoint, errors)
                # x-ratelimit-requests-remaining tells us how much budget is left today
                remaining = resp.headers.get("x-ratelimit-requests-remaining")
                if remaining is not None:
                    try:
                        if int(remaining) < 20:
                            logger.warning("API-Football daily quota low: %s requests remaining", remaining)
                    except ValueError:
                        pass
                return data
        except Exception as exc:  # noqa: BLE001
            logger.exception("API-Football request failed: %s", exc)
            return {"response": []}

    async def get_fixtures(
        self,
        league_id: Optional[int] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        season: Optional[int] = None,
    ) -> list[dict]:
        params: dict[str, Any] = {}
        if league_id:
            params["league"] = league_id
        if season:
            params["season"] = season
        if date_from:
            params["from"] = date_from.strftime("%Y-%m-%d")
        if date_to:
            params["to"] = date_to.strftime("%Y-%m-%d")

        data = await self._request("/fixtures", params)
        return data.get("response", [])

    async def get_upcoming_fixtures_top_leagues(
        self,
        hours_ahead: int = 48,
    ) -> list[dict]:
        """Aggregate upcoming fixtures across top leagues for the next N hours."""
        now = datetime.utcnow()
        end = now + timedelta(hours=hours_ahead)
        season = now.year if now.month >= 7 else now.year - 1  # Euro seasons: Jul-May

        all_fixtures: list[dict] = []
        for league_id in TOP_LEAGUE_IDS:
            fixtures = await self.get_fixtures(
                league_id=league_id,
                date_from=now,
                date_to=end,
                season=season,
            )
            # filter to NS (not started) only and within window
            for f in fixtures:
                status = f.get("fixture", {}).get("status", {}).get("short")
                if status != "NS":
                    continue
                ts = f.get("fixture", {}).get("timestamp")
                if not ts:
                    continue
                fixture_time = datetime.utcfromtimestamp(ts)
                if now <= fixture_time <= end:
                    all_fixtures.append(f)
        return all_fixtures

    async def get_team_statistics(self, team_id: int, league_id: int, season: int) -> dict:
        data = await self._request(
            "/teams/statistics",
            {"team": team_id, "league": league_id, "season": season},
        )
        return data.get("response", {}) or {}

    async def get_h2h(self, team1_id: int, team2_id: int, last: int = 5) -> list[dict]:
        data = await self._request(
            "/fixtures/headtohead",
            {"h2h": f"{team1_id}-{team2_id}", "last": last},
        )
        return data.get("response", [])

    async def get_odds(self, fixture_id: int) -> list[dict]:
        """Returns bookmaker odds for a fixture across markets."""
        data = await self._request("/odds", {"fixture": fixture_id})
        return data.get("response", [])

    async def get_predictions(self, fixture_id: int) -> dict:
        """Built-in predictions endpoint from API-Football."""
        data = await self._request("/predictions", {"fixture": fixture_id})
        resp = data.get("response", [])
        return resp[0] if resp else {}
