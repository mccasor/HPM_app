"""Name templates for folders and files: {year}, {month}, {month_name}, {day}, {hour}, {minute},
{second}, {name} (original name), {tag} and {n} (counter to avoid duplicates).

Placeholders can be written in English or in Italian ({anno}, {mese}…), whatever the language of the
interface: templates saved or typed in one language keep working in the other."""
from __future__ import annotations

import os
import re
from datetime import datetime

from ..i18n import language, tr
from .media import month_name

_ITALIAN = {"year": "anno", "month": "mese", "month_name": "mese_nome", "day": "giorno", "hour": "ora",
            "minute": "minuto", "second": "secondo", "name": "nome", "tag": "etichetta", "n": "n"}
_CANONICAL = {**{it: en for en, it in _ITALIAN.items()}, **{en: en for en in _ITALIAN}}

DEFAULT_FOLDER_TEMPLATE = "{year}/{month_name}"
DEFAULT_NAME_TEMPLATE = "{month_name}_{year}"

_TOKEN_RE = re.compile(r"\{(\w+)\}")


def tokens() -> dict[str, str]:
    """Placeholders in the current language, with their description."""
    texts = {
        "year": tr("4-digit year (2024)"),
        "month": tr("2-digit month (03)"),
        "month_name": tr("month name (March)"),
        "day": tr("2-digit day (09)"),
        "hour": tr("hour (14)"),
        "minute": tr("minutes (05)"),
        "second": tr("seconds (59)"),
        "name": tr("original file name"),
        "tag": tr("tag of the photo"),
        "n": tr("sequence number"),
    }
    return {_local(k): v for k, v in texts.items()}


def _local(token: str) -> str:
    return _ITALIAN[token] if language() == "it" else token


def localize(template: str) -> str:
    """The template with its placeholders in the current language, to show it."""
    return _TOKEN_RE.sub(
        lambda m: "{" + _local(_CANONICAL[m.group(1)]) + "}" if m.group(1) in _CANONICAL else m.group(0), template)


_BAD_CHARS = re.compile(r'[<>:"\\|?*\x00-\x1f]')
# file systems accept names up to 255 bytes: free texts (original name, tag) are shortened, and each
# part stays below the limit anyway, with room for _n and the extension
_MAX_VALUE_BYTES = 100
_MAX_PART_BYTES = 230
# names that Windows doesn't allow, with any extension
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def _fit(text: str, limit: int) -> str:
    """`text` shortened to `limit` UTF-8 bytes without splitting a character."""
    data = text.encode("utf-8")
    return text if len(data) <= limit else data[:limit].decode("utf-8", "ignore")


class TemplateError(ValueError):
    pass


def validate(template: str, allow_slash: bool) -> None:
    if not template.strip():
        raise TemplateError(tr("The template can't be empty"))
    for tok in _TOKEN_RE.findall(template):
        if tok not in _CANONICAL:
            raise TemplateError(tr("Unknown placeholder: {token}", token="{" + tok + "}"))
    if allow_slash and "{n}" in template:
        raise TemplateError(tr("{n} can only be used in the file name"))
    if not allow_slash and ("/" in template or "\\" in template):
        raise TemplateError(tr("The file name can't contain / or \\"))


def _values(dt: datetime, original: str, n: int | None, tag: str = "") -> dict[str, str]:
    return {
        "year": f"{dt.year:04d}",
        "month": f"{dt.month:02d}",
        "month_name": month_name(dt.month),
        "day": f"{dt.day:02d}",
        "hour": f"{dt.hour:02d}",
        "minute": f"{dt.minute:02d}",
        "second": f"{dt.second:02d}",
        "name": _fit(os.path.splitext(os.path.basename(original))[0], _MAX_VALUE_BYTES),
        "n": "" if n is None else str(n),
        "tag": _fit(tag.replace("/", "_").replace("\\", "_"), _MAX_VALUE_BYTES),
    }


def _clean_part(part: str) -> str:
    part = _BAD_CHARS.sub("_", part).strip().rstrip(".")
    part = _fit(part, _MAX_PART_BYTES).strip().rstrip(".")
    if part.split(".", 1)[0].upper() in _RESERVED:
        part += "_"
    return part or "_"


def safe_name(name: str) -> str:
    """`name` as the name of a file or folder, valid on every system ("" if nothing is left)."""
    return _clean_part(name.replace("/", "-").replace("\\", "-")) if name.strip() else ""


def render(template: str, dt: datetime, original: str = "", n: int | None = None, tag: str = "") -> str:
    vals = _values(dt, original, n, tag)
    return _TOKEN_RE.sub(lambda m: vals.get(_CANONICAL.get(m.group(1), ""), m.group(0)), template)


def folder_for(template: str, dt: datetime, original: str = "", tag: str = "") -> str:
    """Relative path of the folder (with / as separator)."""
    if not template.strip():
        return ""
    parts = render(template, dt, original, None, tag).replace("\\", "/").split("/")
    return "/".join(_clean_part(p) for p in parts if p.strip())


def file_name(template: str, dt: datetime, original: str, n: int | None, tag: str = "") -> str:
    """File name with a lowercase extension. If the template doesn't use {n}, the counter is
    added at the end as _1, _2, ... only when needed."""
    ext = os.path.splitext(original)[1].lower()
    if "{n}" in template:
        base = render(template, dt, original, n if n is not None else 1, tag)
    else:
        base = render(template, dt, original, None, tag)
        if n is not None:
            base = f"{base}_{n}"
    return _clean_part(base) + ext


def uses_counter(template: str) -> bool:
    return "{n}" in template


def uses_tag(*templates: str) -> bool:
    return any(_CANONICAL.get(tok) == "tag" for t in templates for tok in _TOKEN_RE.findall(t))
