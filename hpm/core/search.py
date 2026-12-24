"""Search in the library: words that must all be found among name, folders, date and tags (people too)."""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable

from ..locales.it import TEXTS as _ITALIAN
from .library import Entry
from .tags import tag_label

_MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
              "November", "December")
_WORD = re.compile(r"[^\W_]+")
_TOKEN = re.compile(r'"([^"]*)"?|(\S+)')
_NUMBERS = re.compile(r"(\d{1,4})[/.\-](\d{1,4})(?:[/.\-](\d{1,4}))?")


def fold(text: str) -> str:
    """Lowercase, without accents."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def words(text: str) -> str:
    """The words of the text, each one after a space: “ word” finds the ones that start that way."""
    return "".join(" " + w for w in _WORD.findall(fold(text)))


# the names of the months are understood in all the languages of the app, whichever is in use
MONTHS = {fold(name): i for i, en in enumerate(_MONTHS_EN, 1) for name in (en, _ITALIAN[en])}


@dataclass(frozen=True)
class Term:
    """One condition: the text, or the date it can also stand for."""
    text: str = ""  # as given by words()
    year: int | None = None
    month: int | None = None
    day: int | None = None

    @property
    def has_date(self) -> bool:
        return bool(self.year or self.month or self.day)

    def matches_date(self, d: datetime) -> bool:
        return (self.year in (None, d.year)) and (self.month in (None, d.month)) and (self.day in (None, d.day))


def _is_year(n: int) -> bool:
    return 1900 <= n <= 2099


def _full_year(text: str) -> int | None:
    n = int(text)
    if len(text) == 2:  # 23 -> 2023, 98 -> 1998
        return 2000 + n if n <= (datetime.now().year + 1) % 100 else 1900 + n
    return n if len(text) == 4 and _is_year(n) else None


def _numeric_date(token: str) -> dict | None:
    """12/08/2023, 2023-08-12, 08/2023, 2023/08, 12/08 (day first; month first if it's the only way)."""
    m = _NUMBERS.fullmatch(token)
    if not m:
        return None
    a, b, c = m.groups()
    if c is None:
        if len(b) == 4:
            y, mo, d = _full_year(b), int(a), None
        elif len(a) == 4:
            y, mo, d = _full_year(a), int(b), None
        else:
            y, mo, d = None, int(b), int(a)
        if y is None and d is None:
            return None
    elif len(a) == 4:
        y, mo, d = _full_year(a), int(b), int(c)
    else:
        y, mo, d = _full_year(c), int(b), int(a)
    if c is not None and y is None:
        return None
    if d is not None and mo > 12 >= d:
        mo, d = d, mo
    try:
        datetime(y or 2000, mo, d or 1)  # 2000: 29 February exists
    except ValueError:
        return None
    return {"year": y, "month": mo, "day": d}


def parse(query: str) -> list[Term]:
    tokens = [(m.group(1) is not None, m.group(1) if m.group(1) is not None else m.group(2))
              for m in _TOKEN.finditer(query)]
    out, i = [], 0
    while i < len(tokens):
        quoted, tok = tokens[i]
        i += 1
        text = words(tok)
        if not text:
            continue
        if quoted:
            out.append(Term(text))
            continue
        month = MONTHS.get(text.strip())
        following = words(tokens[i][1]).strip() if i < len(tokens) and not tokens[i][0] else ""
        if tok.isdecimal() and len(tok) <= 2 and 1 <= int(tok) <= 31 and following in MONTHS:  # 12 August
            out.append(Term(f"{text} {following}", month=MONTHS[following], day=int(tok)))
            i += 1
        elif month and following.isdecimal() and len(following) <= 2 and 1 <= int(following) <= 31:  # August 12
            out.append(Term(f"{text} {following}", month=month, day=int(following)))
            i += 1
        elif month:
            out.append(Term(text, month=month))
        elif tok.isdecimal() and len(tok) == 4 and _is_year(int(tok)):
            out.append(Term(text, year=int(tok)))
        else:
            out.append(Term(text, **(_numeric_date(tok) or {})))
    return out


class SearchIndex:
    """The texts of the photos of a library, prepared once so that each search is immediate."""

    def __init__(self, root: str, entries: Iterable[Entry], key: Callable[[str], str]):
        self.entries = list(entries)
        self.keys = [key(e.path) for e in self.entries]
        self.names = [words(e.name) + " " for e in self.entries]
        folders: dict[str, str] = {}
        for e in self.entries:
            if e.folder not in folders:
                rel = os.path.relpath(e.folder, root)
                folders[e.folder] = "" if rel == "." else words(rel) + " "
        self.folders = [folders[e.folder] for e in self.entries]

    def search(self, terms: list[Term], tag_names: Iterable[str],
               paths_with: Callable[[list[str]], set[str]]) -> list[Entry]:
        """The photos that satisfy all the terms, in the order of the library."""
        labels = [(n, words(tag_label(n)) + " ") for n in tag_names]
        rows: Iterable[int] = range(len(self.entries))
        for t in terms:
            # with a year or a date whole words only: 2023 isn't in IMG_20231
            text = t.text + " " if t.year or t.day else t.text
            inside_name = t.text.strip() if not t.has_date else text
            tagged: set[str] = set()
            for n, label in labels:
                if text in label:
                    tagged |= paths_with([n])
            rows = [i for i in rows if text in self.folders[i] or inside_name in self.names[i]
                    or self.keys[i] in tagged or (t.has_date and t.matches_date(self.entries[i].date))]
        return [self.entries[i] for i in rows]


def last_word(query: str, cursor: int | None = None) -> tuple[int, str]:
    """(position, text) of the word being written, to suggest how it could go on."""
    before = query if cursor is None else query[:cursor]
    for m in _TOKEN.finditer(before):
        if m.end() == len(before) and not (m.group(1) is not None and before.endswith('"') and len(m.group()) > 1):
            return m.start(), m.group(1) if m.group(1) is not None else m.group(2)
    return len(before), ""


def suggestions(word: str, tag_names: Iterable[str], limit: int = 8) -> list[str]:
    """Tags (people too) with a word that starts like the one being written; first those that begin with it."""
    text = words(word)
    if not text:
        return []
    found = [(not words(tag_label(n)).startswith(text), tag_label(n).casefold(), n)
             for n in tag_names if text in words(tag_label(n))]
    return [n for _, _, n in sorted(found)[:limit]]


def complete(query: str, cursor: int, name: str) -> tuple[str, int]:
    """The search with the word being written replaced by the tag, and the new position of the cursor."""
    start, _ = last_word(query, cursor)
    label = tag_label(name)
    put = f'"{label}" ' if " " in label else f"{label} "
    return query[:start] + put + query[cursor:].lstrip(), start + len(put)
