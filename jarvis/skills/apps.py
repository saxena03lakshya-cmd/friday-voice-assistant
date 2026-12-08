"""App management skills for FRIDAY (mini-jarvis package).

Supports opening and quitting macOS applications with fuzzy matching
against /Applications and /System/Applications.
"""

import difflib
from pathlib import Path
import subprocess

from jarvis.config import get_logger

logger = get_logger("skills.apps")

SEARCH_DIRS = [
    Path("/Applications"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
]


def _get_installed_apps() -> dict[str, str]:
    """Scan and index all installed applications."""
    apps: dict[str, str] = {}
    for base in SEARCH_DIRS:
        if base.exists():
            for p in base.glob("*.app"):
                apps[p.stem.lower()] = p.name
    return apps


def find_app_name(query: str) -> str | None:
    """Find installed app by exact substring or fuzzy match."""
    q = query.strip().lower()
    apps = _get_installed_apps()

    # Exact match
    if q in apps:
        return apps[q]

    # Substring match (e.g. 'chrome' -> 'Google Chrome.app')
    for name, actual in apps.items():
        if q in name:
            return actual

    # Fuzzy match using difflib
    matches = difflib.get_close_matches(q, apps.keys(), n=1, cutoff=0.5)
    if matches:
        return apps[matches[0]]

    return None


def open_app(name: str) -> str:
    """Launch an application by name."""
    matched = find_app_name(name)
    app_to_open = matched if matched else name

    logger.info("Opening application: %s", app_to_open)
    try:
        subprocess.run(["open", "-a", app_to_open], check=True, timeout=5)
        clean_name = app_to_open.replace(".app", "")
        return f"Opening {clean_name}, sir."
    except Exception as exc:
        logger.error("Failed to open %s: %s", app_to_open, exc)
        return f"I was unable to open {name}, sir."


def close_app(name: str) -> str:
    """Quit an application by name."""
    matched = find_app_name(name)
    app_to_close = matched.replace(".app", "") if matched else name

    logger.info("Closing application: %s", app_to_close)
    script = f'tell application "{app_to_close}" to quit'
    try:
        subprocess.run(["osascript", "-e", script], check=True, timeout=5)
        return f"Closing {app_to_close}, sir."
    except Exception as exc:
        logger.error("Failed to close %s: %s", app_to_close, exc)
        return f"I was unable to close {name}, sir."


if __name__ == "__main__":
    print("Testing apps skill...")
    print("Find Safari:", find_app_name("safari"))
    print("Find Chrome:", find_app_name("chrome"))
    print("Find Code:", find_app_name("code"))
