"""Personal vocabulary for FRIDAY: names she should hear, spell and match correctly.

Sources (most-used first): vocab.txt (user-editable, one name per line),
names the user has messaged before (state/usage.json), and the Contacts cache.
"""

import difflib
import json
import re
import threading

from jarvis.config import PROJECT_ROOT, get_logger

logger = get_logger("vocab")

VOCAB_PATH = PROJECT_ROOT / "vocab.txt"
USAGE_PATH = PROJECT_ROOT / "state" / "usage.json"
_lock = threading.Lock()

# Indian-English spelling variants that whisper mixes up ("Bhavya" -> "Bhabhaya", "Bavia", "Bhavia")
_VARIANTS = [
    ("bh", "b"), ("dh", "d"), ("th", "t"), ("kh", "k"), ("gh", "g"), ("ph", "f"), ("sh", "s"),
    ("w", "v"), ("aa", "a"), ("ee", "i"), ("oo", "u"), ("y", "i"), ("z", "j"),
]


def _key(s: str) -> str:
    """Phonetic-ish key: lowercase letters, merge common variants, collapse repeats."""
    s = re.sub(r"[^a-z]", "", s.lower())
    for a, b in _VARIANTS:
        s = s.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", s)


def _load_usage() -> dict[str, int]:
    try:
        return json.loads(USAGE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _vocab_file_names() -> list[str]:
    try:
        lines = VOCAB_PATH.read_text(encoding="utf-8").splitlines()
    except Exception:
        return []
    return [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]


def names(limit: int = 60) -> list[str]:
    """All known names, most-used first, de-duplicated (case-insensitive)."""
    from jarvis import stt  # local import: stt imports vocab

    usage = _load_usage()
    pool = list(usage) + _vocab_file_names() + stt.get_top_contact_first_names(limit=200)
    seen: set[str] = set()
    out: list[str] = []
    for n in sorted(pool, key=lambda x: -usage.get(x, 0)):
        if n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out[:limit]


def join_spelled(text: str) -> str:
    """Join spelled letters: 'B H A V Y A' / 'b-h-a-v-y-a' / 'B. H. A.' -> 'Bhavya' (needs 3+ letters)."""

    def _join(m: re.Match) -> str:
        letters = re.findall(r"[A-Za-z]", m.group(0))
        return "".join(letters).capitalize()

    return re.sub(r"\b(?:[A-Za-z][.\-]?\s*[\s\-]\s*){2,}[A-Za-z]\b\.?", _join, text)


def correct_name(spoken: str, cutoff: float = 0.6) -> str:
    """Map a misheard name to the closest known name; returns the input if nothing is close."""
    spoken = join_spelled(spoken).strip().strip(".,!?\"'")
    if not spoken:
        return spoken
    known = names(limit=300)
    if not known:
        return spoken

    first, _, rest = spoken.partition(" ")
    best, best_score = None, 0.0
    for cand in known:
        for probe in {spoken, first}:
            score = difflib.SequenceMatcher(None, _key(probe), _key(cand)).ratio()
            if score > best_score:
                best, best_score = cand, score
    if not (best and best_score >= cutoff):
        # name buried later in the phrase ("Spinning BHAVYA") -> stricter per-word match
        for word in spoken.split()[1:]:
            for cand in known:
                if difflib.SequenceMatcher(None, _key(word), _key(cand)).ratio() >= 0.8:
                    logger.info("Name corrected: '%s' -> '%s' (word match)", spoken, cand)
                    return cand
    if best and best_score >= cutoff:
        if best.lower() != spoken.lower():
            logger.info("Name corrected: '%s' -> '%s' (score %.2f)", spoken, best, best_score)
        # keep a spoken surname only if the match was on the first word alone
        if " " not in best and rest and _key(first) and difflib.SequenceMatcher(
            None, _key(first), _key(best)
        ).ratio() >= cutoff:
            return f"{best} {rest}".strip()
        return best
    return spoken


def record_use(name: str) -> None:
    """Remember a successfully messaged name so it ranks first and is hinted to whisper."""
    name = name.strip()
    if not name:
        return
    with _lock:
        usage = _load_usage()
        usage[name] = usage.get(name, 0) + 1
        try:
            USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
            USAGE_PATH.write_text(json.dumps(usage, indent=1), encoding="utf-8")
            existing = {n.lower() for n in _vocab_file_names()}
            if name.split()[0].lower() not in existing:
                with open(VOCAB_PATH, "a", encoding="utf-8") as f:
                    f.write(name.split()[0] + "\n")
        except Exception as exc:
            logger.debug("Could not record usage for %s: %s", name, exc)


if __name__ == "__main__":
    for t in ["Bhabhaya", "bhavia", "BHA/VIA", "Spinning BHAVYA", "B H A V Y A", "b-h-a-v-y-a", "Rahul"]:
        print(f"{t!r:22} -> {correct_name(t)!r}")
    print("spelled:", join_spelled("send hi to B H A V Y A on whatsapp"))
    print("names:", names())
