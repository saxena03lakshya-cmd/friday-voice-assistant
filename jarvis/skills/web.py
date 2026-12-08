"""Web skills for FRIDAY (mini-jarvis package).

Supports web search, opening common sites (YouTube, Gmail, GitHub),
and playing search queries on YouTube.
"""

import subprocess
import urllib.parse

from jarvis.config import get_logger

logger = get_logger("skills.web")

SITE_URLS = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "google": "https://www.google.com",
    "reddit": "https://www.reddit.com",
    "twitter": "https://twitter.com",
    "x": "https://x.com",
    "wikipedia": "https://www.wikipedia.org",
}


_BROWSERS = {"chrome": "Google Chrome", "google chrome": "Google Chrome", "safari": "Safari",
             "firefox": "Firefox", "brave": "Brave Browser", "edge": "Microsoft Edge", "arc": "Arc"}


def search_web(query: str, browser: str = "") -> str:
    """Google search in the named browser (Chrome, Safari, ...) or the default browser."""
    clean_q = query.strip()
    encoded = urllib.parse.quote_plus(clean_q)
    url = f"https://www.google.com/search?q={encoded}"
    app = _BROWSERS.get(browser.lower().strip(), "")

    logger.info("Searching web for: %s (browser=%s)", clean_q, app or "default")
    try:
        subprocess.run(["open", "-a", app, url] if app else ["open", url], check=True, timeout=5)
        return f"Searching {'in ' + browser.title() + ' ' if app else ''}for {clean_q}."
    except Exception as exc:
        logger.error("Failed to search web: %s", exc)
        return "I was unable to perform the search, sir."


def open_site(site_name: str) -> str:
    """Open a predefined website by name or URL."""
    s = site_name.strip().lower()
    url = SITE_URLS.get(s)

    if not url:
        if s.startswith("http://") or s.startswith("https://"):
            url = s
        elif "." in s:
            url = f"https://{s}"
        else:
            return search_web(site_name)

    logger.info("Opening URL: %s", url)
    try:
        subprocess.run(["open", url], check=True, timeout=5)
        name_display = s.capitalize() if s in SITE_URLS else s
        return f"Opening {name_display}, sir."
    except Exception as exc:
        logger.error("Failed to open site: %s", exc)
        return f"Unable to open {site_name}, sir."


def play_youtube(query: str) -> str:
    """Open YouTube search results for a video/music query."""
    clean_q = query.strip()
    encoded = urllib.parse.quote_plus(clean_q)
    url = f"https://www.youtube.com/results?search_query={encoded}"

    logger.info("Playing on YouTube: %s", clean_q)
    try:
        subprocess.run(["open", url], check=True, timeout=5)
        return f"Playing {clean_q} on YouTube, sir."
    except Exception as exc:
        logger.error("Failed to open YouTube: %s", exc)
        return "Unable to search YouTube, sir."


if __name__ == "__main__":
    print("Testing web skills...")
    print("Predefined sites:", list(SITE_URLS.keys()))
