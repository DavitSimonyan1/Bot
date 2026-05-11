"""Diagnostic script: checks what API-Football returns for upcoming fixtures.

Run: python diagnose_api.py

This will:
1. Show your remaining daily quota
2. Fetch upcoming fixtures in top leagues for next 48h
3. For each fixture, check whether /predictions and /odds return data
4. Print a clean summary so you can see exactly why some matches are skipped

Costs ~1 + N requests where N = number of upcoming fixtures.
"""
import asyncio
import logging
from datetime import datetime, timedelta

import aiohttp

from bot.config import settings


logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


TOP_LEAGUE_IDS = {
    39: "Premier League",
    140: "La Liga",
    135: "Serie A",
    78: "Bundesliga",
    61: "Ligue 1",
    2: "Champions League",
    3: "Europa League",
    848: "Conference League",
    88: "Eredivisie",
    94: "Primeira Liga",
}


async def request(session, endpoint, params):
    url = f"https://v3.football.api-sports.io{endpoint}"
    async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
        remaining = resp.headers.get("x-ratelimit-requests-remaining", "?")
        data = await resp.json()
        return data, remaining, resp.status


async def main():
    if not settings.API_FOOTBALL_KEY:
        print("❌ API_FOOTBALL_KEY is not set in .env")
        return

    headers = {
        "x-rapidapi-key": settings.API_FOOTBALL_KEY,
        "x-rapidapi-host": settings.API_FOOTBALL_HOST,
    }

    async with aiohttp.ClientSession(headers=headers) as session:
        # 1. Status / quota check
        status_data, remaining, http_status = await request(session, "/status", {})
        print(f"\n=== API STATUS ===")
        print(f"HTTP: {http_status}, quota remaining today: {remaining}")
        if status_data.get("response"):
            sub = status_data["response"].get("subscription", {})
            req = status_data["response"].get("requests", {})
            print(f"Plan: {sub.get('plan')}, end: {sub.get('end')}")
            print(f"Requests today: {req.get('current')}/{req.get('limit_day')}")
        if status_data.get("errors"):
            print(f"⚠️  API errors: {status_data['errors']}")

        # 2. Upcoming fixtures
        now = datetime.utcnow()
        end = now + timedelta(hours=48)
        season = now.year if now.month >= 7 else now.year - 1

        print(f"\n=== FIXTURES IN NEXT 48H (window: {now:%Y-%m-%d %H:%M} → {end:%Y-%m-%d %H:%M} UTC) ===")
        print(f"Season filter: {season}")

        all_fixtures = []
        for league_id, league_name in TOP_LEAGUE_IDS.items():
            data, remaining, _ = await request(session, "/fixtures", {
                "league": league_id,
                "season": season,
                "from": now.strftime("%Y-%m-%d"),
                "to": end.strftime("%Y-%m-%d"),
            })
            fixtures = data.get("response", [])
            ns_count = sum(1 for f in fixtures if f.get("fixture", {}).get("status", {}).get("short") == "NS")
            print(f"  {league_name:25s}: {len(fixtures)} total, {ns_count} not started (quota: {remaining})")
            for f in fixtures:
                status = f.get("fixture", {}).get("status", {}).get("short")
                if status != "NS":
                    continue
                ts = f.get("fixture", {}).get("timestamp")
                if not ts:
                    continue
                ftime = datetime.utcfromtimestamp(ts)
                if not (now <= ftime <= end):
                    continue
                all_fixtures.append({
                    "id": f["fixture"]["id"],
                    "league": league_name,
                    "home": f["teams"]["home"]["name"],
                    "away": f["teams"]["away"]["name"],
                    "time": ftime,
                })

        print(f"\nTotal qualifying fixtures: {len(all_fixtures)}")

        if not all_fixtures:
            print("\n⚠️  NO FIXTURES IN WINDOW. Possible reasons:")
            print("  - No top-league matches in next 48h (international break, off-season)")
            print("  - Wrong season detected — current season may be different")
            print("  - API quota exhausted")
            return

        # 3. Check predictions/odds for each fixture
        print(f"\n=== PREDICTIONS & ODDS CHECK (this costs {len(all_fixtures) * 2} requests) ===")
        answer = input("Continue? [y/N] ").strip().lower()
        if answer != "y":
            print("Aborted.")
            return

        for f in all_fixtures:
            pred_data, _, _ = await request(session, "/predictions", {"fixture": f["id"]})
            pred_resp = pred_data.get("response", [])
            has_pred = bool(pred_resp)

            odds_data, remaining, _ = await request(session, "/odds", {"fixture": f["id"]})
            odds_resp = odds_data.get("response", [])
            has_odds = bool(odds_resp)

            # count markets in odds
            markets = set()
            if has_odds:
                for entry in odds_resp:
                    for bm in entry.get("bookmakers", []):
                        for bet in bm.get("bets", []):
                            markets.add(bet.get("name", ""))

            status = "✅" if (has_pred and has_odds) else "❌"
            print(
                f"{status} {f['home']:25s} vs {f['away']:25s} | "
                f"{f['league']:20s} | "
                f"pred={'Y' if has_pred else 'N'} odds={'Y' if has_odds else 'N'} "
                f"markets={len(markets)} | quota={remaining}"
            )
            if has_odds and not any(m.lower() == "match winner" for m in markets):
                print(f"     ⚠️  No 'Match Winner' market — won't generate winner pick")


if __name__ == "__main__":
    asyncio.run(main())
