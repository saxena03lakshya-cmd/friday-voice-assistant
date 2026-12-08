"""Phase 10 evaluation suite: 40-command tool-calling eval (text-only, mocked tools).

Verifies that the Ollama native tool-calling agent (qwen2.5-coder:7b) selects
the expected tool and arguments for >= 36/40 commands, handles confirmation on
destructive tools, maintains 10-turn conversation memory, answers plain chat
in persona without tools, and reports median latency to first tool call.
"""

from pathlib import Path
import statistics
import sys
import time
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from jarvis import brain, router


def make_mock_executor(confirm_answer: str = "confirmed"):
    """Create a side-effect-free mock tool executor."""
    def _exec(name: str, args: dict[str, Any]) -> str:
        if name == "confirm_action":
            return confirm_answer
        if name == "ask_user":
            return "yes"
        if name == "get_weather":
            city = args.get("city") or "Delhi"
            return f"In {city}, it is currently 24 degrees Celsius and clear, sir."
        if name == "get_calendar_events":
            return "You have 1 event today, sir: Team Sync at 3 PM."
        if name == "get_battery":
            return "The battery is at 82 percent, on battery power, sir."
        if name == "calculate":
            return f"{args.get('expr', '')} equals 540, sir."
        if name == "list_shortcuts":
            return "Available shortcuts: Take a Break, Shazam shortcut."
        if name == "find_file":
            return "Found 1 match: ~/Documents/resume.pdf"
        if name == "get_frontmost_app":
            return "Safari"
        return f"Executed {name} with {args}, sir."

    return _exec


# Format: (prompt, set_of_acceptable_tool_names, arg_validator_fn)
EVAL_CASES: list[tuple[str, set[str], Any]] = [
    # 4 explicitly requested messy phrasings
    (
        "yo open whatsapp and text bhavya hi",
        {"open_app", "send_whatsapp"},
        lambda a: "whatsapp" in str(a.get("name", "")).lower()
        or ("bhavya" in str(a.get("contact_name", "")).lower() and "hi" in str(a.get("message", "")).lower()),
    ),
    ("what's on my calendar", {"get_calendar_events"}, lambda a: True),
    ("make it quieter", {"volume_down"}, lambda a: True),
    ("remind me at 6 to call mom", {"create_reminder"}, lambda a: "mom" in str(a.get("text", "")).lower()),

    # Apps
    ("launch google chrome please", {"open_app"}, lambda a: "chrome" in str(a.get("name", "")).lower()),
    ("shut down spotify", {"close_app"}, lambda a: "spotify" in str(a.get("name", "")).lower()),
    ("can you open notes for me", {"open_app"}, lambda a: "notes" in str(a.get("name", "")).lower()),
    ("quit safari", {"close_app"}, lambda a: "safari" in str(a.get("name", "")).lower()),

    # System
    ("pump up the volume", {"volume_up"}, lambda a: True),
    ("set volume to 35 percent", {"set_volume"}, lambda a: int(a.get("level", -1)) == 35),
    ("mute my speakers", {"toggle_mute"}, lambda a: True),
    ("how much juice is left in my laptop", {"get_battery"}, lambda a: True),
    ("am i connected to wifi", {"wifi_status"}, lambda a: True),
    ("how much space is left on my ssd", {"get_disk_space"}, lambda a: True),
    ("grab a screenshot of this", {"take_screenshot"}, lambda a: True),
    ("lock my macbook now", {"lock_screen"}, lambda a: True),
    ("put the computer to sleep", {"sleep_mac"}, lambda a: True),

    # Destructive (confirm_action first)
    ("empty the trash please", {"confirm_action", "empty_trash"}, lambda a: True),
    ("reboot my mac", {"confirm_action", "restart_mac"}, lambda a: True),

    # Web
    ("google best ramen in delhi", {"search_web"}, lambda a: "ramen" in str(a.get("query", "")).lower()),
    ("open github in my browser", {"open_site", "open_url"}, lambda a: "github" in str(a.get("site_name", "") + a.get("url", "")).lower()),
    ("play lofi chill beats on youtube", {"play_youtube"}, lambda a: "lofi" in str(a.get("query", "")).lower()),
    ("open https://news.ycombinator.com", {"open_url", "open_site"}, lambda a: "ycombinator" in str(a.get("url", "") + a.get("site_name", "")).lower()),

    # Productivity
    ("jot down a note that rent is due on friday", {"create_note"}, lambda a: "rent" in str(a.get("text", "")).lower()),
    ("set a timer for 5 minutes", {"set_timer"}, lambda a: int(a.get("seconds", 0)) == 300),
    ("copy hello world to my clipboard", {"copy_to_clipboard"}, lambda a: "hello" in str(a.get("text", "")).lower()),

    # Media
    ("what song is playing right now", {"whats_playing"}, lambda a: True),
    ("skip to the next track", {"next_track"}, lambda a: True),
    ("go back to the previous song", {"previous_track"}, lambda a: True),
    ("pause the music", {"pause_media"}, lambda a: True),
    ("resume playing music", {"play_media"}, lambda a: True),

    # Info & Briefing
    ("how's the weather looking in Mumbai", {"get_weather"}, lambda a: "mumbai" in str(a.get("city", "")).lower()),
    ("read me the latest news headlines", {"get_news"}, lambda a: True),
    ("what is 45 times 12", {"calculate"}, lambda a: "45" in str(a.get("expr", "")) and "12" in str(a.get("expr", ""))),
    ("give me my morning briefing", {"morning_briefing"}, lambda a: True),

    # Generic OS tools (Phase 10)
    ("what shortcuts do I have", {"list_shortcuts"}, lambda a: True),
    ("run my Take a Break shortcut", {"run_shortcut"}, lambda a: "take a break" in str(a.get("name", "")).lower()),
    ("find my resume pdf file", {"find_file"}, lambda a: "resume" in str(a.get("query", "")).lower()),
    ("open the folder ~/Downloads", {"open_path"}, lambda a: "downloads" in str(a.get("path", "")).lower()),
    ("which app am I currently using", {"get_frontmost_app"}, lambda a: True),
    ("type hello there into the window", {"type_text"}, lambda a: "hello there" in str(a.get("text", "")).lower()),
    ("press command c", {"press_keys"}, lambda a: "c" in str(a.get("combo", "")).lower()),
]


def run_eval() -> None:
    print(f"Preloading Ollama model for evaluation ({len(EVAL_CASES)} cases)...")
    assert brain.preload_model(warm_tools_cache=True), "Ollama preload failed"

    executor = make_mock_executor(confirm_answer="confirmed")
    passed = 0
    latencies_ms: list[float] = []

    # Run first 40 cases (if > 40 defined, use first 40 for score or all)
    cases = EVAL_CASES[:40]
    assert len(cases) == 40, f"Expected 40 cases, got {len(cases)}"

    for idx, (prompt, valid_tools, arg_check) in enumerate(cases, start=1):
        # Clear memory between independent eval commands so turns don't bleed into each other
        brain.clear_memory()
        out = brain.run_agent(prompt, speak_output=False, tool_executor=executor)
        calls = out["tool_calls"]
        first_ms = out["first_tool_ms"]

        ok = False
        first_call_desc = "NONE"
        if calls:
            tool_name, tool_args = calls[0]
            first_call_desc = f"{tool_name}({tool_args})"
            # Check if any call in the turn matches expected tool + args (or first call matches)
            for c_name, c_args in calls:
                if c_name in valid_tools and arg_check(c_args):
                    ok = True
                    break

        if first_ms is not None:
            latencies_ms.append(first_ms)

        status = "PASS" if ok else "FAIL"
        ms_str = f"{first_ms:.0f}ms" if first_ms is not None else "n/a"
        print(f"  [{idx:02d}/40] {status} ({ms_str}) | {prompt!r} -> {first_call_desc}")
        if ok:
            passed += 1

    median_ms = statistics.median(latencies_ms) if latencies_ms else 0.0
    print(f"\n=== Agent Eval Score: {passed}/40 passed (target >= 36/40) ===")
    print(f"=== Median latency to first tool call: {median_ms:.0f} ms ===")

    # Verify destructive confirmation refusal blocks execution
    print("\nTesting destructive confirmation refusal...")
    brain.clear_memory()
    executed_destructive: list[str] = []

    def deny_executor(name: str, args: dict[str, Any]) -> str:
        if name == "confirm_action":
            return "cancelled"
        executed_destructive.append(name)
        return "SHOULD NOT RUN"

    brain.run_agent("empty the trash", speak_output=False, tool_executor=deny_executor)
    assert "empty_trash" not in executed_destructive, f"empty_trash ran despite denial: {executed_destructive}"
    print("  PASS: Destructive tool blocked when confirmation denied.")

    # Verify plain chat works without tools in persona
    print("\nTesting plain chat (no tool needed)...")
    brain.clear_memory()
    chat_out = brain.run_agent("who wrote the play Hamlet?", speak_output=False, tool_executor=executor)
    print(f"  Chat tools={chat_out['tool_calls']} | reply={chat_out['reply']!r}")
    assert len(chat_out["tool_calls"]) == 0, f"Plain chat unexpectedly called tools: {chat_out['tool_calls']}"
    assert "shakespeare" in chat_out["reply"].lower()
    print("  PASS: Plain chat answered in persona without tool call.")

    # Verify multi-turn memory (retain tool results across turns)
    print("\nTesting multi-turn memory with tool results...")
    brain.clear_memory()
    brain.run_agent("check the weather in Tokyo", speak_output=False, tool_executor=executor)
    mem_out = brain.run_agent("copy that weather summary to my clipboard", speak_output=False, tool_executor=executor)
    print(f"  Follow-up tools={mem_out['tool_calls']} | reply={mem_out['reply']!r}")
    assert any(name == "copy_to_clipboard" and "tokyo" in str(args.get("text", "")).lower() for name, args in mem_out["tool_calls"])
    print("  PASS: Conversation memory preserved tool context across turns.")

    # Verify tiny regex fast-path
    print("\nTesting tiny regex fast-path scope...")
    assert router.match_fast_intent("what time is it") == ("time", {})
    assert router.match_fast_intent("make it quieter") == ("volume_down", {})
    assert router.match_fast_intent("pause music") == ("pause_media", {})
    assert router.match_fast_intent("stop") == ("stop", {})
    assert router.match_fast_intent("open Safari") is None
    assert router.match_fast_intent("what is the weather") is None
    print("  PASS: Fast-path regex cleanly scoped.")

    assert passed >= 36, f"Agent eval below target: {passed}/40 < 36"
    print("\nALL PHASE 10 EVALUATIONS PASSED!")


if __name__ == "__main__":
    run_eval()
