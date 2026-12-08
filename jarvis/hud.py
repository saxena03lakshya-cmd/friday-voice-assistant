"""Bridge to the FRIDAY arc-reactor HUD (hud/FridayHUD.app).

Fire-and-forget UDP JSON to 127.0.0.1:47474. Never blocks and never raises,
so FRIDAY keeps working even if the HUD is missing or closed.
States: listening | thinking | speaking | speak_end | done | hidden | shutdown
"""

import json
import socket
import subprocess
import time

from jarvis.config import PROJECT_ROOT, get_config, get_logger

logger = get_logger("hud")

ADDR = ("127.0.0.1", 47474)
HUD_BIN = PROJECT_ROOT / "hud" / "FridayHUD.app" / "Contents" / "MacOS" / "FridayHUD"
_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
_proc: subprocess.Popen | None = None
_last_level = 0.0


def enabled() -> bool:
    return bool(get_config().get("hud", {}).get("enabled", True)) and HUD_BIN.exists()


def start() -> None:
    """Launch the HUD process (idle/hidden) if it is not already running."""
    global _proc
    if not enabled():
        logger.info("HUD disabled or not built (%s).", HUD_BIN)
        return
    if _proc is not None and _proc.poll() is None:
        return
    subprocess.run(["pkill", "-f", "FridayHUD.app/Contents/MacOS/FridayHUD"], capture_output=True)
    pos = str(get_config().get("hud", {}).get("position", "bottom-right"))
    try:
        _proc = subprocess.Popen([str(HUD_BIN), "--position", pos],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        logger.info("HUD started (pid %s).", _proc.pid)
    except Exception as exc:
        logger.warning("Could not start HUD: %s", exc)


def send(state: str | None = None, level: float | None = None, text: str | None = None) -> None:
    msg: dict = {}
    if state is not None:
        msg["state"] = state
    if level is not None:
        msg["level"] = round(max(0.0, min(1.0, level)), 3)
    if text is not None:
        msg["text"] = text[:220]
    try:
        _sock.sendto(json.dumps(msg).encode("utf-8"), ADDR)
    except Exception:
        pass


def level(value: float) -> None:
    """Audio level 0..1, throttled to ~25 messages/s."""
    global _last_level
    now = time.monotonic()
    if now - _last_level >= 0.04:
        _last_level = now
        send(level=value)


def stop(animate: bool = False) -> None:
    global _proc
    if animate:
        send("shutdown")
        time.sleep(0.9)
    if _proc is not None:
        try:
            _proc.terminate()
            _proc.wait(timeout=2)
        except Exception:
            pass
        _proc = None
    subprocess.run(["pkill", "-f", "FridayHUD.app/Contents/MacOS/FridayHUD"], capture_output=True)
