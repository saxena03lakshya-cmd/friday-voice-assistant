"""Fast-path router for FRIDAY: common commands run instantly with zero LLM calls.

Anything not matched here (or ambiguous) falls through to the tool-calling agent in brain.py.
"""

import re
from typing import Any

from jarvis import brain, voice
from jarvis.config import get_logger
from jarvis.skills import apps, web

logger = get_logger("router")

_FOLDERS = {
    "downloads": "~/Downloads", "my downloads": "~/Downloads", "downloads folder": "~/Downloads",
    "desktop": "~/Desktop", "my desktop": "~/Desktop", "documents": "~/Documents", "my documents": "~/Documents",
    "home folder": "~", "applications": "/Applications", "pictures": "~/Pictures", "music folder": "~/Music",
    "movies": "~/Movies", "trash": "~/.Trash",
}
_NOT_NAMES = {"me", "us", "him", "her", "them", "my", "a", "the", "it", "you", "everyone", "friday"}
POWER_OFF_RE = re.compile(
    r"(?:friday,? )?(?:please )?(?:turn (?:yourself )?off(?: completely)?|turn off completely|switch (?:yourself )?off|"
    r"shut (?:yourself )?down(?: completely)?|power (?:yourself )?(?:down|off)|go offline|friday off|turn yourself off)",
    re.I,
)
_POLITE = re.compile(r"^(?:please |can you |could you |would you |will you |i want you to |go ahead and |friday,? )+|"
                     r"(?: please| for me| now| right now)+$", re.I)


def _clean(text: str) -> str:
    t = text.strip().rstrip(".!?").strip()
    prev = None
    while prev != t:
        prev, t = t, _POLITE.sub("", t).strip(" ,")
    return t


def _site_for(x: str) -> str | None:
    xl = x.lower().strip()
    if xl in getattr(web, "SITE_URLS", {}):
        return xl
    if re.fullmatch(r"[a-z0-9-]+(?:\.[a-z]{2,})+", xl):
        return xl
    return None


def _message_intent(t: str) -> tuple[str, dict[str, Any]] | None:
    t = re.sub(r"^(?:open|go to|on) whatsapp,? (?:and )?", "", t, flags=re.I)
    if re.search(r"\bi ?message|messages app|\bsms\b", t, re.I):
        return None  # leave iMessage/SMS to the agent
    pats = [
        r"send (?:a )?(?:whatsapp )?(?:message |text )?(?:saying )?(?P<msg>.+?) to (?P<name>[a-z][a-z' ]{0,30}?)(?: on whatsapp)?",
        r"(?:text|message|whatsapp|ping|send (?:a )?(?:whatsapp )?(?:message|text) to) (?P<name>[a-z][a-z']{1,20})"
        r"(?: on whatsapp)?(?: saying| that says| that|:|,)? (?P<msg>.+?)(?: on whatsapp)?",
        r"tell (?P<name>[a-z][a-z']{1,20})(?: on whatsapp)?,? (?:that )?(?P<msg>.+?)(?: on whatsapp)?",
    ]
    for p in pats:
        m = re.fullmatch(p, t, re.I)
        if not m:
            continue
        name, msg = m.group("name").strip(), m.group("msg").strip()
        if name.lower() in _NOT_NAMES:
            return None
        msg = re.sub(r",?\s*(?:and )?send (?:it|the message|that|this|message)$", "", msg, flags=re.I)
        msg = msg.strip(" \"'“”,")
        if not msg or msg.lower() in {"a message", "message", "something"}:
            return None
        return "send_whatsapp", {"contact_name": name.title(), "message": msg[0].upper() + msg[1:]}
    return None


def match_fast_intent(text: str) -> tuple[str, dict[str, Any]] | None:
    """Return (tool_name, args) for commands that need no LLM, else None."""
    t = _clean(text)
    tl = t.lower()
    if not tl:
        return None

    if POWER_OFF_RE.fullmatch(tl):
        return "power_off", {}
    if tl == "stop":
        return "stop", {}
    if re.fullmatch(r"(?:what(?:'s| is) the )?(?:current )?time(?: is it)?(?: now)?|tell me the time|what time is it", tl):
        return "get_time", {}
    if re.fullmatch(r"(?:what(?:'s| is) (?:the |today'?s )?date(?: today)?|what day is (?:it|today)|date)", tl):
        return "get_date", {}

    # volume / media
    m = re.fullmatch(r"(?:set |turn |change )?(?:the )?volume (?:to |at )?(\d{1,3})(?: percent|%)?", tl)
    if m:
        return "set_volume", {"level": min(100, int(m.group(1)))}
    if re.fullmatch(r"volume up|increase(?: the)? volume|louder|turn (?:it|the volume) up", tl):
        return "volume_up", {}
    if re.fullmatch(r"volume down|decrease(?: the)? volume|lower(?: the)? volume|quieter|make it quieter|turn (?:it|the volume) down", tl):
        return "volume_down", {}
    if re.fullmatch(r"mute|unmute|toggle mute|(?:mute|unmute)(?: the)? (?:audio|sound|volume)", tl):
        return "toggle_mute", {}
    if re.fullmatch(r"pause|pause (?:the )?(?:music|song|playback)|stop (?:the )?music", tl):
        return "pause_media", {}
    if re.fullmatch(r"play|resume|play (?:the )?music|play (?:a )?song|resume (?:the )?(?:music|playback)", tl):
        return "play_media", {}
    if re.fullmatch(r"next|next (?:song|track)|skip(?: (?:this )?(?:song|track))?", tl):
        return "next_track", {}
    if re.fullmatch(r"previous|previous (?:song|track)|go back(?: a (?:song|track))?|last (?:song|track)", tl):
        return "previous_track", {}

    # system
    if re.fullmatch(r"(?:take |grab )?(?:a )?screenshot", tl):
        return "take_screenshot", {}
    if re.fullmatch(r"lock(?: the| my)? (?:screen|mac|computer|laptop)", tl):
        return "lock_screen", {}
    if re.fullmatch(r"(?:how much |what(?:'s| is) (?:my |the )?)?battery(?: level| percentage| status)?(?: left)?(?: do i have)?|how much battery (?:do i have|is left)", tl):
        return "get_battery", {}
    m = re.fullmatch(r"(?:what(?:'s| is) it like outside|how(?:'s| is) it outside|is it (?:going to )?rain(?:ing)?|how (?:hot|cold) is it)(?: (?:in|at) (?P<city>[a-z .]+?))?(?: today| now| right now| outside)?", tl)
    if m:
        return "get_weather", {"city": (m.group("city") or "").strip()}
    m = re.fullmatch(r"(?:what(?:'s| is) the |how(?:'s| is) the )?weather(?: like)?(?: (?:in|for|at) (?P<city>[a-z .]+?))?(?: today| now| right now| outside)?", tl)
    if m:
        return "get_weather", {"city": (m.group("city") or "").strip()}

    m = re.fullmatch(r"open (?:apple )?music and (?:play|put on) (?:the )?(?:song |album |playlist )?(?P<q>(?!(?:some )?(?:music|songs?)$).+)", tl)
    if m:
        return "play_song", {"query": m.group("q")}
    # Apple Music: "play <song> (on apple music)" -> library, else Apple Music catalog
    m = re.fullmatch(r"play (?:the )?(?:song |track |album |playlist )?(?P<q>.+?)(?: on (?:apple )?music| in (?:apple )?music)", tl) \
        or re.fullmatch(r"(?:play|put on) (?:the )?(?:song |track |album |playlist )?(?P<q>(?!.*youtube)(?!.*spotify).+)", tl)
    if m and m.group("q") not in {"music", "some music", "a song", "something", "songs"}:
        return "play_song", {"query": m.group("q")}
    if re.fullmatch(r"play (?:some )?(?:music|songs?)(?: on (?:apple )?music)?|open (?:apple )?music and play (?:some )?(?:music|songs?)", tl):
        return "play_media", {}

    # Mac controls FRIDAY does herself
    m = re.fullmatch(r"(?:switch|change|go) to (?P<m>dark|light) mode", tl)
    if m:
        return "dark_mode", {"mode": "on" if m.group("m") == "dark" else "off"}
    m = re.fullmatch(r"(?:turn|switch) (?P<v>on|off) (?:the )?(?P<x>wi-?fi|bluetooth|dark mode|light mode)|(?:turn|switch) (?:the )?(?P<x2>wi-?fi|bluetooth|dark mode|light mode) (?P<v2>on|off)|"
                     r"(?P<v3>enable|disable) (?P<x3>wi-?fi|bluetooth|dark mode)", tl)
    if m:
        x = (m.group("x") or m.group("x2") or m.group("x3")).replace("-", "")
        v = m.group("v") or m.group("v2") or ("on" if m.group("v3") == "enable" else "off")
        if x == "light mode":
            x, v = "dark mode", ("off" if v == "on" else "on")
        return {"wifi": "wifi", "bluetooth": "bluetooth", "dark mode": "dark_mode"}[x], {"on": v == "on"} if x != "dark mode" else {"mode": v}
    m = re.fullmatch(r"(?:turn |make )?(?:the )?(?:screen )?brightness (?P<d>up|down|higher|lower|max|full)|(?P<d2>increase|decrease|raise|lower|reduce|dim) (?:the )?(?:screen )?brightness(?: a bit| a little)?|"
                     r"make (?:the )?screen (?P<d3>brighter|darker|dimmer)", tl)
    if m:
        d = m.group("d") or m.group("d2") or m.group("d3")
        up = d in {"up", "higher", "max", "full", "increase", "raise", "brighter"}
        return "brightness", {"direction": "max" if d in {"max", "full"} else ("up" if up else "down")}
    m = re.fullmatch(r"(?:set (?:an? |my )?alarm|wake me up|remind me with an alarm)(?: for| at)? (?P<w>.+)", tl)
    if m:
        return "set_alarm", {"when": m.group("w")}

    # Chrome / browser search
    m = re.fullmatch(r"(?:open|go to|use) (?P<b>chrome|google chrome|safari|firefox|brave|arc) and (?:search|google|look up)(?: for)? (?P<q>.+)|"
                     r"(?:search|google|look up)(?: for)? (?P<q2>.+?) (?:on|in|using) (?P<b2>chrome|google chrome|safari|firefox|brave|arc)", t, re.I)
    if m:
        return "search_web", {"query": m.group("q") or m.group("q2"), "browser": (m.group("b") or m.group("b2")).lower()}

    # web
    m = re.fullmatch(r"play (?P<q>.+?) on youtube|(?:search )?youtube (?:for )?(?P<q2>.+)", tl)
    if m:
        return "play_youtube", {"query": m.group("q") or m.group("q2")}
    m = re.fullmatch(r"(?:search|google|look up)(?: on google)?(?: for)? (?P<q>.+)", t, re.I)
    if m and not re.match(r"(?:my )?(?:files?|folders?|documents?) ", m.group("q"), re.I):
        return "search_web", {"query": m.group("q")}

    # messaging
    msg = _message_intent(t)
    if msg:
        return msg

    # open / close
    m = re.fullmatch(r"(?:open|launch|start|bring up)(?: up)? (?:the |my )?(?P<x>.+?)(?: app| application| website| site| folder)?", tl)
    if m:
        x = m.group("x").strip()
        if x in _FOLDERS or f"{x} folder" in _FOLDERS:
            return "open_path", {"path": _FOLDERS.get(x) or _FOLDERS[f"{x} folder"]}
        site = _site_for(x)
        if site:
            return "open_site", {"site_name": site}
        if apps.find_app_name(x):
            return "open_app", {"name": x}
        return None
    m = re.fullmatch(r"(?:close|quit|exit|kill) (?:the )?(?P<x>.+?)(?: app| application)?", tl)
    if m and apps.find_app_name(m.group("x")):
        return "close_app", {"name": m.group("x")}
    return None


def power_off() -> None:
    """'Friday, turn off completely': say goodbye, free the LLM, stop HUD and every FRIDAY process."""
    from jarvis import main

    main.power_off()


def handle(text: str, speak_output: bool = True) -> bool:
    """Run a fast-path command. Returns False to let the agent handle it."""
    from jarvis import custom

    taught = custom.match(text)
    if taught is not None:  # Lakshya's own commands (commands.toml) win over everything
        brain.mark_route("custom")
        reply = custom.run(taught)
        brain.mark_tool_done()
        logger.info("Custom command reply: '%s'", reply)
        if speak_output and reply:
            voice.speak(reply, block=True)
        return True

    matched = match_fast_intent(text)
    if matched is None:
        return False
    intent, args = matched
    logger.info("Fast-path matched: %s %s", intent, args)
    brain.mark_route("fast")

    if intent == "power_off":
        power_off()
        return True
    if intent == "stop":
        voice.stop(interrupted=True)
        return True

    reply = str(brain.execute_tool(intent, args))
    brain.mark_tool_done()
    logger.info("Fast-path reply: '%s'", reply)
    brain.add_turn_messages(
        [{"role": "user", "content": text.strip()}, {"role": "assistant", "content": reply}]
    )
    if speak_output and reply:
        voice.speak(reply, block=True)
    return True


if __name__ == "__main__":
    tests = [
        "what time is it", "Open Chrome.", "open my downloads folder", "open youtube", "open github.com",
        "close Safari", "set volume to 40", "make it quieter", "take a screenshot", "lock the screen",
        "what's the weather in Mumbai", "weather", "how much battery do I have", "search for quantum computing",
        "play lofi hip hop on youtube", "text Bhavya hi", "Text Bhavya hi and send the message.",
        "send hi to Bhavya on WhatsApp", "tell Bhavya I'll be 10 minutes late", "message Rahul saying see you at 6",
        "tell me a joke", "send an iMessage to Priya saying happy birthday", "Friday, turn off completely",
        "shut yourself down", "turn off the wifi", "open the report I was working on", "Can you open Notes please",
    ]
    for c in tests:
        print(f"{c!r:50} -> {match_fast_intent(c)}")
