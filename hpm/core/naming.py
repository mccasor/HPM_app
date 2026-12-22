"""Modelli di nome per cartelle e file: {anno}, {mese}, {mese_nome}, {giorno}, {ora}, {minuto},
{secondo}, {nome} (nome originale) e {n} (contatore per evitare i doppioni)."""
from __future__ import annotations

import os
import re
from datetime import datetime

from .media import MONTH_NAMES

TOKENS = {
    "anno": "anno a 4 cifre (2024)",
    "mese": "mese a 2 cifre (03)",
    "mese_nome": "nome del mese (Marzo)",
    "giorno": "giorno a 2 cifre (09)",
    "ora": "ora (14)",
    "minuto": "minuti (05)",
    "secondo": "secondi (59)",
    "nome": "nome originale del file",
    "etichetta": "etichetta della foto",
    "n": "numero progressivo",
}

DEFAULT_FOLDER_TEMPLATE = "{anno}/{mese_nome}"
DEFAULT_NAME_TEMPLATE = "{mese_nome}_{anno}"

_TOKEN_RE = re.compile(r"\{(\w+)\}")
_BAD_CHARS = re.compile(r'[<>:"\\|?*\x00-\x1f]')
# i file system accettano nomi fino a 255 byte: i testi liberi (nome originale, etichetta) vengono
# accorciati, e ogni parte resta comunque sotto il limite con lo spazio per _n e l'estensione
_MAX_VALUE_BYTES = 100
_MAX_PART_BYTES = 230
# nomi che Windows non permette, con qualsiasi estensione
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def _fit(text: str, limit: int) -> str:
    """`text` accorciato a `limit` byte UTF-8 senza spezzare un carattere."""
    data = text.encode("utf-8")
    return text if len(data) <= limit else data[:limit].decode("utf-8", "ignore")


class TemplateError(ValueError):
    pass


def validate(template: str, allow_slash: bool) -> None:
    if not template.strip():
        raise TemplateError("Il modello non può essere vuoto")
    for tok in _TOKEN_RE.findall(template):
        if tok not in TOKENS:
            raise TemplateError(f"Segnaposto sconosciuto: {{{tok}}}")
    if allow_slash and "{n}" in template:
        raise TemplateError("{n} si può usare solo nel nome del file")
    if not allow_slash and ("/" in template or "\\" in template):
        raise TemplateError("Il nome del file non può contenere / o \\")


def _values(dt: datetime, original: str, n: int | None, tag: str = "") -> dict[str, str]:
    return {
        "anno": f"{dt.year:04d}",
        "mese": f"{dt.month:02d}",
        "mese_nome": MONTH_NAMES[dt.month],
        "giorno": f"{dt.day:02d}",
        "ora": f"{dt.hour:02d}",
        "minuto": f"{dt.minute:02d}",
        "secondo": f"{dt.second:02d}",
        "nome": _fit(os.path.splitext(os.path.basename(original))[0], _MAX_VALUE_BYTES),
        "n": "" if n is None else str(n),
        "etichetta": _fit(tag.replace("/", "_").replace("\\", "_"), _MAX_VALUE_BYTES),
    }


def _clean_part(part: str) -> str:
    part = _BAD_CHARS.sub("_", part).strip().rstrip(".")
    part = _fit(part, _MAX_PART_BYTES).strip().rstrip(".")
    if part.split(".", 1)[0].upper() in _RESERVED:
        part += "_"
    return part or "_"


def render(template: str, dt: datetime, original: str = "", n: int | None = None, tag: str = "") -> str:
    vals = _values(dt, original, n, tag)
    return _TOKEN_RE.sub(lambda m: vals.get(m.group(1), m.group(0)), template)


def folder_for(template: str, dt: datetime, original: str = "", tag: str = "") -> str:
    """Percorso relativo della cartella (con / come separatore)."""
    if not template.strip():
        return ""
    parts = render(template, dt, original, None, tag).replace("\\", "/").split("/")
    return "/".join(_clean_part(p) for p in parts if p.strip())


def file_name(template: str, dt: datetime, original: str, n: int | None, tag: str = "") -> str:
    """Nome del file con estensione minuscola. Se il modello non usa {n}, il contatore
    viene aggiunto in coda come _1, _2, ... solo quando serve."""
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
    return any("{etichetta}" in t for t in templates)
