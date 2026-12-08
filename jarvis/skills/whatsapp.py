"""WhatsApp messaging skill for FRIDAY (mini-jarvis package).

Primary path (when contacts.find_contact resolves a phone number or user speaks a phone number):
- Opens whatsapp://send?phone=<digits>&text=<urlencoded message>
- Waits for WhatsApp frontmost (up to 8 s) + 1.2 s chat load
- Confirms exact message text when [messaging].confirm_before_send = true, then presses Return.

Fallback UI search path (when find_contact returns no phone number):
- Activates WhatsApp, presses Cmd+F, types spoken name, waits 1.5 s
- Presses Down then Return to open the top matching chat
- Types message via System Events keystroke (or clipboard paste for non-ASCII)
- Reads opened chat name and speaks "I found <name>." before spoken confirmation
- On yes, presses Return via System Events (graceful Accessibility fallback if blocked).
"""

import subprocess
import time
import urllib.parse

from jarvis.config import get_config, get_logger
from jarvis.skills import contacts, tools

logger = get_logger("skills.whatsapp")


def build_whatsapp_url(phone_digits: str, message: str) -> str:
    """Build whatsapp://send URL with URL-encoded message text."""
    encoded = urllib.parse.quote(message, safe="")
    return f"whatsapp://send?phone={phone_digits}&text={encoded}"


def _whatsapp_front() -> bool:
    return "whatsapp" in tools.get_frontmost_app().lower()


def _wait_for_whatsapp_frontmost(max_wait: float = 8.0, extra_wait: float = 1.2) -> bool:
    """Poll until WhatsApp is the frontmost application (up to max_wait), then wait extra_wait.

    Returns False if it never came forward: callers must then NOT type anything, or the
    keystrokes (the message!) would land in whatever app is in front, e.g. Chrome.
    """
    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        if _whatsapp_front():
            if extra_wait > 0:
                time.sleep(extra_wait)
            return True
        subprocess.run(["open", "-a", "WhatsApp"], capture_output=True, timeout=5)
        time.sleep(0.4)
    logger.warning("WhatsApp never became frontmost; not typing anything.")
    return False


class NotFront(Exception):
    """WhatsApp lost focus mid-flow; stop before typing into another app."""


def _run_system_events(script: str) -> bool:
    """Run a System Events AppleScript snippet, returning False if Accessibility fails.

    Every keystroke goes to the frontmost app, so WhatsApp must be in front first.
    """
    if not _whatsapp_front() and not _wait_for_whatsapp_frontmost(max_wait=2.5, extra_wait=0.3):
        raise NotFront()
    try:
        subprocess.run(["osascript", "-e", script], check=True, timeout=5)
        return True
    except Exception as exc:
        logger.warning("WhatsApp System Events failed (Accessibility?): %s", exc)
        return False


def _press_return_system_events() -> bool:
    """Press Return in the frontmost window via macOS System Events."""
    return _run_system_events('tell application "System Events" to keystroke return')


def _press_key_code(code: int, modifiers: list[str] | None = None) -> bool:
    """Press a key code (optionally with modifiers) via System Events."""
    using = f" using {{{', '.join(modifiers)}}}" if modifiers else ""
    return _run_system_events(
        f'tell application "System Events" to key code {code}{using}'
    )


def _type_into_frontmost(text: str) -> bool:
    """Type ASCII text via System Events keystroke, or paste via clipboard for non-ASCII."""
    if not text:
        return True

    if text.isascii() and "\n" not in text and "\r" not in text:
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return _run_system_events(
            f'tell application "System Events" to keystroke "{escaped}"'
        )

    # Non-ASCII or multiline: copy via pbcopy and paste with Cmd+V
    try:
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True, timeout=3)
    except Exception as exc:
        logger.error("Failed to copy non-ASCII text to clipboard: %s", exc)
        return False

    return _run_system_events(
        'tell application "System Events" to keystroke "v" using {command down}'
    )


def _get_opened_chat_name(fallback_name: str) -> str:
    """Try to read the opened WhatsApp chat name from front window / header UI elements."""
    script = '''
    tell application "System Events"
        tell process "WhatsApp"
            set winName to ""
            try
                set winName to (name of front window as text)
            end try
            if winName is not "" and winName is not "WhatsApp" and winName is not "Chats" then
                return winName
            end if
            try
                set texts to value of every static text of front window
                repeat with t in texts
                    set s to (t as text)
                    if s is not "" and s is not "WhatsApp" and s is not "Chats" and s is not "Search" and s is not "Type a message" then
                        return s
                    end if
                end repeat
            end try
        end tell
    end tell
    return ""
    '''
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=3,
        )
        detected = res.stdout.strip()
        if detected and detected.lower() not in {"whatsapp", "chats", "search", "missing value"}:
            return detected
    except Exception as exc:
        logger.debug("Could not inspect WhatsApp chat title: %s", exc)
    return fallback_name


def _send_whatsapp_via_search(contact_name: str, clean_msg: str) -> str:
    """Fallback flow when Contacts has no phone number: search inside WhatsApp Desktop."""
    logger.info("Contact '%s' has no cached phone; falling back to WhatsApp UI search.", contact_name)
    try:
        subprocess.run(["open", "-a", "WhatsApp"], check=True, timeout=5)
    except Exception as exc:
        logger.error("Failed to activate WhatsApp: %s", exc)
        return "I was unable to open WhatsApp, sir."

    if not _wait_for_whatsapp_frontmost(max_wait=8.0, extra_wait=0.5):
        return "WhatsApp didn't come to the front, sir, so I didn't type anything."

    # Cmd+F to focus WhatsApp chat search bar
    if not _run_system_events('tell application "System Events" to keystroke "f" using {command down}'):
        return "I opened WhatsApp, sir, but need Accessibility permission to search chats."

    time.sleep(0.3)

    # Type spoken name and wait 1.5 s for search results
    if not _type_into_frontmost(contact_name):
        return "I opened WhatsApp, sir, but need Accessibility permission to type the contact name."

    time.sleep(1.5)

    # Press Down (key code 125) then Return (key code 36) to open top chat
    if not _press_key_code(125):
        return "I searched WhatsApp, sir, but need Accessibility permission to select the chat."
    time.sleep(0.2)
    if not _press_key_code(36):
        return "I searched WhatsApp, sir, but need Accessibility permission to open the chat."

    time.sleep(0.6)

    # Inspect chat name found before typing/confirming
    chat_name = _get_opened_chat_name(fallback_name=contact_name)

    # Type message into the message box (clipboard paste for non-ASCII)
    if not _type_into_frontmost(clean_msg):
        return "The chat is open, sir, but I need Accessibility permission to type the message."

    confirm_before_send = bool(
        get_config().get("messaging", {}).get("confirm_before_send", True)
    )
    if confirm_before_send:
        question = f"I found {chat_name}. Sending '{clean_msg}' to {chat_name} on WhatsApp. Shall I send it?"
        if tools.confirm_action(question) != "confirmed":
            return f"Cancelled sending the WhatsApp message to {chat_name}, sir."

    if not _press_return_system_events():
        return "The draft is ready, sir. I need Accessibility permission to press send."

    if not confirm_before_send:
        return "Sent."
    return f"Sent '{clean_msg}' to {chat_name} on WhatsApp, sir."


def _send_whatsapp_impl(contact_name: str, message: str) -> str:
    """Open a WhatsApp chat to contact_name (or phone number) with pre-filled message and confirm/send."""
    from jarvis import vocab

    contact_name = vocab.correct_name(contact_name)
    clean_msg = message.strip()
    if not clean_msg:
        return "What message would you like me to send, sir?"

    lookup = contacts.find_contact(contact_name)
    status = lookup["status"]
    matches = lookup["matches"]

    if status == "ambiguous":
        options = " or ".join(m["name"] for m in matches[:3])
        return (
            f"Multiple contacts match '{contact_name}': {options}. "
            f"Ask the user which contact to message."
        )

    phone_digits = ""
    resolved_name = contact_name.strip()
    if status == "ok" and matches:
        best = matches[0]
        resolved_name = best["name"]
        phones = best.get("phones", [])
        if phones:
            country_code = get_config().get("user", {}).get("country_code", "+91")
            phone_digits = contacts.normalize_phone(phones[0], country_code=country_code)

    # Fallback path: no phone number from Contacts -> search inside WhatsApp Desktop UI
    if not phone_digits:
        return _send_whatsapp_via_search(contact_name.strip(), clean_msg)

    url = build_whatsapp_url(phone_digits, clean_msg)
    logger.info("Opening WhatsApp draft for %s (%s)", resolved_name, phone_digits)
    try:
        subprocess.run(["open", url], check=True, timeout=5)
    except Exception as exc:
        logger.error("Failed to open WhatsApp URL: %s", exc)
        return "I was unable to open WhatsApp, sir."

    if not _wait_for_whatsapp_frontmost(max_wait=8.0, extra_wait=1.2):
        return "WhatsApp didn't come to the front, sir, so I didn't send anything."

    confirm_before_send = bool(
        get_config().get("messaging", {}).get("confirm_before_send", True)
    )
    if confirm_before_send:
        question = f"Sending '{clean_msg}' to {resolved_name} on WhatsApp. Shall I send it?"
        if tools.confirm_action(question) != "confirmed":
            return f"Cancelled sending the WhatsApp message to {resolved_name}, sir."

    if not _press_return_system_events():
        return "The draft is ready, sir. I need Accessibility permission to press send."

    if not confirm_before_send:
        return "Sent."
    return f"Sent '{clean_msg}' to {resolved_name} on WhatsApp, sir."



def send_whatsapp(contact_name: str, message: str) -> str:
    """Correct the spoken name, send, and remember the name on success."""
    from jarvis import vocab

    try:
        result = _send_whatsapp_impl(contact_name, message)
    except NotFront:
        return "WhatsApp lost focus, sir, so I stopped before sending anything. Please try again."
    if result.startswith("Sent"):
        vocab.record_use(vocab.correct_name(contact_name))
    return result


if __name__ == "__main__":
    print("Testing jarvis.skills.whatsapp:")
    url = build_whatsapp_url("919876543210", "Hey, I'll be 10 minutes late!")
    print("Sample URL:", url)
    test_c = str(get_config().get("messaging", {}).get("test_contact", "")).strip()
    print("Configured [messaging].test_contact:", repr(test_c))
