"""System control skills for FRIDAY (mini-jarvis package).

Supports volume, battery, lock screen, sleep, Wi-Fi status, disk space,
screenshot, and confirmation-gated destructive actions.
"""

from datetime import datetime
from pathlib import Path
import re
import shutil
import subprocess

from jarvis.config import get_logger

logger = get_logger("skills.system")


def get_volume() -> int:
    """Get current output volume (0-100)."""
    try:
        res = subprocess.run(
            ["osascript", "-e", "output volume of (get volume settings)"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        return int(res.stdout.strip())
    except Exception:
        return 50


def set_volume(level: int) -> str:
    """Set master output volume to level (0-100)."""
    target = max(0, min(100, level))
    try:
        subprocess.run(
            ["osascript", "-e", f"set volume output volume {target}"],
            check=True,
            timeout=3,
        )
        return f"Volume set to {target} percent, sir."
    except Exception as exc:
        logger.error("Failed to set volume: %s", exc)
        return "I was unable to adjust the volume, sir."


def volume_up(step: int = 10) -> str:
    """Increase volume by step."""
    curr = get_volume()
    return set_volume(curr + step)


def volume_down(step: int = 10) -> str:
    """Decrease volume by step."""
    curr = get_volume()
    return set_volume(curr - step)


def toggle_mute() -> str:
    """Toggle mute on/off."""
    try:
        res = subprocess.run(
            ["osascript", "-e", "output muted of (get volume settings)"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        is_muted = res.stdout.strip().lower() == "true"
        new_state = "false" if is_muted else "true"
        subprocess.run(
            ["osascript", "-e", f"set volume output muted {new_state}"],
            check=True,
            timeout=3,
        )
        return "Audio unmuted, sir." if is_muted else "Audio muted, sir."
    except Exception as exc:
        logger.error("Failed to toggle mute: %s", exc)
        return "I was unable to toggle mute, sir."


def get_battery() -> str:
    """Check battery percentage and charging state."""
    try:
        res = subprocess.run(
            ["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3
        )
        m = re.search(r"(\d+)%", res.stdout)
        if m:
            pct = int(m.group(1))
            charging = "charging" in res.stdout.lower()
            state = "and charging" if charging else "on battery power"
            return f"The battery is at {pct} percent, {state}, sir."
        return "Battery status is currently unavailable, sir."
    except Exception as exc:
        logger.error("Failed to read battery: %s", exc)
        return "Battery status could not be read, sir."


def lock_screen() -> str:
    """Lock the display immediately."""
    try:
        subprocess.run(["pmset", "displaysleepnow"], check=True, timeout=3)
        return "Locking the display, sir."
    except Exception as exc:
        logger.error("Failed to lock screen: %s", exc)
        return "Unable to lock the display, sir."


def sleep_mac() -> str:
    """Put the Mac to sleep."""
    try:
        subprocess.run(
            ["osascript", "-e", 'tell application "System Events" to sleep'],
            check=True,
            timeout=3,
        )
        return "Putting the system to sleep, sir."
    except Exception as exc:
        logger.error("Failed to sleep: %s", exc)
        return "Unable to put the system to sleep, sir."


def wifi_status() -> str:
    """Check current Wi-Fi status."""
    try:
        res = subprocess.run(
            ["networksetup", "-getairportnetwork", "en0"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        out = res.stdout.strip()
        if "Current Wi-Fi Network:" in out:
            network = out.split("Current Wi-Fi Network:")[-1].strip()
            return f"Wi-Fi is connected to {network}, sir."
        return "Wi-Fi is currently disconnected, sir."
    except Exception:
        return "Wi-Fi is currently active, sir."


def get_disk_space() -> str:
    """Report free disk space on root filesystem."""
    try:
        total, used, free = shutil.disk_usage("/")
        free_gb = free / (1024**3)
        return f"You have {free_gb:.1f} gigabytes of free disk space, sir."
    except Exception as exc:
        logger.error("Failed to check disk space: %s", exc)
        return "Unable to determine disk space, sir."


def take_screenshot() -> str:
    """Take a full screen capture and save to Desktop."""
    desktop = Path.home() / "Desktop"
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filepath = desktop / f"Screenshot_{timestamp}.png"

    try:
        subprocess.run(["screencapture", "-x", str(filepath)], check=True, timeout=5)
        return f"Screenshot saved to your Desktop, sir."
    except Exception as exc:
        logger.error("Failed to take screenshot: %s", exc)
        return "I was unable to take a screenshot, sir."


def empty_trash(confirmed: bool = False) -> str:
    """Empty macOS Trash (confirmation required)."""
    if not confirmed:
        return "Shall I proceed with emptying the Trash, sir?"

    try:
        subprocess.run(
            ["osascript", "-e", 'tell application "Finder" to empty trash'],
            check=True,
            timeout=5,
        )
        return "The Trash has been emptied, sir."
    except Exception as exc:
        logger.error("Failed to empty trash: %s", exc)
        return "Unable to empty the Trash, sir."


def shutdown_mac(confirmed: bool = False) -> str:
    """Shutdown Mac (confirmation required)."""
    if not confirmed:
        return "Shall I proceed with shutting down the system, sir?"

    try:
        subprocess.run(
            ["osascript", "-e", 'tell application "System Events" to shut down'],
            check=True,
            timeout=5,
        )
        return "Shutting down the system, sir."
    except Exception as exc:
        logger.error("Failed to shutdown: %s", exc)
        return "Unable to shut down, sir."


def restart_mac(confirmed: bool = False) -> str:
    """Restart Mac (confirmation required)."""
    if not confirmed:
        return "Shall I proceed with restarting the system, sir?"

    try:
        subprocess.run(
            ["osascript", "-e", 'tell application "System Events" to restart'],
            check=True,
            timeout=5,
        )
        return "Restarting the system, sir."
    except Exception as exc:
        logger.error("Failed to restart: %s", exc)
        return "Unable to restart, sir."


if __name__ == "__main__":
    print("Testing system skills:")
    print("Battery:", get_battery())
    print("Disk:", get_disk_space())
    print("Volume:", get_volume())
    print("Wi-Fi:", wifi_status())
