"""Deep diagnostic — figures out what's actually happening with the API.

1. Pulls today's fixtures across ALL leagues globally (no league filter)
2. Searches for Atalanta specifically
3. Tries multiple season values to see which one is valid right now
"""
import asyncio
from datetime import datetime, timedelta

import aiohttp

from bot.config import settings


async def request(session, endpoint, params):
    url = f"https://v3.football.api-sports.io{endpoint}"
    async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
        data = await resp.json()
        return data, resp.status


async def main():
    if not settings.API_FOOTBALL_KEY:
        print("❌ API_FOOTBALL_KEY is not set in .env")
        return

    headers = {
        "x-rapidapi-key": settings.API_FOOTBALL_KEY,
        "x-rapidapi-host": settings.API_FOOTBALL_HOST,
    }

    async with aiohttp.ClientSession(headers=headers) as session:
        # 1. Today globally — no league filter
        today = datetime.utcnow().strftime("%Y-%m-%d")
        tomorrow = (datetime.utcnow() + timedelta(days=1)).strftime("%Y-%m-%d")
        print(f"\n=== ALL FIXTURES TODAY ({today}) ===")
        data, status = await request(session, "/fixtures", {"date": today})
        fixtures = data.get("response", [])
        print(f"HTTP {status}, total fixtures today: {len(fixtures)}")
        if fixtures:
            print("\nSample of leagues having matches today:")
            leagues_seen = {}
            for f in fixtures[:50]:
                lid = f["league"]["id"]
                lname = f["league"]["name"]
                country = f["league"].get("country", "?")
                key = (lid, lname, country)
                leagues_seen[key] = leagues_seen.get(key, 0) + 1
            for (lid, lname, country), count in sorted(leagues_seen.items(), key=lambda x: -x[1])[:20]:
                print(f"  league_id={lid:6d} | {country:25s} | {lname:40s} | {count} matches")

        # 2. Search Atalanta
        print("\n=== SEARCH 'Atalanta' TEAM ===")
        data, status = await request(session, "/teams", {"search": "atalanta"})
        teams = data.get("response", [])
        if teams:
            for t in teams[:5]:
                team = t.get("team", {})
                print(f"  team_id={team.get('id')}, name={team.get('name')}, country={team.get('country')}")
            atalanta_id = teams[0]["team"]["id"]
            # 2b. Get Atalanta's recent fixtures
            print(f"\n=== ATALANTA RECENT FIXTURES (id={atalanta_id}) ===")
            data, _ = await request(session, "/fixtures", {"team": atalanta_id, "last": 5})
            for f in data.get("response", []):
                ts = f["fixture"]["timestamp"]
                dt = datetime.utcfromtimestamp(ts)
                home = f["teams"]["home"]["name"]
                away = f["teams"]["away"]["name"]
                league = f["league"]["name"]
                season = f["league"]["season"]
                status_short = f["fixture"]["status"]["short"]
                home_g = f["goals"]["home"]
                away_g = f["goals"]["away"]
                print(f"  {dt:%Y-%m-%d %H:%M} | season={season} | {league:25s} | {home} {home_g}-{away_g} {away} [{status_short}]")
            # 2c. Upcoming fixtures
            print(f"\n=== ATALANTA UPCOMING FIXTURES ===")
            data, _ = await request(session, "/fixtures", {"team": atalanta_id, "next": 5})
            for f in data.get("response", []):
                ts = f["fixture"]["timestamp"]
                dt = datetime.utcfromtimestamp(ts)
                home = f["teams"]["home"]["name"]
                away = f["teams"]["away"]["name"]
                league = f["league"]["name"]
                league_id = f["league"]["id"]
                season = f["league"]["season"]
                print(f"  {dt:%Y-%m-%d %H:%M} | league_id={league_id} season={season} | {league:25s} | {home} vs {away}")

        # 3. Try Serie A with different seasons
        print("\n=== SERIE A FIXTURES — TRYING SEASONS ===")
        for season_year in [2024, 2025, 2026]:
            data, _ = await request(session, "/fixtures", {
                "league": 135, "season": season_year,
                "from": today, "to": tomorrow,
            })
            count = len(data.get("response", []))
            errors = data.get("errors", {})
            err_msg = ""
            if errors and (isinstance(errors, dict) and errors or isinstance(errors, list) and errors):
                err_msg = f" [errors: {errors}]"
            print(f"  Serie A season={season_year}: {count} fixtures{err_msg}")


if __name__ == "__main__":
    asyncio.run(main())
