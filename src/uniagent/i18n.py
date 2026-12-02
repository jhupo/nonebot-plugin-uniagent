from pathlib import Path
from typing import Any

from tarina import lang

_LOCALES_DIR = Path(__file__).resolve().parent / "locales"
lang.load(_LOCALES_DIR)


def t(key: str, *, locale: str | None = None, **kwargs: Any) -> str:
    """Resolve a localized message via tarina.lang."""
    return lang.require("uniagent", key, locale=locale).format(**kwargs)
