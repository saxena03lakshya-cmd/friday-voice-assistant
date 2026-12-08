"""Generic macOS agent tools for FRIDAY (mini-jarvis package).

Provides safe, whitelisted generic OS tools:
- run_shortcut / list_shortcuts (macOS Shortcuts CLI)
- find_file (mdfind -name), open_path (open), open_url (open)
- type_text / press_keys / get_frontmost_app (System Events)
- ask_user / confirm_action (voice prompt + STT answer)
"""

from pathlib import Path
import re
import subprocess
import urllib.parse

from jarvis.config import get_logger
from jarvis import listen, stt, voice

logger = get_logger("skills.tools")

CONFIRM_YES = {
    "yes",
    "yeah",
    "yep",
    "sure",
    "proceed",
    "go ahead",
    "do it",
    "affirmative",
    "please",
    "okay",
    "ok",
}
CONFIRM_NO = {
    "no",
    "nope",
    "cancel",
    "stop",
    "abort",
    "never mind",
    "nevermind",
    "negative",
    "don't",
    "do not",
}

SPECIAL_KEY_CODES = {
    "return": 36,
    "enter": 76,
    "tab": 48,
    "space": 49,
    "delete": 51,
    "backspace": 51,
    "escape": 53,
    "esc": 53,
    "left": 123,
    "right": 124,
    "down": 125,
    "up": 126,
}

MODIFIER_MAP = {
    "command": "command down",
    "cmd": "command down",
    "shift": "shift down",
    "option": "option down",
    "alt": "option down",
    "control": "control down",
    "ctrl": "control down",
}


def list_shortcuts() -> str:
    """List available macOS Shortcuts via `shortcuts list`."""
    try:
        res = subprocess.run(
            ["shortcuts", "list"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        names = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        if not names:
            return "No shortcuts are available, sir."
        preview = ", ".join(names[:15])
        suffix = f", and {len(names) - 15} more" if len(names) > 15 else ""
        return f"Available shortcuts: {preview}{suffix}."
    except Exception as exc:
        logger.error("Failed to list shortcuts: %s", exc)
        return "I was unable to list your macOS shortcuts, sir."


def run_shortcut(name: str) -> str:
    """Run a macOS Shortcut by name via `shortcuts run`."""
    clean_name = name.strip()
    if not clean_name:
        return "Please specify a shortcut name, sir."

    logger.info("Running macOS Shortcut: %s", clean_name)
    try:
        res = subprocess.run(
            ["shortcuts", "run", clean_name],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        out = res.stdout.strip()
        if out:
            return f"Shortcut {clean_name} completed: {out[:200]}"
        return f"Ran shortcut {clean_name}, sir."
    except subprocess.TimeoutExpired:
        logger.warning("Shortcut '%s' timed out after 15s.", clean_name)
        return f"Shortcut {clean_name} was started, sir, but is still running."
    except Exception as exc:
        logger.error("Failed to run shortcut '%s': %s", clean_name, exc)
        return f"I was unable to run the shortcut {clean_name}, sir."


def find_file(query: str) -> str:
    """Find files matching `query` by filename using `mdfind -name`."""
    clean_q = query.strip()
    if not clean_q:
        return "Please specify a file name to search for, sir."

    logger.info("Searching files with mdfind -name: %s", clean_q)
    try:
        res = subprocess.run(
            ["mdfind", "-name", clean_q],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        paths = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        if not paths:
            return f"No files matching '{clean_q}' were found, sir."

        home_str = str(Path.home())
        display_paths = []
        for p in paths[:5]:
            short_p = p.replace(home_str, "~", 1) if p.startswith(home_str) else p
            display_paths.append(short_p)
        return f"Found {len(paths)} matches. Top results: " + "; ".join(display_paths)
    except Exception as exc:
        logger.error("find_file failed for '%s': %s", clean_q, exc)
        return f"I could not search for {clean_q}, sir."


def open_path(path: str) -> str:
    """Open a local file or folder path via macOS `open`."""
    clean_p = path.strip()
    if not clean_p:
        return "No path was provided, sir."

    resolved = Path(clean_p).expanduser()
    if not resolved.exists():
        return f"I could not find the path {clean_p}, sir."

    logger.info("Opening path: %s", resolved)
    try:
        subprocess.run(["open", str(resolved)], check=True, timeout=5)
        return f"Opened {resolved.name}, sir."
    except Exception as exc:
        logger.error("Failed to open path %s: %s", resolved, exc)
        return f"I was unable to open {clean_p}, sir."


def open_url(url: str) -> str:
    """Open an HTTP/HTTPS URL in the default browser."""
    clean_url = url.strip()
    if not clean_url:
        return "No URL was provided, sir."

    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", clean_url):
        clean_url = f"https://{clean_url}"

    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme.lower() not in {"http", "https"}:
        return f"Unsupported URL scheme '{parsed.scheme}', sir."

    logger.info("Opening URL: %s", clean_url)
    try:
        subprocess.run(["open", clean_url], check=True, timeout=5)
        return f"Opened {parsed.netloc or clean_url}, sir."
    except Exception as exc:
        logger.error("Failed to open URL %s: %s", clean_url, exc)
        return f"I was unable to open {clean_url}, sir."


def get_frontmost_app() -> str:
    """Return the name of the frontmost active macOS application."""
    script = 'tell application "System Events" to get name of first application process whose frontmost is true'
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            check=True,
            timeout=3,
        )
        app_name = res.stdout.strip()
        return app_name if app_name else "Unknown"
    except Exception as exc:
        logger.error("Failed to get frontmost app: %s", exc)
        return "Unable to determine the frontmost application (check Accessibility permissions)."


def type_text(text: str) -> str:
    """Type text into the frontmost application via System Events."""
    if not text:
        return "No text provided to type, sir."

    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    script = f'tell application "System Events" to keystroke "{escaped}"'
    logger.info("Typing %d chars into frontmost app", len(text))
    try:
        subprocess.run(["osascript", "-e", script], check=True, timeout=5)
        return "Typed the text into the active window, sir."
    except Exception as exc:
        logger.error("Failed to type text: %s", exc)
        return "I could not type text into the active window. Please check Accessibility permissions, sir."


def press_keys(combo: str) -> str:
    """Press a key combination (e.g. 'command+c', 'return', 'command+shift+t') via System Events."""
    raw = combo.strip().lower()
    if not raw:
        return "No key combination was specified, sir."

    parts = [p.strip() for p in re.split(r"[+\-\s]+", raw) if p.strip()]
    if not parts:
        return "Invalid key combination, sir."

    modifiers: list[str] = []
    key_token: str | None = None
    for part in parts:
        if part in MODIFIER_MAP:
            mod = MODIFIER_MAP[part]
            if mod not in modifiers:
                modifiers.append(mod)
        else:
            key_token = part

    if key_token is None:
        return f"No key specified in '{combo}', sir."

    using_clause = f" using {{{', '.join(modifiers)}}}" if modifiers else ""
    if key_token in SPECIAL_KEY_CODES:
        code = SPECIAL_KEY_CODES[key_token]
        action = f"key code {code}{using_clause}"
    else:
        safe_key = key_token[0].replace("\\", "\\\\").replace('"', '\\"')
        action = f'keystroke "{safe_key}"{using_clause}'

    script = f'tell application "System Events" to {action}'
    logger.info("Pressing keys '%s' -> %s", combo, action)
    try:
        subprocess.run(["osascript", "-e", script], check=True, timeout=5)
        return f"Pressed {combo}, sir."
    except Exception as exc:
        logger.error("Failed to press keys '%s': %s", combo, exc)
        return "I could not send that keystroke. Please check Accessibility permissions, sir."


def ask_user(question: str) -> str:
    """Speak a question aloud and return the user's transcribed spoken answer."""
    q = question.strip() or "Could you clarify, sir?"
    logger.info("Asking user: '%s'", q)
    # Wait briefly if a short acknowledgement ("On it, sir.") is still playing
    import time
    deadline = time.monotonic() + 1.5
    while voice.is_speaking() and time.monotonic() < deadline:
        time.sleep(0.03)
    voice.speak(q, block=True)

    wav_path = listen.listen(timeout_seconds=6.0, is_follow_up=False)
    if wav_path is None:
        return "No answer received from user."

    try:
        answer = stt.transcribe(wav_path)
        logger.info("User answered: '%s'", answer)
        return answer if answer else "No clear answer heard."
    finally:
        try:
            if wav_path.exists():
                wav_path.unlink()
        except Exception:
            pass


def confirm_action(question: str) -> str:
    """Ask the user for explicit yes/no voice confirmation before destructive/outward actions."""
    q = question.strip() or "Shall I proceed, sir?"
    answer = ask_user(q)
    norm = answer.lower().strip().rstrip(".!?")

    words = set(norm.split())
    if norm in CONFIRM_YES or bool(words & CONFIRM_YES):
        return "confirmed"
    if norm in CONFIRM_NO or bool(words & CONFIRM_NO):
        return "cancelled"
    return "cancelled"


if __name__ == "__main__":
    print("Testing jarvis.skills.tools:")
    print("Frontmost app:", get_frontmost_app())
    print("Shortcuts:", list_shortcuts())
    print("Find file 'config.toml':", find_file("config.toml"))
