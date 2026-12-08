"""F5 push-to-talk toggle.

hud/FridayKey.app (a LaunchAgent) catches the F5 key system-wide and sends "toggle" over UDP
to 127.0.0.1:47475. If FRIDAY is fully off it launches Friday.app instead.

- FRIDAY idle  -> F5 wakes her exactly like saying "Friday" (HUD + chime + listening).
- FRIDAY busy  -> F5 closes her: stops listening/speaking, hides the HUD, back to standby.
"""

import socket
import threading

from jarvis import hud
from jarvis.config import get_logger

logger = get_logger("hotkey")

PORT = 47475

wake_event = threading.Event()    # set -> main loop treats it as a bare "Friday"
cancel_event = threading.Event()  # set -> abort the current conversation
_busy = threading.Event()         # set while a conversation (listen/think/speak) is running


def set_busy(on: bool) -> None:
    if on:
        _busy.set()
    else:
        _busy.clear()
        cancel_event.clear()


def is_busy() -> bool:
    return _busy.is_set()


def _toggle() -> None:
    from jarvis import voice

    if _busy.is_set():
        logger.info("F5: closing FRIDAY.")
        cancel_event.set()
        voice.stop(interrupted=True)
        hud.send("done")
    else:
        logger.info("F5: waking FRIDAY.")
        hud.send("listening", text="Listening…")  # instant visual response
        wake_event.set()


def _serve() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", PORT))
    except OSError as exc:
        logger.warning("F5 hotkey listener could not bind port %d: %s", PORT, exc)
        return
    while True:
        try:
            data, _ = sock.recvfrom(256)
        except OSError:
            continue
        if data.strip() == b"toggle":
            try:
                _toggle()
            except Exception as exc:
                logger.error("F5 toggle failed: %s", exc, exc_info=True)


def start() -> None:
    threading.Thread(target=_serve, daemon=True, name="HotkeyListener").start()
