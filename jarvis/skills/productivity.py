"""Productivity skills for FRIDAY (mini-jarvis package).

Supports Apple Reminders, Notes, Calendar events, countdown timers,
and clipboard dictation.
"""

from datetime import datetime
import subprocess
import threading

from jarvis.config import get_logger
from jarvis import voice

logger = get_logger("skills.productivity")

_active_timers: list[threading.Timer] = []


def create_reminder(text: str) -> str:
    """Create a new item in Apple Reminders."""
    clean_text = text.strip().replace('"', '\\"')
    script = f'tell application "Reminders" to make new reminder with properties {{name:"{clean_text}"}}'
    try:
        subprocess.run(["osascript", "-e", script], check=True, timeout=5)
        return f"Created reminder: {text}, sir."
    except Exception as exc:
        logger.error("Failed to create reminder: %s", exc)
        return "I was unable to create the reminder, sir."


def create_note(text: str) -> str:
    """Create a new note in Apple Notes."""
    clean_text = text.strip().replace('"', '\\"')
    script = f'tell application "Notes" to make new note with properties {{body:"{clean_text}"}}'
    try:
        subprocess.run(["osascript", "-e", script], check=True, timeout=5)
        return f"Note created: {text}, sir."
    except Exception as exc:
        logger.error("Failed to create note: %s", exc)
        return "I was unable to create the note, sir."


def get_calendar_events() -> str:
    """Read today's calendar events (with 10s timeout)."""
    script = """
    set now to current date
    set startOfDay to now - (time of now)
    set endOfDay to startOfDay + (24 * 60 * 60)
    set output to ""
    tell application "Calendar"
        repeat with cal in calendars
            set evs to (every event of cal whose start date >= startOfDay and start date < endOfDay)
            repeat with ev in evs
                set output to output & (summary of ev) & ", "
            end repeat
        end repeat
    end tell
    return output
    """
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
        events_str = res.stdout.strip().rstrip(", ")
        if not events_str:
            return "You have no events scheduled for today, sir."
        events = [e.strip() for e in events_str.split(",") if e.strip()]
        return f"You have {len(events)} event{'s' if len(events) != 1 else ''} today, sir: {', '.join(events)}."
    except Exception as exc:
        logger.error("Failed to read calendar: %s", exc)
        return "Calendar events are currently unavailable, sir."


def set_timer(seconds: int, label: str = "") -> str:
    """Set a background countdown timer that speaks an alert upon completion."""
    target_sec = max(1, int(seconds))

    def timer_done() -> None:
        alert_msg = f"Sir, your timer for {label if label else f'{target_sec} seconds'} has finished."
        logger.info("Timer expired: %s", alert_msg)
        voice.speak(alert_msg, block=False)

    timer = threading.Timer(target_sec, timer_done)
    timer.daemon = True
    timer.start()
    _active_timers.append(timer)

    if target_sec >= 60:
        mins = target_sec // 60
        secs = target_sec % 60
        time_str = f"{mins} minute{'s' if mins != 1 else ''}" + (f" {secs} seconds" if secs else "")
    else:
        time_str = f"{target_sec} seconds"

    return f"Timer set for {time_str}, sir."


def copy_to_clipboard(text: str) -> str:
    """Copy text directly to macOS clipboard using pbcopy."""
    clean_text = text.strip()
    try:
        subprocess.run(["pbcopy"], input=clean_text.encode("utf-8"), check=True, timeout=3)
        return "Copied to clipboard, sir."
    except Exception as exc:
        logger.error("Failed to copy to clipboard: %s", exc)
        return "Unable to copy to clipboard, sir."


if __name__ == "__main__":
    print("Testing productivity skills:")
    print("Clipboard test:", copy_to_clipboard("FRIDAY clipboard test"))
    print("Timer test:", set_timer(3, "test timer"))
