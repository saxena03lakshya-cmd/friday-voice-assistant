"""Greeting and morning briefing module for FRIDAY (mini-jarvis package).

Provides time-aware login/wake greetings, full daily briefings (weather + calendar + news),
and background wake-from-sleep detection with CoreAudio stream recovery.
"""

from datetime import datetime
import json
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable

from jarvis.config import PROJECT_ROOT, get_config, get_logger
from jarvis import voice
from jarvis.skills import info, productivity, system

logger = get_logger("greeting")

STATE_FILE = PROJECT_ROOT / "state.json"
BRIEFING_INTERVAL = 3 * 3600  # 3 hours in seconds

_sleep_monitor_thread: threading.Thread | None = None
_stop_sleep_event = threading.Event()


def _load_state() -> dict[str, Any]:
    """Read persistent state from state.json."""
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception as exc:
            logger.warning("Error reading state.json: %s", exc)
    return {"last_briefing_time": 0.0}


def _save_state(state: dict[str, Any]) -> None:
    """Save persistent state to state.json."""
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=2)
    except Exception as exc:
        logger.warning("Error writing state.json: %s", exc)


def get_salutation() -> str:
    """Return time-aware salutation based on current hour."""
    cfg = get_config()
    name = cfg.get("user", {}).get("name", "sir")
    hour = datetime.now().hour

    if 5 <= hour < 12:
        return f"Good morning, {name}."
    elif 12 <= hour < 17:
        return f"Good afternoon, {name}."
    elif 17 <= hour < 22:
        return f"Good evening, {name}."
    else:
        return f"Working late, {name}?"


def _get_short_weather() -> str:
    """Fetch short weather description for inline greeting."""
    try:
        raw = info.get_weather()
        # raw format: "In Delhi, it is currently 18 degrees Celsius and clear, feeling like 18 degrees, sir."
        m = re.search(r"currently\s+(\d+\s+degrees\s+Celsius\s+and\s+[^,]+)", raw, re.IGNORECASE)
        if m:
            return f"It is currently {m.group(1)}."
    except Exception:
        pass
    return ""


def _get_battery_warning() -> str:
    """Return battery warning if battery is below 30%."""
    try:
        raw = system.get_battery()
        m = re.search(r"(\d+)%", raw)
        if m:
            pct = int(m.group(1))
            if pct < 30 and "charging" not in raw.lower():
                return f"Battery is at {pct} percent."
    except Exception:
        pass
    return ""


def _get_first_event() -> str:
    """Return today's first calendar event if one exists."""
    try:
        cal = productivity.get_calendar_events()
        if "no events" not in cal.lower() and "unavailable" not in cal.lower():
            # E.g. "You have 2 events today, sir: Meeting, Standup."
            parts = cal.split("today, sir:")
            if len(parts) > 1:
                first = parts[1].split(",")[0].strip().rstrip(".")
                return f"First event today is {first}."
    except Exception:
        pass
    return ""


def briefing(speak_output: bool = True) -> str:
    """Morning / daily briefing: weather + calendar + 3 top headlines (under 45s)."""
    cfg = get_config()
    name = cfg.get("user", {}).get("name", "sir")

    parts: list[str] = [f"Here is your briefing, {name}."]

    # 1. Weather
    try:
        weather_text = info.get_weather()
        parts.append(weather_text)
    except Exception:
        pass

    # 2. Calendar
    try:
        cal_text = productivity.get_calendar_events()
        parts.append(cal_text)
    except Exception:
        pass

    # 3. Top 3 headlines
    try:
        news_text = info.get_news()
        # news_text format: "Here are the latest headlines, sir: 1. ... 2. ... 3. ..."
        items = re.findall(r"\d+\.\s+[^.]+", news_text)
        if items:
            top3 = ". ".join(items[:3])
            parts.append(f"Top headlines: {top3}.")
    except Exception:
        pass

    full_briefing = " ".join(parts)

    # Update last briefing timestamp
    state = _load_state()
    state["last_briefing_time"] = time.time()
    _save_state(state)

    logger.info("Generated briefing: %s", full_briefing)
    if speak_output:
        voice.speak(full_briefing, block=True)
    return full_briefing


def greet(kind: str = "login", speak_output: bool = True) -> str:
    """Speak a time-aware greeting upon login or wake from sleep.

    Args:
        kind: 'login' for full startup greeting, 'wake' for short wake greeting.
        speak_output: If True, speaks the greeting aloud.

    Returns:
        The spoken greeting text.
    """
    now = datetime.now()
    cfg = get_config()
    name = cfg.get("user", {}).get("name", "sir")

    if kind == "login" and time.time() - _load_state().get("last_briefing_time", 0.0) < BRIEFING_INTERVAL:
        # Restarted soon after a full briefing (e.g. after "Friday, turn off completely"): keep it short
        text = "FRIDAY online."
        if speak_output:
            voice.speak(text, block=True)
        return text

    if kind == "login":
        # Full login greeting
        salutation = get_salutation()
        time_str = now.strftime("%I:%M %p").lstrip("0")
        time_phrase = f"The time is {time_str}."

        parts = [salutation, time_phrase]

        weather = _get_short_weather()
        if weather:
            parts.append(weather)

        battery = _get_battery_warning()
        if battery:
            parts.append(battery)

        event = _get_first_event()
        if event:
            parts.append(event)

        text = " ".join(parts)

        # Update briefing timestamp
        state = _load_state()
        state["last_briefing_time"] = time.time()
        _save_state(state)

    else:
        # Shorter wake greeting
        salutation = f"Welcome back, {name}."
        state = _load_state()
        last_time = state.get("last_briefing_time", 0.0)

        # Only append weather/update if more than 3 hours since last briefing
        if (time.time() - last_time) >= BRIEFING_INTERVAL:
            weather = _get_short_weather()
            text = f"{salutation} {weather}".strip() if weather else salutation
            state["last_briefing_time"] = time.time()
            _save_state(state)
        else:
            text = salutation

    logger.info("Greeting (%s): '%s'", kind, text)
    if speak_output:
        voice.speak(text, block=True)
    return text


def _sleep_monitor_loop(on_wake: Callable[[], None] | None = None) -> None:
    """Check for wall-clock time jumps indicating the Mac was asleep."""
    last_tick = time.time()

    while not _stop_sleep_event.is_set():
        time.sleep(5.0)
        now = time.time()
        jump = now - last_tick

        if jump > 60.0:
            logger.info("Mac wake detected (wall-clock jump of %.1fs).", jump)

            # CoreAudio streams often die or corrupt across sleep; restart them
            try:
                from jarvis import audio, wakeword
                logger.info("Recovering CoreAudio stream and resetting wakeword...")
                audio.stop_stream()
                time.sleep(0.5)
                audio.get_stream()
                audio.clear_queue()
                wakeword.reset()
                logger.info("CoreAudio stream recovered successfully.")
            except Exception as exc:
                logger.error("Error recovering audio stream after sleep: %s", exc)

            if on_wake:
                try:
                    on_wake()
                except Exception as exc:
                    logger.error("Error in on_wake callback: %s", exc)
            else:
                greet("wake", speak_output=True)

        last_tick = time.time()


def start_sleep_monitor(on_wake: Callable[[], None] | None = None) -> threading.Thread:
    """Start background thread monitoring wake-from-sleep."""
    global _sleep_monitor_thread
    _stop_sleep_event.clear()
    _sleep_monitor_thread = threading.Thread(
        target=_sleep_monitor_loop, args=(on_wake,), daemon=True
    )
    _sleep_monitor_thread.start()
    logger.info("Wake-from-sleep monitor started.")
    return _sleep_monitor_thread


def stop_sleep_monitor() -> None:
    """Stop the background sleep monitor thread."""
    _stop_sleep_event.set()


if __name__ == "__main__":
    print("Testing jarvis.greeting standalone:")
    print("Salutation:", get_salutation())
    print("\n--- Testing Login Greeting ---")
    login_msg = greet("login", speak_output=False)
    print("Login greeting:", login_msg)

    print("\n--- Testing Wake Greeting ---")
    wake_msg = greet("wake", speak_output=False)
    print("Wake greeting:", wake_msg)

    print("\n--- Testing Briefing ---")
    brief_msg = briefing(speak_output=False)
    print("Briefing text:", brief_msg)
