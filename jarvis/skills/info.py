"""Information skills for FRIDAY (mini-jarvis package).

Provides time, date, weather (via wttr.in), top 5 news headlines (RSS feed),
and simple mathematics.
"""

from datetime import datetime
import re
import urllib.parse
import xml.etree.ElementTree as ET

import requests

from jarvis.config import get_config, get_logger

logger = get_logger("skills.info")


def get_time() -> str:
    """Return the current time formatted for speech."""
    now = datetime.now()
    time_str = now.strftime("%I:%M %p").lstrip("0")
    return f"It is {time_str}, sir."


def get_date() -> str:
    """Return the current date formatted for speech."""
    now = datetime.now()
    # E.g. Tuesday, December 1st, 2026
    day = now.day
    suffix = "th" if 11 <= day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    date_str = now.strftime(f"%A, %B {day}{suffix}, %Y")
    return f"Today is {date_str}, sir."


def get_weather(city: str | None = None) -> str:
    """Fetch current weather from wttr.in (5s timeout)."""
    cfg = get_config()
    target_city = city if city else cfg.get("user", {}).get("city", "Delhi")
    encoded_city = urllib.parse.quote(target_city)
    url = f"https://wttr.in/{encoded_city}?format=j1"

    try:
        r = requests.get(url, timeout=5.0)
        r.raise_for_status()
        data = r.json()
        current = data["current_condition"][0]
        temp_c = current["temp_C"]
        desc = current["weatherDesc"][0]["value"].lower()
        feels_like = current.get("FeelsLikeC", temp_c)
        return f"In {target_city}, it is currently {temp_c} degrees Celsius and {desc}, feeling like {feels_like} degrees, sir."
    except Exception as exc:
        logger.warning("Weather fetch failed: %s", exc)
        return "I am currently unable to retrieve weather data, sir."


def get_news() -> str:
    """Fetch top 5 news headlines from RSS feed."""
    cfg = get_config()
    rss_url = cfg.get("news", {}).get("rss", "https://feeds.bbci.co.uk/news/rss.xml")

    try:
        r = requests.get(rss_url, timeout=5.0)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        items = root.findall(".//item")[:5]

        if not items:
            return "No news headlines are available at this moment, sir."

        headlines: list[str] = []
        for i, item in enumerate(items):
            title = item.find("title")
            if title is not None and title.text:
                # Clean up title
                clean_title = title.text.strip()
                headlines.append(f"{i+1}. {clean_title}")

        combined = ". ".join(headlines)
        return f"Here are the latest headlines, sir: {combined}."
    except Exception as exc:
        logger.warning("News fetch failed: %s", exc)
        return "News headlines are currently unavailable, sir."


def calculate(expr: str) -> str:
    """Safely calculate simple arithmetic expressions."""
    # Allow only digits, +, -, *, /, %, (, ), ., and spaces
    clean_expr = re.sub(r"[^0-9+\-*/%(). ]", "", expr)
    if not clean_expr.strip():
        return "I could not parse that mathematical expression, sir."

    try:
        result = eval(clean_expr, {"__builtins__": None}, {})
        if isinstance(result, float) and result.is_integer():
            result = int(result)
        return f"{clean_expr.strip()} equals {result}, sir."
    except Exception as exc:
        logger.warning("Calculation failed for '%s': %s", expr, exc)
        return "I was unable to calculate that, sir."


if __name__ == "__main__":
    print("Testing info skills:")
    print("Time:", get_time())
    print("Date:", get_date())
    print("Weather:", get_weather())
    print("Calculate (25 * 4):", calculate("25 * 4"))
