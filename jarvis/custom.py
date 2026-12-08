"""Lakshya's own voice commands, taught to FRIDAY by editing commands.toml (no code, no retraining).

    [[command]]
    say   = ["study mode", "let's study"]           # any of these phrases (fuzzy, 'Friday'/'please' ignored)
    do    = [{tool = "set_volume", level = 30},       # FRIDAY tools run in order
             {tool = "open_app", name = "Notion"},
             {tool = "play_song", query = "lofi beats"}]
    reply = "Study mode on, boss."                    # optional; otherwise the tools' own replies are spoken

Edits are picked up on the next command (the file is re-read when it changes).
"""

import difflib
import re
import tomllib

from jarvis.config import PROJECT_ROOT, get_logger

logger = get_logger("custom")

PATH = PROJECT_ROOT / "commands.toml"
_cache: tuple[float, list[dict]] = (0.0, [])


def _norm(text: str) -> str:
    t = re.sub(r"[^\w\s']", " ", text.lower())
    t = re.sub(r"\b(friday|please|hey|ok|okay|can you|could you)\b", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _load() -> list[dict]:
    global _cache
    try:
        mtime = PATH.stat().st_mtime
    except FileNotFoundError:
        return []
    if mtime != _cache[0]:
        try:
            cmds = tomllib.loads(PATH.read_text(encoding="utf-8")).get("command", [])
            _cache = (mtime, [c for c in cmds if c.get("say") and c.get("do")])
            logger.info("Loaded %d custom command(s) from commands.toml.", len(_cache[1]))
        except Exception as exc:
            logger.error("commands.toml has an error, ignoring it: %s", exc)
            _cache = (mtime, [])
    return _cache[1]


def match(text: str) -> dict | None:
    said = _norm(text)
    if not said:
        return None
    best, best_score = None, 0.0
    for cmd in _load():
        phrases = cmd["say"] if isinstance(cmd["say"], list) else [cmd["say"]]
        for p in phrases:
            score = difflib.SequenceMatcher(None, said, _norm(p)).ratio()
            if score > best_score:
                best, best_score = cmd, score
    return best if best_score >= 0.86 else None


def run(cmd: dict) -> str:
    from jarvis import brain

    replies = []
    for step in cmd["do"]:
        step = dict(step)
        tool = step.pop("tool", "")
        if not tool:
            continue
        logger.info("Custom command step: %s %s", tool, step)
        replies.append(str(brain.execute_tool(tool, step)))
    return str(cmd.get("reply") or " ".join(r for r in replies if r))
