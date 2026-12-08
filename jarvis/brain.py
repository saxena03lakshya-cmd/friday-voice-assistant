"""Agent brain module for FRIDAY (mini-jarvis package).

Implements an Ollama native tool-calling agent (/api/chat with tools=[...])
using qwen2.5-coder:7b:
- Exposes all macOS skills + generic OS tools with JSON schemas
- Loops up to 6 tool calls per turn, feeding results back to the model
- Enforces confirmation tool before destructive or outward-facing actions
- Preloads model at startup (keep_alive: "60m", empty prompt)
- Speaks immediate acknowledgement ("On it, sir.") when invoking tools
- Retains last 10 conversation turns including tool calls and results
"""

from collections.abc import Callable
from datetime import datetime
import json
import re
import subprocess
import time
from typing import Any

import requests

from jarvis.config import PROJECT_ROOT, get_config, get_logger
from jarvis import greeting, voice
from jarvis.skills import apps, contacts, controls, imessage, info, media, productivity, system, tools, web, whatsapp

logger = get_logger("brain")

# Conversation memory: list of turns (each turn is a list of Ollama message dicts)
_memory_turns: list[list[dict[str, Any]]] = []
_last_interaction_time: float = 0.0
MEMORY_MAX_TURNS: int = 10
MEMORY_IDLE_TIMEOUT: float = 600.0  # 10 minutes
MAX_TOOL_CALLS: int = 6

DESTRUCTIVE_TOOLS = {"empty_trash", "shutdown_mac", "restart_mac"}
NUM_CTX = 8192  # fixed: changing num_ctx at runtime forces a model reload

# Tools whose returned string is already a spoken sentence -> speak it and end the turn (no 2nd LLM round)
SELF_SPOKEN_TOOLS = {
    "open_app", "close_app", "set_volume", "volume_up", "volume_down", "toggle_mute", "lock_screen", "sleep_mac",
    "take_screenshot", "empty_trash", "shutdown_mac", "restart_mac", "search_web", "open_site", "play_youtube",
    "create_reminder", "create_note", "set_timer", "copy_to_clipboard", "play_media", "pause_media", "next_track",
    "previous_track", "run_shortcut", "open_path", "open_url", "type_text", "press_keys", "send_whatsapp",
    "send_imessage", "get_time", "get_date", "get_weather", "get_battery", "wifi_status", "get_disk_space",
    "whats_playing", "calculate", "get_news", "get_calendar_events", "morning_briefing", "play_song", "wifi", "bluetooth", "dark_mode", "brightness", "set_alarm",
}
SLOW_TOOLS = {"get_weather", "get_news", "get_calendar_events", "morning_briefing", "find_file", "run_shortcut", "list_shortcuts"}
_MULTI_STEP_RE = re.compile(r"\b(?:and then|then|after that|and also|also|and)\b", re.I)

_current_prompt = ""  # the user's words this turn (fallback when a tool call omits its text)

# Per-turn timing (filled by main/router/agent, logged by main as one TIMING line)
_timing: dict[str, Any] = {}


def turn_begin(**fields: Any) -> None:
    _timing.clear()
    _timing.update(fields)
    _timing["t0"] = time.perf_counter()


def mark_route(route: str) -> None:
    _timing["route"] = route


def mark_tool_done() -> None:
    _timing.setdefault("tool_done", time.perf_counter())


def timing() -> dict[str, Any]:
    return _timing


def _tool_schema(
    name: str,
    description: str,
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    """Construct an Ollama/OpenAI-style function tool schema."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties or {},
                "required": required or [],
            },
        },
    }


TOOLS_SCHEMA: list[dict[str, Any]] = [
    # Apps
    _tool_schema(
        "open_app",
        "Open or launch a macOS application by name (e.g. Safari, WhatsApp, Chrome, Spotify, Notes, Calendar).",
        {"name": {"type": "string", "description": "Application name to open"}},
        ["name"],
    ),
    _tool_schema(
        "close_app",
        "Quit or close a running macOS application by name.",
        {"name": {"type": "string", "description": "Application name to close"}},
        ["name"],
    ),
    # System
    _tool_schema(
        "set_volume",
        "Set system output volume to a percentage between 0 and 100.",
        {"level": {"type": "integer", "description": "Volume percentage 0-100"}},
        ["level"],
    ),
    _tool_schema("volume_up", "Increase system speaker volume by 10%."),
    _tool_schema("volume_down", "Decrease system speaker volume by 10% (make it quieter/softer)."),
    _tool_schema("toggle_mute", "Mute or unmute system audio."),
    _tool_schema("get_battery", "Check Mac battery percentage and charging status."),
    _tool_schema("lock_screen", "Lock the Mac display immediately."),
    _tool_schema("sleep_mac", "Put the Mac to sleep."),
    _tool_schema("wifi_status", "Check current Wi-Fi network connection status."),
    _tool_schema("get_disk_space", "Check available free disk space on the Mac."),
    _tool_schema("take_screenshot", "Take a screenshot of the screen and save it to Desktop."),
    _tool_schema(
        "empty_trash",
        "Empty the macOS Trash. Destructive: MUST call confirm_action first.",
        {"confirmed": {"type": "boolean", "description": "True only after confirm_action returned confirmed"}},
    ),
    _tool_schema(
        "shutdown_mac",
        "Shut down the Mac. Destructive: MUST call confirm_action first.",
        {"confirmed": {"type": "boolean", "description": "True only after confirm_action returned confirmed"}},
    ),
    _tool_schema(
        "restart_mac",
        "Restart the Mac. Destructive: MUST call confirm_action first.",
        {"confirmed": {"type": "boolean", "description": "True only after confirm_action returned confirmed"}},
    ),
    # Web
    _tool_schema(
        "search_web",
        "Open a Google search. ONLY use when user explicitly says 'search', 'google', or 'look up online'. NEVER use for general trivia or Q&A.",
        {"query": {"type": "string", "description": "Search query string"},
         "browser": {"type": "string", "description": "Optional browser named by the user: chrome, safari, firefox, brave, arc"}},
        ["query"],
    ),
    _tool_schema(
        "open_site",
        "Open a known website (youtube, gmail, github, reddit, wikipedia, google) or domain.",
        {"site_name": {"type": "string", "description": "Website name like youtube or github"}},
        ["site_name"],
    ),
    _tool_schema(
        "play_youtube",
        "Search and open a video or song query on YouTube.",
        {"query": {"type": "string", "description": "Video or music query"}},
        ["query"],
    ),
    # Productivity
    _tool_schema(
        "create_reminder",
        "Create a reminder in Apple Reminders (include task text and any time mentioned).",
        {"text": {"type": "string", "description": "Reminder title/content"}},
        ["text"],
    ),
    _tool_schema(
        "create_note",
        "Create a note in Apple Notes.",
        {"text": {"type": "string", "description": "Body content of the note"}},
        ["text"],
    ),
    _tool_schema(
        "get_calendar_events",
        "Read today's events and schedule from Apple Calendar.",
    ),
    _tool_schema(
        "set_timer",
        "Set a countdown timer for a duration in seconds (convert minutes to seconds, e.g. 5 min = 300).",
        {
            "seconds": {"type": "integer", "description": "Duration in seconds"},
            "label": {"type": "string", "description": "Optional label for the timer"},
        },
        ["seconds"],
    ),
    _tool_schema(
        "copy_to_clipboard",
        "Copy text onto the macOS clipboard.",
        {"text": {"type": "string", "description": "Text to copy"}},
        ["text"],
    ),
    # Media
    _tool_schema("play_media", "Play or resume music in Spotify or Apple Music."),
    _tool_schema(
        "play_song",
        "Play a specific song, artist, album or playlist (Apple Music). Use for any 'play <something>' request that is not YouTube.",
        {"query": {"type": "string", "description": "Song / artist / album / playlist, e.g. 'Kesariya by Arijit Singh'"}},
        ["query"],
    ),
    _tool_schema("pause_media", "Pause music playback."),
    _tool_schema("next_track", "Skip to the next music track."),
    _tool_schema("previous_track", "Go back to the previous music track."),
    _tool_schema("whats_playing", "Check what song and artist are currently playing."),
    # Info & Briefing
    _tool_schema("get_time", "Get the current local time."),
    _tool_schema("get_date", "Get today's date."),
    _tool_schema(
        "get_weather",
        "Get current weather and temperature for the user's city or a specified city. Use for ANY question about weather, temperature, rain, heat, cold, or what it is like outside.",
        {"city": {"type": "string", "description": "Optional city name"}},
    ),
    _tool_schema("get_news", "Get the top 5 latest news headlines."),
    _tool_schema(
        "calculate",
        "Evaluate an arithmetic mathematical expression (e.g. '45 * 12').",
        {"expr": {"type": "string", "description": "Math expression"}},
        ["expr"],
    ),
    _tool_schema(
        "morning_briefing",
        "Deliver the full daily briefing: weather, today's calendar, and top 3 news headlines.",
    ),
    # Generic macOS tools (Phase 10)
    _tool_schema(
        "run_shortcut",
        "Run a macOS Shortcut by name via the Shortcuts app.",
        {"name": {"type": "string", "description": "Shortcut name"}},
        ["name"],
    ),
    _tool_schema("list_shortcuts", "List all available macOS Shortcuts."),
    _tool_schema(
        "find_file",
        "Search local files on the Mac by filename using Spotlight (mdfind).",
        {"query": {"type": "string", "description": "Filename or keyword to search"}},
        ["query"],
    ),
    _tool_schema(
        "open_path",
        "Open a local file or folder path on the Mac.",
        {"path": {"type": "string", "description": "File or folder path"}},
        ["path"],
    ),
    _tool_schema(
        "open_url",
        "Open a specific HTTP/HTTPS URL in the browser.",
        {"url": {"type": "string", "description": "URL to open"}},
        ["url"],
    ),
    _tool_schema(
        "type_text",
        "Type text into the currently active frontmost application window.",
        {"text": {"type": "string", "description": "Text to type"}},
        ["text"],
    ),
    _tool_schema(
        "press_keys",
        "Press a key or keyboard shortcut in the frontmost app (e.g. 'command+c', 'command+v', 'return').",
        {"combo": {"type": "string", "description": "Key combination like 'command+c' or 'return'"}},
        ["combo"],
    ),
    _tool_schema("get_frontmost_app", "Get the name of the currently active frontmost macOS application."),
    _tool_schema(
        "ask_user",
        "Ask the user a clarifying question aloud and return their spoken answer.",
        {"question": {"type": "string", "description": "Question to ask the user"}},
        ["question"],
    ),
    _tool_schema(
        "confirm_action",
        "Ask the user explicit yes/no confirmation before destructive actions (shutdown, restart, empty trash, delete).",
        {"question": {"type": "string", "description": "Confirmation question like 'Shall I proceed, sir?'"}},
        ["question"],
    ),
    _tool_schema("wifi", "Turn Wi-Fi on or off.", {"on": {"type": "boolean"}}, ["on"]),
    _tool_schema("bluetooth", "Turn Bluetooth on or off.", {"on": {"type": "boolean"}}, ["on"]),
    _tool_schema("dark_mode", "Switch Dark Mode: 'on', 'off' or 'toggle'.", {"mode": {"type": "string"}}, ["mode"]),
    _tool_schema("brightness", "Change screen brightness: direction 'up', 'down' or 'max'.", {"direction": {"type": "string"}}, ["direction"]),
    _tool_schema(
        "set_alarm",
        "Set an alarm at a time ('7 am', '6:30 pm', 'in 20 minutes'). FRIDAY rings and speaks at that time.",
        {"when": {"type": "string"}, "label": {"type": "string", "description": "Optional reason"}},
        ["when"],
    ),
    # Messaging & Contacts (Phase 11)
    _tool_schema(
        "find_contact",
        "Look up a contact's name and normalized phone number from macOS Contacts.",
        {"spoken_name": {"type": "string", "description": "Contact name to search for"}},
        ["spoken_name"],
    ),
    _tool_schema(
        "send_whatsapp",
        "Send a WhatsApp message to a contact. Resolves contact, composes/opens draft, and automatically handles confirmation before sending.",
        {
            "contact_name": {"type": "string", "description": "Recipient name or phone number"},
            "message": {"type": "string", "description": "Exact message text to send"},
        },
        ["contact_name", "message"],
    ),
    _tool_schema(
        "send_imessage",
        "Send an iMessage via Apple Messages to a contact. Resolves contact and automatically handles confirmation before sending.",
        {
            "contact_name": {"type": "string", "description": "Recipient name or phone number"},
            "message": {"type": "string", "description": "Exact message text to send"},
        },
        ["contact_name", "message"],
    ),
]

TOOL_NAMES: set[str] = {t["function"]["name"] for t in TOOLS_SCHEMA}


def get_tools_schema() -> list[dict[str, Any]]:
    """Return the list of tool JSON schemas."""
    return TOOLS_SCHEMA


def _check_memory_expiry() -> None:
    """Clear memory if idle for longer than 10 minutes."""
    global _memory_turns, _last_interaction_time
    now = time.time()
    if _last_interaction_time > 0 and (now - _last_interaction_time) > MEMORY_IDLE_TIMEOUT:
        logger.info("Memory expired after 10 minutes of inactivity. Clearing conversation history.")
        _memory_turns.clear()


def add_turn_messages(turn_messages: list[dict[str, Any]]) -> None:
    """Store one complete conversation turn (user, optional tool calls/results, assistant reply)."""
    global _last_interaction_time
    _check_memory_expiry()
    if not turn_messages:
        return
    _memory_turns.append(turn_messages)
    _last_interaction_time = time.time()

    if len(_memory_turns) > MEMORY_MAX_TURNS:
        del _memory_turns[:-MEMORY_MAX_TURNS]


def clear_memory() -> None:
    """Reset the short-term conversation memory."""
    global _memory_turns, _last_interaction_time
    _memory_turns.clear()
    _last_interaction_time = 0.0


def get_memory() -> list[dict[str, Any]]:
    """Return flattened messages from the last 10 turns (including tool results)."""
    _check_memory_expiry()
    flat: list[dict[str, Any]] = []
    for turn in _memory_turns:
        flat.extend(turn)
    return flat


def build_system_prompt() -> str:
    """Construct a KV-cache-friendly FRIDAY system prompt."""
    cfg = get_config()
    user_name = cfg.get("user", {}).get("name", "sir")
    today_str = datetime.now().strftime("%A, %B %d, %Y")

    return (
        f"You are FRIDAY, a calm, witty, and loyal AI assistant running directly on {user_name}'s Mac. "
        f"{user_name} is your creator and master: you serve him alone, you know him personally, and you address him as "
        f"'sir', 'boss' or '{user_name}'. The person speaking to you is always {user_name}; if asked who he is, who you are talking to, or who your master is, answer that it is {user_name}. Never say you do not know who he is. "
        f"Today's date is {today_str}. "
        f"You have real local macOS tools available to control apps, system settings, calendar, notes, "
        f"reminders, timers, media, weather, news, shortcuts, Spotlight file search, UI typing/keys, contacts, WhatsApp, iMessage, and the web. "
        f"When the user asks to perform an action or look up local/personal/live info (calendar, battery, weather, files, apps, shortcuts, volume, reminders, notes, timers, messages), "
        f"ALWAYS call the appropriate tool instead of saying you lack access or real-time information. "
        f"When the user describes a message to send (e.g. 'tell Bhavya I'll be 10 minutes late'), compose clean natural message text (e.g. 'Hey, I\\'ll be 10 minutes late!') and pass it directly to send_whatsapp (if WhatsApp/chat mentioned or default text) or send_imessage (if iMessage/Messages specified). "
        f"Note: send_whatsapp and send_imessage handle contact disambiguation and user confirmation internally — call them directly without calling confirm_action first. "
        f"NEVER claim you did something (played, set, sent, turned on, opened) unless a tool actually did it in this turn. "
        f"If no tool can do an action, say in one short sentence that you can't do that yet. "
        f"For 'play <song/artist/playlist>' call play_song. "
        f"Use search_web ONLY when the user explicitly asks to search or google something in the browser. "
        f"For general knowledge, trivia, greetings, jokes, or casual chat (e.g. 'who wrote Hamlet', 'how are you'), "
        f"answer directly from your own knowledge in 1 to 2 spoken sentences with NO tool calls. "
        f"For destructive actions (empty_trash, shutdown_mac, restart_mac, deleting files), "
        f"ALWAYS call confirm_action first before executing the action. "
        f"The message text must contain only what the user wants said: never put the recipient's name or the word Friday into it "
        f"(for 'text Bhavya hi' the recipient is Bhavya and the message is 'Hi'). "
        f"Rules for spoken final replies: "
        f"1. Actions: one short sentence. Answers: at most 2 short sentences, keeping concrete numbers or names returned by tools. "
        f"2. Never end with offers like 'How can I assist you further?' or 'Anything else?'. "
        f"3. Never use markdown, bullet points, numbered lists, emojis, asterisks, or code blocks."
        + _about_me(user_name)
    )


def _about_me(user_name: str) -> str:
    """Personal facts from about_me.md (Lakshya edits it to teach FRIDAY about his life)."""
    try:
        text = (PROJECT_ROOT / "about_me.md").read_text(encoding="utf-8")
    except Exception:
        return ""
    lines = [ln.strip("-* ").strip() for ln in text.splitlines()]
    facts = [ln for ln in lines if ln and not ln.startswith("#")]
    if not facts:
        return ""
    return f" Facts {user_name} has told you about himself (use them naturally): " + " ".join(facts)[:1800]


def _log_miss(prompt: str, reply: str) -> None:
    """Commands FRIDAY could not do -> logs/misses.txt, the to-do list for new skills."""
    if re.search(r"can't do that|cannot do that|can not do that|don't have (a|the) (tool|ability)|unable to", reply, re.I):
        try:
            with open(PROJECT_ROOT / "logs" / "misses.txt", "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M}\t{prompt}\t{reply}\n")
        except Exception:
            pass


def ensure_ollama(url: str = "http://localhost:11434") -> bool:
    """Check if Ollama is running; attempt to start with 'ollama serve' if not."""
    try:
        r = requests.get(f"{url}/api/tags", timeout=2.0)
        if r.status_code == 200:
            return True
    except Exception:
        pass

    logger.warning("Ollama not responding. Attempting to start with 'ollama serve'...")
    try:
        subprocess.Popen(
            ["ollama", "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(2.5)
        r = requests.get(f"{url}/api/tags", timeout=3.0)
        if r.status_code == 200:
            logger.info("Ollama started successfully.")
            return True
    except Exception as exc:
        logger.error("Failed to start Ollama: %s", exc)

    return False


def preload_model(warm_tools_cache: bool = True) -> bool:
    """Preload the configured LLM into Ollama RAM (keep_alive: '60m', empty prompt)."""
    cfg = get_config()
    llm_cfg = cfg.get("llm", {})
    url = llm_cfg.get("url", "http://localhost:11434")
    model = llm_cfg.get("model", "qwen2.5-coder:7b")
    keep_alive = llm_cfg.get("keep_alive", "60m")

    if not ensure_ollama(url):
        return False

    t0 = time.perf_counter()
    try:
        # Step 1: Load model weights into memory with empty prompt + keep_alive="60m"
        r = requests.post(
            f"{url}/api/generate",
            json={"model": model, "prompt": "", "keep_alive": keep_alive, "stream": False, "options": {"num_ctx": NUM_CTX}},
            timeout=30.0,
        )
        r.raise_for_status()

        # Step 2: Warm KV prefix cache for system prompt + tool schemas (1 token)
        if warm_tools_cache:
            requests.post(
                f"{url}/api/chat",
                json={
                    "model": model,
                    "messages": [{"role": "system", "content": build_system_prompt()}],
                    "tools": TOOLS_SCHEMA,
                    "stream": False,
                    "keep_alive": keep_alive,
                    "options": {"num_predict": 1, "num_ctx": NUM_CTX},
                },
                timeout=30.0,
            )

        logger.info("Preloaded Ollama model '%s' (keep_alive=%s) in %.2fs.", model, keep_alive, time.perf_counter() - t0)
        return True
    except Exception as exc:
        logger.warning("Failed to preload model '%s': %s", model, exc)
        return False


def _extract_tool_calls(msg: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Extract tool calls from Ollama message (supports native tool_calls and JSON content)."""
    calls: list[tuple[str, dict[str, Any]]] = []

    raw_tc = msg.get("tool_calls")
    if isinstance(raw_tc, list) and raw_tc:
        for tc in raw_tc:
            fn = tc.get("function", {}) if isinstance(tc, dict) else {}
            name = str(fn.get("name", "")).strip()
            args = fn.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            if not isinstance(args, dict):
                args = {}
            if name in TOOL_NAMES:
                calls.append((name, args))
        if calls:
            return calls

    content = str(msg.get("content", "")).strip()
    if not content:
        return calls

    # Strip <tool_call> wrappers or ```json fences
    cleaned = re.sub(r"</?tool_call>", "", content).strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE).strip()

    decoder = json.JSONDecoder()
    idx = 0
    while idx < len(cleaned):
        brace_idx = cleaned.find("{", idx)
        if brace_idx < 0:
            break
        try:
            obj, end_idx = decoder.raw_decode(cleaned, brace_idx)
            idx = end_idx
            if isinstance(obj, dict) and "name" in obj:
                name = str(obj["name"]).strip()
                if name in TOOL_NAMES:
                    raw_args = obj.get("arguments", obj.get("args", {}))
                    if isinstance(raw_args, str):
                        try:
                            raw_args = json.loads(raw_args)
                        except Exception:
                            raw_args = {}
                    if not isinstance(raw_args, dict):
                        raw_args = {}
                    calls.append((name, raw_args))
        except json.JSONDecodeError:
            idx = brace_idx + 1

    return calls


def execute_tool(name: str, args: dict[str, Any]) -> str:
    """Execute a whitelisted tool function by name with typed arguments."""
    try:
        match name:
            # Apps
            case "open_app":
                return apps.open_app(str(args.get("name", "")))
            case "close_app":
                return apps.close_app(str(args.get("name", "")))

            # System
            case "set_volume":
                return system.set_volume(int(args.get("level", 50)))
            case "volume_up":
                return system.volume_up()
            case "volume_down":
                return system.volume_down()
            case "toggle_mute":
                return system.toggle_mute()
            case "get_battery":
                return system.get_battery()
            case "lock_screen":
                return system.lock_screen()
            case "sleep_mac":
                return system.sleep_mac()
            case "wifi_status":
                return system.wifi_status()
            case "get_disk_space":
                return system.get_disk_space()
            case "take_screenshot":
                return system.take_screenshot()
            case "empty_trash":
                return system.empty_trash(confirmed=bool(args.get("confirmed", False)))
            case "shutdown_mac":
                return system.shutdown_mac(confirmed=bool(args.get("confirmed", False)))
            case "restart_mac":
                return system.restart_mac(confirmed=bool(args.get("confirmed", False)))

            # Web
            case "search_web":
                return web.search_web(str(args.get("query", "")), str(args.get("browser", "")))
            case "open_site":
                return web.open_site(str(args.get("site_name", args.get("site", ""))))
            case "play_youtube":
                return web.play_youtube(str(args.get("query", "")))

            # Productivity
            case "create_reminder":
                return productivity.create_reminder(str(args.get("text", "")))
            case "create_note":
                return productivity.create_note(str(args.get("text", "")))
            case "get_calendar_events":
                return productivity.get_calendar_events()
            case "set_timer":
                return productivity.set_timer(
                    int(args.get("seconds", 60)),
                    str(args.get("label", "")),
                )
            case "copy_to_clipboard":
                return productivity.copy_to_clipboard(str(args.get("text", "")))

            # Media
            case "play_media":
                return media.play_media()
            case "play_song":
                return media.play_song(str(args.get("query", "")))
            case "wifi":
                return controls.wifi(bool(args.get("on", True)))
            case "bluetooth":
                return controls.bluetooth(bool(args.get("on", True)))
            case "dark_mode":
                return controls.dark_mode(str(args.get("mode", "toggle")))
            case "brightness":
                return controls.brightness(str(args.get("direction", "up")))
            case "set_alarm":
                return controls.set_alarm(str(args.get("when", "")) or _current_prompt, str(args.get("label", "")))
            case "pause_media":
                return media.pause_media()
            case "next_track":
                return media.next_track()
            case "previous_track":
                return media.previous_track()
            case "whats_playing":
                return media.whats_playing()

            # Info & Briefing
            case "get_time":
                return info.get_time()
            case "get_date":
                return info.get_date()
            case "get_weather":
                city = str(args.get("city", "")).strip()
                return info.get_weather(city if city else None)
            case "get_news":
                return info.get_news()
            case "calculate":
                return info.calculate(str(args.get("expr", "")))
            case "morning_briefing":
                return greeting.briefing(speak_output=False)

            # Generic Phase 10 macOS tools
            case "run_shortcut":
                return tools.run_shortcut(str(args.get("name", "")))
            case "list_shortcuts":
                return tools.list_shortcuts()
            case "find_file":
                return tools.find_file(str(args.get("query", "")))
            case "open_path":
                return tools.open_path(str(args.get("path", "")))
            case "open_url":
                return tools.open_url(str(args.get("url", "")))
            case "type_text":
                return tools.type_text(str(args.get("text", "")))
            case "press_keys":
                return tools.press_keys(str(args.get("combo", "")))
            case "get_frontmost_app":
                return tools.get_frontmost_app()
            case "ask_user":
                return tools.ask_user(str(args.get("question", "")))
            case "confirm_action":
                return tools.confirm_action(str(args.get("question", "Shall I proceed, sir?")))

            # Messaging & Contacts (Phase 11)
            case "find_contact":
                return contacts.find_contact_tool(str(args.get("spoken_name", args.get("name", ""))))
            case "send_whatsapp":
                return whatsapp.send_whatsapp(
                    str(args.get("contact_name", "")),
                    str(args.get("message", "")),
                )
            case "send_imessage":
                return imessage.send_imessage(
                    str(args.get("contact_name", "")),
                    str(args.get("message", "")),
                )

            case _:
                return f"Unknown tool: {name}"
    except Exception as exc:
        logger.error("Error executing tool '%s' with args %s: %s", name, args, exc)
        return f"Tool {name} failed: {exc}"


def _is_destructive(name: str) -> bool:
    # send_whatsapp and send_imessage handle exact-text confirmation internally per [messaging].confirm_before_send
    return name in DESTRUCTIVE_TOOLS or name.startswith("delete_")


def run_agent(
    prompt: str,
    speak_output: bool = True,
    tool_executor: Callable[[str, dict[str, Any]], str] | None = None,
) -> dict[str, Any]:
    """Run the Ollama tool-calling agent loop (up to 6 tool calls per request).

    Args:
        prompt: User's utterance text.
        speak_output: If True, speaks acknowledgement + final reply aloud.
        tool_executor: Optional override fn(name, args) -> str (used for testing/mocking).

    Returns:
        Dict with keys: 'reply', 'tool_calls' (list of (name, args)), 'first_tool_ms'.
    """
    _check_memory_expiry()
    executor = tool_executor if tool_executor is not None else execute_tool

    cfg = get_config()
    llm_cfg = cfg.get("llm", {})
    url = llm_cfg.get("url", "http://localhost:11434")
    model = llm_cfg.get("model", "qwen2.5-coder:7b")
    fallback_model = llm_cfg.get("fallback_model", "llama3.2:3b")
    keep_alive = llm_cfg.get("keep_alive", "60m")

    global _current_prompt
    _current_prompt = prompt
    mark_route("agent")
    if not ensure_ollama(url):
        reply = "My core systems are offline, sir."
        if speak_output:
            voice.speak(reply, block=True)
        return {"reply": reply, "tool_calls": [], "first_tool_ms": None}

    messages: list[dict[str, Any]] = [{"role": "system", "content": build_system_prompt()}]
    messages.extend(get_memory())
    user_msg = {"role": "user", "content": prompt}
    messages.append(user_msg)

    turn_messages: list[dict[str, Any]] = [user_msg]
    executed_calls: list[tuple[str, dict[str, Any]]] = []
    first_tool_ms: float | None = None
    confirmed_in_turn = False
    ack_spoken = False
    total_tool_calls = 0
    final_reply = ""

    voice.clear_interrupted()
    t_request_start = time.perf_counter()

    while True:
        use_tools = total_tool_calls < MAX_TOOL_CALLS
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "keep_alive": keep_alive,
            "options": {"temperature": 0.1, "num_ctx": NUM_CTX},
        }
        if use_tools:
            payload["tools"] = TOOLS_SCHEMA

        try:
            r = requests.post(f"{url}/api/chat", json=payload, timeout=30.0)
            if r.status_code != 200 and model != fallback_model:
                logger.warning("Primary model %s failed (%d); trying fallback %s.", model, r.status_code, fallback_model)
                payload["model"] = fallback_model
                r = requests.post(f"{url}/api/chat", json=payload, timeout=30.0)
            r.raise_for_status()
            msg = r.json().get("message", {})
        except Exception as exc:
            logger.error("Agent Ollama request failed: %s", exc)
            final_reply = "I encountered an issue reaching my reasoning engine, sir."
            break

        parsed_calls = _extract_tool_calls(msg) if use_tools else []
        if not parsed_calls:
            final_reply = str(msg.get("content", "")).strip()
            if final_reply:
                assistant_msg = {"role": "assistant", "content": final_reply}
                turn_messages.append(assistant_msg)
            break

        if first_tool_ms is None:
            first_tool_ms = (time.perf_counter() - t_request_start) * 1000.0
            _timing["llm1_ms"] = round(first_tool_ms)

        # Normalize assistant tool_calls message so conversation memory renders cleanly
        normalized_tc = [
            {"function": {"name": tc_name, "arguments": tc_args}}
            for tc_name, tc_args in parsed_calls
        ]
        assistant_tc_msg = {"role": "assistant", "content": "", "tool_calls": normalized_tc}
        messages.append(assistant_tc_msg)
        turn_messages.append(assistant_tc_msg)

        # Speak short immediate acknowledgement once when agent begins calling non-interactive tools
        if (
            speak_output
            and not ack_spoken
            and parsed_calls[0][0] in SLOW_TOOLS
            and not voice.was_interrupted()
        ):
            ack_spoken = True
            voice.speak("On it.", block=False)

        for tc_name, tc_args in parsed_calls:
            if total_tool_calls >= MAX_TOOL_CALLS:
                break
            total_tool_calls += 1

            exec_args = dict(tc_args)
            if _is_destructive(tc_name):
                if not confirmed_in_turn:
                    q_text = f"Shall I proceed with {tc_name.replace('_', ' ')}, sir?"
                    conf_res = executor("confirm_action", {"question": q_text})
                    if str(conf_res).strip().lower() == "confirmed":
                        confirmed_in_turn = True
                        exec_args["confirmed"] = True
                    else:
                        result_str = "Action cancelled by user, sir."
                        executed_calls.append((tc_name, exec_args))
                        tool_msg = {"role": "tool", "content": result_str}
                        messages.append(tool_msg)
                        turn_messages.append(tool_msg)
                        continue
                else:
                    exec_args["confirmed"] = True

            logger.info("Agent tool call #%d: %s(%s)", total_tool_calls, tc_name, exec_args)
            result_str = str(executor(tc_name, exec_args))
            executed_calls.append((tc_name, exec_args))

            if tc_name == "confirm_action" and result_str.strip().lower() == "confirmed":
                confirmed_in_turn = True

            tool_msg = {"role": "tool", "content": result_str}
            messages.append(tool_msg)
            turn_messages.append(tool_msg)

        mark_tool_done()
        round_names = [n for n, _ in parsed_calls]
        round_results = [m["content"] for m in turn_messages[-len(parsed_calls):] if m.get("role") == "tool"]
        if (
            round_names
            and all(n in SELF_SPOKEN_TOOLS for n in round_names)
            and not _MULTI_STEP_RE.search(prompt)
            and round_results
            and not any("ask the user" in r.lower() for r in round_results)
        ):
            final_reply = " ".join(r.strip() for r in round_results if r.strip())
            turn_messages.append({"role": "assistant", "content": final_reply})
            _timing["llm2"] = "skipped"
            break

    final_reply = re.sub(r"</?tool_(?:response|call)>", "", final_reply).strip()
    if not final_reply:
        final_reply = "Done, sir."

    # Let short "On it, sir." acknowledgement finish before speaking final reply
    if speak_output and not voice.was_interrupted():
        wait_deadline = time.monotonic() + 1.5
        while voice.is_speaking() and time.monotonic() < wait_deadline:
            if voice.was_interrupted():
                break
            time.sleep(0.03)
        if not voice.was_interrupted() and final_reply:
            voice.speak(final_reply, block=True)

    add_turn_messages(turn_messages)
    logger.info(
        "FRIDAY reply (%d tools, first_tool=%s ms): '%s'",
        len(executed_calls),
        f"{first_tool_ms:.0f}" if first_tool_ms is not None else "n/a",
        final_reply,
    )
    return {
        "reply": final_reply,
        "tool_calls": executed_calls,
        "first_tool_ms": first_tool_ms,
    }


def ask(
    prompt: str,
    speak_output: bool = True,
    tool_executor: Callable[[str, dict[str, Any]], str] | None = None,
) -> str:
    """Send a prompt to the FRIDAY agent, returning the final spoken reply string."""
    logger.info("User prompt: '%s'", prompt)
    res = run_agent(prompt, speak_output=speak_output, tool_executor=tool_executor)
    _log_miss(prompt, str(res["reply"]))
    return str(res["reply"])


if __name__ == "__main__":
    print("Self-test jarvis.brain (tool-calling agent):")
    preload_model()
    for test_q in ["How are you feeling today?", "What is my battery level?"]:
        print(f"\nAsking: '{test_q}'")
        out = run_agent(test_q, speak_output=False)
        print(f"Tools called: {out['tool_calls']} | First tool: {out['first_tool_ms']} ms")
        print(f"Reply: '{out['reply']}'")
    print(f"Active memory turns: {len(_memory_turns)}")
