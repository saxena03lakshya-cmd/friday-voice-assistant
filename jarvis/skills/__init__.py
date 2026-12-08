"""Skills package for FRIDAY (mini-jarvis package)."""

import importlib
from typing import Any

__all__ = [
    "apps",
    "contacts",
    "imessage",
    "info",
    "media",
    "productivity",
    "system",
    "tools",
    "web",
    "whatsapp",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        return importlib.import_module(f"jarvis.skills.{name}")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
