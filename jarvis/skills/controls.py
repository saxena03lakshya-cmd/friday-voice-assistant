"""Mac controls FRIDAY performs herself: Wi-Fi, Bluetooth, Dark Mode, brightness, alarms."""

import json
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta

from jarvis.config import PROJECT_ROOT, get_config, get_logger

logger = get_logger("skills.controls")

ALARMS_PATH = PROJECT_ROOT / "state" / "alarms.json"
_alarm_timers: dict[float, threading.Timer] = {}


def _run(cmd: list[str], timeout: float = 6) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        logger.warning("%s failed: %s", cmd[0], exc)
        return None


def _wifi_device() -> str:
    r = _run(["networksetup", "-listallhardwareports"])
    m = re.search(r"Hardware Port: Wi-Fi\nDevice: (\w+)", r.stdout if r else "")
    return m.group(1) if m else "en0"


def wifi(on: bool) -> str:
    r = _run(["networksetup", "-setairportpower", _wifi_device(), "on" if on else "off"])
    if r is None or r.returncode != 0:
        return "I couldn't change Wi-Fi, sir."
    return f"Wi-Fi is {'on' if on else 'off'}."


def bluetooth(on: bool) -> str:
    tool = shutil.which("blueutil") or ("/opt/homebrew/bin/blueutil" if shutil.which("/opt/homebrew/bin/blueutil") else None)
    if tool:
        r = _run([tool, "--power", "1" if on else "0"])
        if r is not None and r.returncode == 0:
            return f"Bluetooth is {'on' if on else 'off'}."
    _run(["open", "x-apple.systempreferences:com.apple.BluetoothSettings"])
    return "I've opened Bluetooth settings for you, sir. Install blueutil and I can switch it myself."


def dark_mode(mode: str = "toggle") -> str:
    value = {"on": "true", "dark": "true", "off": "false", "light": "false"}.get(mode.lower(), "not dark mode")
    r = _run(["osascript", "-e",
              f'tell application "System Events" to tell appearance preferences to set dark mode to {value}'])
    if r is None or r.returncode != 0:
        return "I couldn't change the appearance, sir. Allow Friday to control System Events when macOS asks."
    now = _run(["osascript", "-e", 'tell application "System Events" to tell appearance preferences to get dark mode'])
    return "Dark mode is on." if now and now.stdout.strip() == "true" else "Light mode is on."


def brightness(direction: str = "up", steps: int = 4) -> str:
    """Brightness up/down via the keyboard brightness keys (needs Accessibility)."""
    code = 144 if direction.lower() in {"up", "increase", "higher", "brighter", "max"} else 145
    n = 16 if direction.lower() in {"max", "min", "full", "lowest"} else max(1, min(16, int(steps)))
    r = _run(["osascript", "-e", f'tell application "System Events" to repeat {n} times\nkey code {code}\nend repeat'])
    if r is None or r.returncode != 0:
        return "I need Accessibility permission to change brightness, sir."
    return f"Brightness {'up' if code == 144 else 'down'}."


# ---------------------------------------------------------------- alarms
def _parse_when(text: str) -> datetime | None:
    t = text.lower().strip()
    now = datetime.now()
    m = re.search(r"in (\d+)\s*(minute|min|hour|hr|second|sec)s?", t)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {"minute": 60, "min": 60, "hour": 3600, "hr": 3600, "second": 1, "sec": 1}[unit] * n
        return now + timedelta(seconds=delta)
    m = re.search(r"(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?", t)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
    if not ap and re.search(r"wake me|morning", t):
        ap = "am"
    if not ap and re.search(r"evening|tonight|night", t):
        ap = "pm"
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    when = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    if "tomorrow" in t:
        return when + timedelta(days=1)  # "6:30 tomorrow" = 6:30 AM tomorrow unless pm was said
    if not ap and when <= now and h < 12:
        when += timedelta(hours=12)  # "7" in the evening means 7 pm
    if when <= now:
        when += timedelta(days=1)
    return when


def _ring(ts: float, label: str) -> None:
    from jarvis import voice, wakeword

    _alarm_timers.pop(ts, None)
    _save([a for a in _load() if a["ts"] != ts])
    name = get_config().get("user", {}).get("name", "sir")
    _run(["osascript", "-e", f'display notification "{label or "Alarm"}" with title "FRIDAY" sound name "Glass"'])
    for _ in range(3):
        wakeword.play_chime(block=True)
        time.sleep(0.15)
    voice.speak(f"{name}, it's {datetime.now().strftime('%I:%M %p').lstrip('0')}. "
                + (f"Your alarm: {label}." if label else "This is your alarm."), block=True)


def _load() -> list[dict]:
    try:
        return json.loads(ALARMS_PATH.read_text())
    except Exception:
        return []


def _save(alarms: list[dict]) -> None:
    ALARMS_PATH.parent.mkdir(parents=True, exist_ok=True)
    ALARMS_PATH.write_text(json.dumps(alarms))


def _schedule(ts: float, label: str) -> None:
    delay = max(0.0, ts - time.time())
    timer = threading.Timer(delay, _ring, args=(ts, label))
    timer.daemon = True
    timer.start()
    _alarm_timers[ts] = timer


def set_alarm(when: str, label: str = "") -> str:
    dt = _parse_when(when)
    if dt is None:
        return "What time should I set the alarm for, sir?"
    ts = dt.timestamp()
    _save(_load() + [{"ts": ts, "label": label}])
    _schedule(ts, label)
    day = "tomorrow " if dt.date() > datetime.now().date() else ""
    return f"Alarm set for {day}{dt.strftime('%I:%M %p').lstrip('0')}."


def restore_alarms() -> None:
    """Re-arm alarms saved before a restart (called at startup)."""
    keep = [a for a in _load() if a["ts"] > time.time() - 60]
    _save(keep)
    for a in keep:
        _schedule(a["ts"], a.get("label", ""))
    if keep:
        logger.info("Restored %d alarm(s).", len(keep))
