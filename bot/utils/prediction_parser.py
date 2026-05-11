"""Parses a free-form prediction text written by an admin.

Format (single event = ordinary, multiple = parlay).
Events are separated by an empty line.

Example:
    Лига Чемпионов
    Реал Мадрид - Барселона
    2026-05-01 21:00
    Победа Реала
    2.10

    АПЛ
    Арсенал - Челси
    2026-05-02 17:30
    Тотал больше 2.5
    1.85

The parser is forgiving — accepts variations:
- date can use "/", ".", "-"
- "Кэф: 2.10" or just "2.10"
- "1X2: Победа Реала" or just "Победа Реала"
- "vs", "—", "-" between teams
"""
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class ParsedEvent:
    league: str
    home_team: str
    away_team: str
    match_datetime: datetime
    market: str       # market category (winner / total / btts / corners / cards / other)
    pick: str         # the actual pick text (kept verbatim for display)
    coefficient: float

    def as_event_dict(self) -> dict:
        return {
            "fixture_id": None,  # manual mode has no API id
            "league": self.league,
            "home_team": self.home_team,
            "away_team": self.away_team,
            "match_datetime": self.match_datetime,
            "market": self.market,
            "pick": self.pick,
            "coefficient": self.coefficient,
            "confidence": None,
        }


class PredictionParseError(ValueError):
    pass


_DATE_PATTERNS = [
    "%Y-%m-%d %H:%M",
    "%Y.%m.%d %H:%M",
    "%Y/%m/%d %H:%M",
    "%d.%m.%Y %H:%M",
    "%d/%m/%Y %H:%M",
    "%d-%m-%Y %H:%M",
    "%d.%m %H:%M",  # year defaults to current
    "%d/%m %H:%M",
]


def _parse_datetime(text: str) -> Optional[datetime]:
    text = text.strip()
    for fmt in _DATE_PATTERNS:
        try:
            dt = datetime.strptime(text, fmt)
            if "%Y" not in fmt:
                # year missing — assume current year, but if date already passed, use next year
                now = datetime.utcnow()
                dt = dt.replace(year=now.year)
                if dt < now:
                    dt = dt.replace(year=now.year + 1)
            return dt
        except ValueError:
            continue
    return None


def _parse_coefficient(text: str) -> Optional[float]:
    text = text.strip().lower()
    text = text.replace("кэф:", "").replace("кеф:", "").replace("к:", "").replace("odds:", "")
    text = text.replace(",", ".").strip()
    try:
        value = float(text)
        if 1.01 <= value <= 1000:
            return value
    except ValueError:
        pass
    return None


def _parse_teams(text: str) -> Optional[tuple[str, str]]:
    """Extracts home and away team names from a 'A - B' / 'A vs B' / 'A — B' line."""
    text = text.strip()
    for sep in [" — ", " – ", " - ", " vs ", " VS ", " против "]:
        if sep in text:
            parts = text.split(sep, 1)
            home, away = parts[0].strip(), parts[1].strip()
            if home and away:
                return home, away
    return None


def _detect_market(pick_text: str) -> str:
    p = pick_text.lower()
    p = p.replace("1x2:", "").replace("исход:", "").strip()
    if "тотал" in p or "over" in p or "under" in p or "больше" in p or "меньше" in p or "тб" in p or "тм" in p:
        return "total"
    if "обе забь" in p or "btts" in p or "обе забьют" in p:
        return "btts"
    if "углов" in p or "corner" in p:
        return "corners"
    if "карточ" in p or "card" in p or "жк" in p or "кк" in p:
        return "cards"
    if "двойной шанс" in p or "1x" in p or "x2" in p or "12" in p:
        return "double_chance"
    return "winner"


def _strip_market_prefix(pick_text: str) -> str:
    """Remove leading category labels like '1X2:' or 'Тотал:' so the pick reads naturally."""
    text = pick_text.strip()
    for prefix in ("1X2:", "1x2:", "Исход:", "Тотал:", "Углы:", "Угловые:", "Карточки:", "BTTS:", "Двойной шанс:", "ДШ:"):
        if text.lower().startswith(prefix.lower()):
            text = text[len(prefix):].strip()
            break
    return text


def parse_prediction(text: str) -> list[ParsedEvent]:
    """Parse the admin's input text into a list of events.

    Each event block has 5 lines (in order):
        1. league
        2. home - away
        3. date and time
        4. pick
        5. coefficient

    Blocks are separated by one or more empty lines.
    """
    if not text or not text.strip():
        raise PredictionParseError("Пустой ввод. Отправьте текст прогноза.")

    # split into blocks separated by blank lines
    raw_blocks = re.split(r"\n\s*\n", text.strip())
    events: list[ParsedEvent] = []

    for block_idx, block in enumerate(raw_blocks, start=1):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if len(lines) < 5:
            raise PredictionParseError(
                f"Блок #{block_idx}: ожидается 5 строк (лига, команды, дата, прогноз, кэф), "
                f"получено {len(lines)}.\n\nПроверь формат — пример в /help_admin."
            )

        league = lines[0]
        teams = _parse_teams(lines[1])
        if not teams:
            raise PredictionParseError(
                f"Блок #{block_idx}: не могу разобрать команды из строки '{lines[1]}'.\n"
                f"Используй один из разделителей: '-', '—', 'vs', 'против'."
            )
        home, away = teams

        match_dt = _parse_datetime(lines[2])
        if not match_dt:
            raise PredictionParseError(
                f"Блок #{block_idx}: не могу разобрать дату '{lines[2]}'.\n"
                f"Поддерживаемые форматы: '2026-05-01 21:00', '01.05.2026 21:00', '01/05 21:00'."
            )

        pick_raw = lines[3]
        pick_clean = _strip_market_prefix(pick_raw)
        market = _detect_market(pick_raw)

        coef = _parse_coefficient(lines[4])
        if coef is None:
            raise PredictionParseError(
                f"Блок #{block_idx}: не могу разобрать коэффициент '{lines[4]}'.\n"
                f"Просто число, например '2.10' или 'Кэф: 2.10'."
            )

        events.append(ParsedEvent(
            league=league,
            home_team=home,
            away_team=away,
            match_datetime=match_dt,
            market=market,
            pick=pick_clean,
            coefficient=coef,
        ))

    return events


PREDICTION_FORMAT_EXAMPLE = """
<b>📝 Формат ввода прогноза</b>

Каждое событие — 5 строк подряд:
1. Лига
2. Команды (через "-" или "vs")
3. Дата и время
4. Прогноз
5. Коэффициент

<b>Пример ординара:</b>
<code>Лига Чемпионов
Реал Мадрид - Барселона
2026-05-01 21:00
Победа Реала
2.10</code>

<b>Пример экспресса:</b> блоки разделяй пустой строкой:
<code>АПЛ
Арсенал - Челси
01.05.2026 17:30
Тотал больше 2.5
1.85

Серия А
Ювентус - Милан
02.05.2026 21:45
Обе забьют - да
1.75</code>

<b>Подсказки:</b>
• Дата: <code>2026-05-01 21:00</code>, <code>01.05.2026 21:00</code>, или просто <code>01.05 21:00</code> (год — текущий)
• Команды: разделяй "-", "—", "vs", "против"
• Префиксы вида "1X2:", "Тотал:" можно опустить
• Десятичный знак в кэфе — точка или запятая
"""
