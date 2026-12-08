"""Phase 11 test suite for contacts, WhatsApp, and iMessage skills + LLM composition."""

import json
from pathlib import Path
import sys
import time
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from jarvis import brain, config, stt
from jarvis.skills import contacts, imessage, tools, whatsapp


def test_contacts_and_stt_hints() -> None:
    print("1. Testing contacts fuzzy matching, normalization, and 24h cache...")
    sample = [
        {"name": "Bhavya Sharma", "phones": ["98765 43210"]},
        {"name": "Bhavya Jain", "phones": ["09811122233"]},
        {"name": "Priya Verma", "phones": ["+91 99887 76655"]},
        {"name": "Siddharth Rao", "phones": ["+1 415 555 0100"]},
    ]

    assert contacts.normalize_phone("98765 43210", "+91") == "919876543210"
    assert contacts.normalize_phone("09811122233", "+91") == "919811122233"
    assert contacts.normalize_phone("+91 99887 76655", "+91") == "919988776655"
    assert contacts.normalize_phone("+1 415 555 0100", "+91") == "14155550100"

    res_amb = contacts.find_contact("Bavya", sample)
    assert res_amb["status"] == "ambiguous"
    amb_names = [m["name"] for m in res_amb["matches"]]
    assert "Bhavya Sharma" in amb_names and "Bhavya Jain" in amb_names

    res_exact = contacts.find_contact("Bhavya Jain", sample)
    assert res_exact["status"] == "ok" and res_exact["matches"][0]["name"] == "Bhavya Jain"

    res_phon = contacts.find_contact("Sidhart", sample)
    assert res_phon["status"] == "ok" and res_phon["matches"][0]["name"] == "Siddharth Rao"

    res_none = contacts.find_contact("Zorgon McFake", sample)
    assert res_none["status"] == "not_found"

    # Verify cache format compatibility with stt.build_whisper_prompt()
    cache_existed = contacts.CONTACTS_CACHE_PATH.exists()
    orig_cache_text = contacts.CONTACTS_CACHE_PATH.read_text(encoding="utf-8") if cache_existed else None
    try:
        contacts.save_contacts_cache(sample)
        ts, loaded = contacts.load_cached_contacts()
        assert ts > 0 and len(loaded) == 4
        prompt = stt.build_whisper_prompt()
        assert "Bhavya" in prompt and "Priya" in prompt and "Siddharth" in prompt
        print(f"   STT prompt with contacts: {prompt!r}")
    finally:
        if cache_existed and orig_cache_text is not None:
            contacts.CONTACTS_CACHE_PATH.write_text(orig_cache_text, encoding="utf-8")
        elif not cache_existed and contacts.CONTACTS_CACHE_PATH.exists():
            contacts.CONTACTS_CACHE_PATH.unlink()

    print("   PASS: Contacts and STT hint integration verified.")


def test_whatsapp_flow() -> None:
    print("\n2. Testing WhatsApp flow (URL, frontmost wait, confirm, keystroke, Accessibility fallback)...")
    sample = [
        {"name": "Bhavya Sharma", "phones": ["9876543210"]},
        {"name": "Bhavya Jain", "phones": ["9811122233"]},
    ]
    orig_find = contacts.find_contact
    orig_run = whatsapp.subprocess.run
    orig_wait = whatsapp._wait_for_whatsapp_frontmost
    orig_press = whatsapp._press_return_system_events
    orig_confirm = tools.confirm_action
    cfg = config.get_config()
    orig_confirm_cfg = cfg["messaging"]["confirm_before_send"]

    opened_urls: list[str] = []
    confirmed_prompts: list[str] = []
    sent_returns: list[bool] = []

    try:
        contacts.find_contact = lambda q: orig_find(q, sample)  # type: ignore
        whatsapp._wait_for_whatsapp_frontmost = lambda max_wait=8.0, extra_wait=1.2: None  # type: ignore

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            if cmd and cmd[0] == "open":
                opened_urls.append(cmd[1])
            return None

        whatsapp.subprocess.run = fake_run  # type: ignore

        # Case A: Ambiguous
        out_amb = whatsapp.send_whatsapp("Bhavya", "hi")
        assert "Bhavya Sharma" in out_amb and "Bhavya Jain" in out_amb

        # Case B: Confirmed send
        cfg["messaging"]["confirm_before_send"] = True
        tools.confirm_action = lambda q: (confirmed_prompts.append(q), "confirmed")[1]  # type: ignore
        whatsapp._press_return_system_events = lambda: (sent_returns.append(True), True)[1]  # type: ignore
        out_ok = whatsapp.send_whatsapp("Bhavya Sharma", "hi")
        assert opened_urls[-1] == "whatsapp://send?phone=919876543210&text=hi"
        assert "Sending 'hi' to Bhavya Sharma on WhatsApp. Shall I send it?" == confirmed_prompts[-1]
        assert len(sent_returns) == 1
        assert "Sent 'hi' to Bhavya Sharma" in out_ok

        # Case C: Cancelled send
        tools.confirm_action = lambda q: "cancelled"  # type: ignore
        out_cancel = whatsapp.send_whatsapp("Bhavya Sharma", "hi")
        assert len(sent_returns) == 1  # unchanged
        assert "Cancelled" in out_cancel

        # Case D: Accessibility missing
        tools.confirm_action = lambda q: "confirmed"  # type: ignore
        whatsapp._press_return_system_events = lambda: False  # type: ignore
        out_acc = whatsapp.send_whatsapp("Bhavya Sharma", "hi")
        assert out_acc == "The draft is ready, sir. I need Accessibility permission to press send."

        # Case E: confirm_before_send = false -> immediate "Sent."
        cfg["messaging"]["confirm_before_send"] = False
        whatsapp._press_return_system_events = lambda: True  # type: ignore
        out_fast = whatsapp.send_whatsapp("Bhavya Sharma", "hi")
        assert out_fast == "Sent."
        print("   PASS: WhatsApp flows verified.")
    finally:
        contacts.find_contact = orig_find
        whatsapp.subprocess.run = orig_run
        whatsapp._wait_for_whatsapp_frontmost = orig_wait
        whatsapp._press_return_system_events = orig_press
        tools.confirm_action = orig_confirm
        cfg["messaging"]["confirm_before_send"] = orig_confirm_cfg


def test_imessage_flow() -> None:
    print("\n3. Testing iMessage confirmation and AppleScript dispatch...")
    sample = [{"name": "Priya Verma", "phones": ["9988776655"]}]
    orig_find = contacts.find_contact
    orig_send_as = imessage._send_via_messages_applescript
    orig_confirm = tools.confirm_action
    cfg = config.get_config()
    orig_confirm_cfg = cfg["messaging"]["confirm_before_send"]

    sent_calls: list[tuple[str, str]] = []
    prompts: list[str] = []

    try:
        contacts.find_contact = lambda q: orig_find(q, sample)  # type: ignore
        imessage._send_via_messages_applescript = lambda p, m: (sent_calls.append((p, m)), True)[1]  # type: ignore

        cfg["messaging"]["confirm_before_send"] = True
        tools.confirm_action = lambda q: (prompts.append(q), "confirmed")[1]  # type: ignore
        out_ok = imessage.send_imessage("Priya", "Hello Priya")
        assert prompts[-1] == "Sending 'Hello Priya' to Priya Verma on iMessage. Shall I send it?"
        assert sent_calls[-1] == ("+919988776655", "Hello Priya")
        assert "Sent 'Hello Priya' to Priya Verma on iMessage" in out_ok

        tools.confirm_action = lambda q: "cancelled"  # type: ignore
        out_cancel = imessage.send_imessage("Priya", "Cancel test")
        assert len(sent_calls) == 1
        assert "Cancelled" in out_cancel

        cfg["messaging"]["confirm_before_send"] = False
        out_fast = imessage.send_imessage("Priya", "Quick ping")
        assert out_fast == "Sent."
        assert sent_calls[-1] == ("+919988776655", "Quick ping")
        print("   PASS: iMessage flows verified.")
    finally:
        contacts.find_contact = orig_find
        imessage._send_via_messages_applescript = orig_send_as
        tools.confirm_action = orig_confirm
        cfg["messaging"]["confirm_before_send"] = orig_confirm_cfg


def test_llm_message_composition() -> None:
    print("\n4. Testing LLM message composition and tool dispatch via qwen2.5-coder:7b...")
    captured: list[tuple[str, dict[str, Any]]] = []

    def mock_exec(name: str, args: dict[str, Any]) -> str:
        captured.append((name, args))
        return f"Sent '{args.get('message', '')}' to {args.get('contact_name', '')}, sir."

    brain.clear_memory()
    out1 = brain.run_agent(
        "tell Bhavya on WhatsApp I'll be 10 minutes late",
        speak_output=False,
        tool_executor=mock_exec,
    )
    print("   WhatsApp LLM call:", out1["tool_calls"])
    assert any(
        n == "send_whatsapp"
        and "bhavya" in str(a.get("contact_name", "")).lower()
        and "10 minutes late" in str(a.get("message", "")).lower()
        for n, a in out1["tool_calls"]
    )

    brain.clear_memory()
    out2 = brain.run_agent(
        "send an imessage to Priya saying happy birthday",
        speak_output=False,
        tool_executor=mock_exec,
    )
    print("   iMessage LLM call:", out2["tool_calls"])
    assert any(
        n == "send_imessage"
        and "priya" in str(a.get("contact_name", "")).lower()
        and "birthday" in str(a.get("message", "")).lower()
        for n, a in out2["tool_calls"]
    )
    print("   PASS: LLM message composition & tool selection verified.")


def test_whatsapp_search_fallback_and_spoken_phone() -> None:
    print("\n5. Testing Phase 11b: WhatsApp search fallback & spoken phone numbers...")
    orig_find = contacts.find_contact
    orig_run = whatsapp.subprocess.run
    orig_wait = whatsapp._wait_for_whatsapp_frontmost
    orig_sleep = whatsapp.time.sleep
    orig_get_chat = whatsapp._get_opened_chat_name
    orig_confirm = tools.confirm_action
    cfg = config.get_config()
    orig_confirm_cfg = cfg["messaging"]["confirm_before_send"]

    events: list[tuple[str, Any]] = []
    sleeps: list[float] = []
    confirmed_prompts: list[str] = []

    try:
        # Empty contacts list simulates Mac Contacts having no saved contacts
        contacts.find_contact = lambda q: orig_find(q, [])  # type: ignore
        whatsapp._wait_for_whatsapp_frontmost = lambda max_wait=8.0, extra_wait=1.2: None  # type: ignore
        whatsapp.time.sleep = lambda s: sleeps.append(s)  # type: ignore
        whatsapp._get_opened_chat_name = lambda fallback_name: "Bhavya Sharma"  # type: ignore

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            if cmd and cmd[0] == "open":
                events.append(("open", cmd[1:]))
            elif cmd and cmd[0] == "pbcopy":
                events.append(("pbcopy", kwargs.get("input", b"").decode("utf-8")))
            elif cmd and cmd[0] == "osascript":
                events.append(("osascript", cmd[-1]))
            return None

        whatsapp.subprocess.run = fake_run  # type: ignore
        cfg["messaging"]["confirm_before_send"] = True

        # Case A: Spoken phone number ("9812345678") with empty Contacts -> opens whatsapp://send
        tools.confirm_action = lambda q: (confirmed_prompts.append(q), "confirmed")[1]  # type: ignore
        out_phone = whatsapp.send_whatsapp("9812345678", "hi")
        assert ("open", ["whatsapp://send?phone=919812345678&text=hi"]) in events
        assert "Sent 'hi' to 9812345678" in out_phone

        # Case B: Spoken digit words ("nine eight one two three four five six seven eight")
        events.clear()
        out_words = whatsapp.send_whatsapp("nine eight one two three four five six seven eight", "hi")
        assert ("open", ["whatsapp://send?phone=919812345678&text=hi"]) in events
        assert "Sent 'hi'" in out_words

        # Case C: Unknown contact in Contacts -> UI search fallback (ASCII message, confirmed)
        events.clear()
        sleeps.clear()
        confirmed_prompts.clear()
        out_search = whatsapp.send_whatsapp("Bhavya", "hi there")
        assert ("open", ["-a", "WhatsApp"]) in events
        assert any("keystroke \"f\" using {command down}" in val for kind, val in events if kind == "osascript")
        assert any("keystroke \"Bhavya\"" in val for kind, val in events if kind == "osascript")
        assert 1.5 in sleeps
        assert any("key code 125" in val for kind, val in events if kind == "osascript")  # Down
        assert any("key code 36" in val for kind, val in events if kind == "osascript")   # Return
        assert any("keystroke \"hi there\"" in val for kind, val in events if kind == "osascript")
        assert confirmed_prompts[-1] == "I found Bhavya Sharma. Sending 'hi there' to Bhavya Sharma on WhatsApp. Shall I send it?"
        assert ("osascript", 'tell application "System Events" to keystroke return') == events[-1]
        assert "Sent 'hi there' to Bhavya Sharma" in out_search

        # Case D: Non-ASCII message uses pbcopy + Cmd+V and user can reject wrong chat ("no")
        events.clear()
        confirmed_prompts.clear()
        tools.confirm_action = lambda q: (confirmed_prompts.append(q), "cancelled")[1]  # type: ignore
        out_nonascii = whatsapp.send_whatsapp("Bhavya", "Namaste 🙏")
        assert ("pbcopy", "Namaste 🙏") in events
        assert any("keystroke \"v\" using {command down}" in val for kind, val in events if kind == "osascript")
        assert confirmed_prompts[-1].startswith("I found Bhavya Sharma.")
        assert ("osascript", 'tell application "System Events" to keystroke return') not in events
        assert "Cancelled" in out_nonascii

        print("   PASS: Search fallback, non-ASCII paste, chat-name prompt, and spoken phone verified.")
    finally:
        contacts.find_contact = orig_find
        whatsapp.subprocess.run = orig_run
        whatsapp._wait_for_whatsapp_frontmost = orig_wait
        whatsapp.time.sleep = orig_sleep
        whatsapp._get_opened_chat_name = orig_get_chat
        tools.confirm_action = orig_confirm
        cfg["messaging"]["confirm_before_send"] = orig_confirm_cfg


if __name__ == "__main__":
    test_contacts_and_stt_hints()
    test_whatsapp_flow()
    test_imessage_flow()
    test_llm_message_composition()
    test_whatsapp_search_fallback_and_spoken_phone()
    print("\nALL PHASE 11 MESSAGING TESTS PASSED!")
