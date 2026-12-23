"""Photos of the past to show on the home page. They are only views: no file is touched."""
from __future__ import annotations

import random
from datetime import date, datetime

from ..i18n import language
from .library import Entry
from .media import month_name

NEARBY_DAYS = 3


def _anniversary(d: date, year: int) -> date:
    try:
        return d.replace(year=year)
    except ValueError:  # 29 February
        return date(year, 2, 28)


def _nearest(taken: date, today: date) -> tuple[int, int]:
    """(days from the closest anniversary of today, its year). Around New Year it is that of another year."""
    return min((abs((taken - _anniversary(today, y)).days), y)
               for y in (taken.year - 1, taken.year, taken.year + 1) if y > 0)


def on_this_day(entries: list[Entry], today: date) -> list[tuple[int, list[Entry]]]:
    """Photos taken today in the past years: (year, photos from morning to evening), most recent year first."""
    years: dict[int, list[Entry]] = {}
    for e in entries:
        d = e.date.date()
        if d.year < today.year and d == _anniversary(today, d.year):
            years.setdefault(d.year, []).append(e)
    return [(y, sorted(years[y], key=lambda e: (e.date, e.name))) for y in sorted(years, reverse=True)]


def nearby(entries: list[Entry], today: date, days: int = NEARBY_DAYS) -> list[list[Entry]]:
    """Groups of photos taken around today in the past years, one for each year. If there is nothing within
    `days` days, and nothing today, the closest days are used. A group with photos of today only is left
    out: `on_this_day` already shows it."""
    past = []
    for e in entries:
        distance, year = _nearest(e.date.date(), today)
        if year < today.year:
            past.append((distance, year, e))
    if not past:
        return []
    closest = min(p[0] for p in past)
    limit = days if closest <= days else closest + days
    groups: dict[int, list[Entry]] = {}
    only_today: dict[int, bool] = {}
    for distance, year, e in past:
        if distance <= limit:
            groups.setdefault(year, []).append(e)
            only_today[year] = only_today.get(year, True) and distance == 0
    return [sorted(groups[y], key=lambda e: (e.date, e.name)) for y in sorted(groups, reverse=True)
            if not only_today[y]]


def pick(entries: list[Entry], n: int, today: date) -> list[Entry]:
    """Some photos at random, always the same ones during the day, in chronological order."""
    chosen = random.Random(today.toordinal()).sample(entries, min(n, len(entries)))
    return sorted(chosen, key=lambda e: (e.date, e.name))


def _month(d: date) -> str:
    return month_name(d.month).lower() if language() == "it" else month_name(d.month)


def day_label(d: date | datetime) -> str:
    return f"{d.day} {_month(d)}"


def range_label(first: date | datetime, last: date | datetime) -> str:
    """E.g. “20–26 December 2023”, “30 December 2022 – 2 January 2023”."""
    if (first.year, first.month, first.day) == (last.year, last.month, last.day):
        return f"{day_label(first)} {first.year}"
    if first.year != last.year:
        return f"{day_label(first)} {first.year} – {day_label(last)} {last.year}"
    if first.month != last.month:
        return f"{day_label(first)} – {day_label(last)} {last.year}"
    return f"{first.day}–{day_label(last)} {last.year}"
