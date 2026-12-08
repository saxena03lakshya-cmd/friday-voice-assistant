"""iMessage skill for FRIDAY (mini-jarvis package).

Resolves contacts via contacts.py, speaks back the exact message for confirmation
when confirm_before_send = true, and sends via macOS Messages AppleScript.
"""

import subprocess

from jarvis.config import get_config, get_logger
from jarvis.skills import contacts, tools

logger = get_logger("skills.imessage")


def _send_via_messages_applescript(phone_e164: str, message: str) -> bool:
    """Send an iMessage via Apple Messages AppleScript."""
    escaped_msg = message.replace("\\", "\\\\").replace('"', '\\"')
    escaped_phone = phone_e164.replace("\\", "\\\\").replace('"', '\\"')

    primary_script = f'''
    tell application "Messages"
        set targetService to 1st account whose service type = iMessage
        set targetBuddy to participant "{escaped_phone}" of targetService
        send "{escaped_msg}" to targetBuddy
    end tell
    '''
    fallback_script = f'''
    tell application "Messages"
        set targetService to 1st service whose service type = iMessage
        set targetBuddy to buddy "{escaped_phone}" of targetService
        send "{escaped_msg}" to targetBuddy
    end tell
    '''

    for script in (primary_script, fallback_script):
        try:
            subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                check=True,
                timeout=8,
            )
            return True
        except Exception as exc:
            logger.debug("Messages AppleScript attempt failed: %s", exc)
    return False


def _send_imessage_impl(contact_name: str, message: str) -> str:
    """Resolve contact and send an iMessage after confirmation."""
    from jarvis import vocab

    contact_name = vocab.correct_name(contact_name)
    clean_msg = message.strip()
    if not clean_msg:
        return "What message would you like me to send, sir?"

    lookup = contacts.find_contact(contact_name)
    status = lookup["status"]
    matches = lookup["matches"]

    if status == "not_found":
        return f"I could not find {contact_name} in your contacts, sir."

    if status == "ambiguous":
        options = " or ".join(m["name"] for m in matches[:3])
        return (
            f"Multiple contacts match '{contact_name}': {options}. "
            f"Ask the user which contact to message."
        )

    best = matches[0]
    resolved_name = best["name"]
    raw_phone = best["phones"][0]
    country_code = get_config().get("user", {}).get("country_code", "+91")
    digits = contacts.normalize_phone(raw_phone, country_code=country_code)
    if not digits:
        return f"{resolved_name} does not have a valid phone number, sir."
    phone_e164 = f"+{digits}"

    confirm_before_send = bool(
        get_config().get("messaging", {}).get("confirm_before_send", True)
    )
    if confirm_before_send:
        question = f"Sending '{clean_msg}' to {resolved_name} on iMessage. Shall I send it?"
        if tools.confirm_action(question) != "confirmed":
            return f"Cancelled sending the iMessage to {resolved_name}, sir."

    logger.info("Sending iMessage to %s (%s)", resolved_name, phone_e164)
    if not _send_via_messages_applescript(phone_e164, clean_msg):
        return f"I was unable to send the iMessage to {resolved_name}, sir."

    if not confirm_before_send:
        return "Sent."
    return f"Sent '{clean_msg}' to {resolved_name} on iMessage, sir."



def send_imessage(contact_name: str, message: str) -> str:
    """Correct the spoken name, send, and remember the name on success."""
    from jarvis import vocab

    result = _send_imessage_impl(contact_name, message)
    if result.startswith("Sent"):
        vocab.record_use(vocab.correct_name(contact_name))
    return result


if __name__ == "__main__":
    print("Testing jarvis.skills.imessage:")
    print("Module loaded cleanly. Lookup test:", contacts.find_contact_tool("Nonexistent Person"))
