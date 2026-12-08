"""Drive Music.app through the macOS Accessibility API (pyobjc), the way a person would.

Why not keystrokes/AppleScript: Music's window often lives on another Space (e.g. while a
full-screen video plays in Chrome), so keys went to the wrong app and `entire contents`
took ~35 s. AX calls are in-process and take milliseconds; they need Friday.app to have
Accessibility permission (it does).

Flow used by applemusic.play_track():
  bring Music forward -> open the song's music:// link -> wait for the album page ->
  double-click the song's row (or press Play for a single) -> confirm in the
  mini player that it is playing -> switch back to the app the user was in.
"""

import difflib
import re
import subprocess
import time

from jarvis.config import get_logger

logger = get_logger("skills.music_ui")

BUNDLE = "com.apple.Music"
_MAX_NODES = 4000


def _mods():
    import AppKit
    import ApplicationServices as AS
    import Quartz

    return AppKit, AS, Quartz


def available() -> bool:
    try:
        _, AS, _ = _mods()
        return bool(AS.AXIsProcessTrusted())
    except Exception as exc:
        logger.warning("Accessibility API unavailable: %s", exc)
        return False


# ------------------------------------------------------------------ AX helpers
def _attr(e, name):
    _, AS, _ = _mods()
    err, v = AS.AXUIElementCopyAttributeValue(e, name, None)
    return v if err == 0 else None


def _kids(e) -> list:
    return list(_attr(e, "AXChildren") or [])


def _find(root, pred, limit: int = _MAX_NODES) -> list:
    out, stack, seen = [], [root], 0
    while stack and seen < limit:
        e = stack.pop()
        seen += 1
        if pred(e):
            out.append(e)
        stack.extend(reversed(_kids(e)))
    return out


def _press(e) -> bool:
    _, AS, _ = _mods()
    return AS.AXUIElementPerformAction(e, "AXPress") == 0


def _frame(e) -> tuple[float, float, float, float]:
    _, AS, _ = _mods()
    _, pt = AS.AXValueGetValue(_attr(e, "AXPosition"), AS.kAXValueCGPointType, None)
    _, sz = AS.AXValueGetValue(_attr(e, "AXSize"), AS.kAXValueCGSizeType, None)
    return pt.x, pt.y, sz.width, sz.height


def _double_click(e) -> None:
    """Real double-click on an element (Music has no AX action that plays a row); the pointer is put back."""
    _, _, Q = _mods()
    x, y, w, h = _frame(e)
    pos = (x + w * 0.45, y + h / 2)
    old = Q.CGEventGetLocation(Q.CGEventCreate(None))
    for n in (1, 2):
        for typ in (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp):
            ev = Q.CGEventCreateMouseEvent(None, typ, pos, Q.kCGMouseButtonLeft)
            Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, n)
            Q.CGEventPost(Q.kCGHIDEventTap, ev)
    Q.CGWarpMouseCursorPosition(old)


def _scroll_into_view(area, find_row):
    """Scroll the content area until the row is fully visible; returns the (re-found) row."""
    _, _, Q = _mods()
    row = find_row()
    for _ in range(25):
        if row is None:
            return None
        ax_, ay, aw, ah = _frame(area)
        _, ry, _, rh = _frame(row)
        if ry >= ay + 40 and ry + rh <= ay + ah - 10:
            return row
        old = Q.CGEventGetLocation(Q.CGEventCreate(None))
        Q.CGWarpMouseCursorPosition((ax_ + aw / 2, ay + ah / 2))
        lines = -6 if ry + rh > ay + ah - 10 else 6
        Q.CGEventPost(Q.kCGHIDEventTap, Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitLine, 1, lines))
        Q.CGWarpMouseCursorPosition(old)
        time.sleep(0.12)
        row = find_row()
    return row


def _norm(s: str) -> str:
    return re.sub(r"\s*[\(\[].*?[\)\]]", "", s or "").strip().lower()


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()


# ------------------------------------------------------------------ app/window
def _music_app():
    AppKit, _, _ = _mods()
    apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE)
    return apps[0] if apps else None


def _frontmost_pid() -> int | None:
    _, AS, _ = _mods()
    app = _attr(AS.AXUIElementCreateSystemWide(), "AXFocusedApplication")
    if app is None:
        return None
    err, pid = AS.AXUIElementGetPid(app, None)
    return pid if err == 0 else None


def restore_front(pid: int | None) -> None:
    AppKit, _, _ = _mods()
    m = _music_app()
    if not pid or (m and pid == m.processIdentifier()):
        return
    app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is not None:
        app.activateWithOptions_(0)


def _window(wait: float = 6.0):
    """Bring Music to the front of the current Space and return its main AX window."""
    _, AS, _ = _mods()
    if _music_app() is None:
        subprocess.run(["open", "-a", "Music"], capture_output=True, timeout=8)
        end = time.time() + 8
        while _music_app() is None and time.time() < end:
            time.sleep(0.2)
    m = _music_app()
    if m is None:
        return None, None
    ax = AS.AXUIElementCreateApplication(m.processIdentifier())
    subprocess.run(["open", "-a", "Music"], capture_output=True, timeout=8)  # activates, switches Space
    end = time.time() + wait
    while time.time() < end:
        wins = [w for w in (_attr(ax, "AXWindows") or []) if _attr(w, "AXSubrole") == "AXStandardWindow"]
        if wins and _attr(ax, "AXFrontmost"):
            return ax, wins[0]
        if not wins and time.time() > end - wait / 2:
            subprocess.run(["osascript", "-e", 'tell application "Music" to reopen'], capture_output=True, timeout=5)
        time.sleep(0.1)
    logger.warning("Music window did not appear on this Space.")
    return ax, None


def _content(win):
    """Right-hand content scroll area of the main window."""
    split = [c for c in _kids(win) if _attr(c, "AXRole") == "AXSplitGroup"]
    if not split:
        return None
    areas = [c for c in _kids(split[0]) if _attr(c, "AXRole") == "AXScrollArea"]
    return areas[-1] if areas else None


def _texts(root) -> list[str]:
    return [str(_attr(t, "AXValue") or "") for t in _find(root, lambda e: _attr(e, "AXRole") == "AXStaticText", 600)]


def now_playing(win) -> tuple[bool, str]:
    """(is_playing, title) from the mini player strip at the top of the window."""
    mp = _find(win, lambda e: _attr(e, "AXDescription") == "Mini Player", 1500)
    if not mp:
        return False, ""
    buttons = [_attr(b, "AXDescription") for b in _kids(mp[0]) if _attr(b, "AXRole") == "AXButton"]
    texts = [t for t in _texts(mp[0]) if t]
    return ("Pause" in buttons), (texts[0] if texts else "")


def _restart_music() -> None:
    logger.info("Apple Music catalogue not loading; restarting Music.")
    m = _music_app()
    if m is not None:
        m.terminate()
        end = time.time() + 6
        while not m.isTerminated() and time.time() < end:
            time.sleep(0.2)
    subprocess.run(["open", "-g", "-a", "Music"], capture_output=True, timeout=8)
    time.sleep(4.0)


# ------------------------------------------------------------------ main entry
def play_catalog_track(track: dict) -> tuple[bool, str]:
    """Open the catalogue track in Music and start it. Returns (ok, detail)."""
    url = track.get("trackViewUrl", "").split("&uo=")[0]
    if not url:
        return False, "no link"
    music_url = "music://" + url.split("://", 1)[1]
    name = track.get("trackName", "")
    single = int(track.get("trackCount") or 0) == 1
    prev = _frontmost_pid()
    try:
        for attempt in range(2):
            ax, win = _window()
            if win is None:
                return False, "Music window unavailable"
            subprocess.run(["open", music_url], capture_output=True, timeout=8)
            def find_row():
                c = _content(win)
                if c is None:
                    return None
                rows = _find(c, lambda e: _attr(e, "AXRole") == "AXGroup"
                             and _similar(str(_attr(e, "AXDescription") or ""), name) > 0.85)
                return rows[0] if rows else None

            row, play_btn, broken = None, None, False
            end = time.time() + 7.0
            while time.time() < end:
                time.sleep(0.25)
                c = _content(win)
                if c is None:
                    continue
                if any("Something went wrong" in t for t in _texts(c)):
                    broken = True
                    break
                row = find_row()
                if row is not None:
                    btns = _find(c, lambda e: _attr(e, "AXRole") == "AXButton" and _attr(e, "AXTitle") == "Play", 800)
                    play_btn = btns[0] if btns else None
                    break
            if broken and attempt == 0:
                _restart_music()
                continue
            if row is None:
                return False, "song page did not load"
            if single and play_btn is not None:
                _press(play_btn)  # a single's big Play button plays exactly this song
            else:
                row = _scroll_into_view(_content(win), find_row)
                if row is None:
                    return False, "song row not found"
                _double_click(row)
            for _ in range(16):
                time.sleep(0.25)
                playing, title = now_playing(win)
                if playing and _similar(title, name) > 0.7:
                    return True, title
            return False, "pressed play but it did not start"
        return False, "Apple Music is not loading"
    finally:
        restore_front(prev)
