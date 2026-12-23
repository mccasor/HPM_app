"""Interface languages. The texts in the code are in English; the other languages have a catalog in
hpm/locales with the English text as key. No Qt here: the core modules use it too."""
from __future__ import annotations

from .locales.it import TEXTS as _IT

LANGUAGES = {"en": "English", "it": "Italiano"}
_CATALOGS = {"it": _IT}
_current = "en"


def language() -> str:
    return _current


def set_language(code: str) -> None:
    """Texts already on screen don't change: windows must be built again."""
    global _current
    if code not in LANGUAGES:
        raise ValueError(code)
    _current = code


def tr(text: str, **values) -> str:
    """`text` in the current language, with `values` in place of its {placeholders}."""
    text = _CATALOGS.get(_current, {}).get(text, text)
    return text.format(**values) if values else text


def trn(n: int, one: str, many: str, **values) -> str:
    """Like tr, choosing between singular and plural. {n} is the number."""
    return tr(one if n == 1 else many, n=n, **values)
