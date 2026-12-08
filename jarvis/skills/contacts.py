"""Contacts lookup and caching skill for FRIDAY (mini-jarvis package).

Reads all contacts (name + phone numbers) from macOS Contacts via a single
AppleScript call, caches them to state/contacts.json for 24 hours, normalizes
phone numbers with default country code, and performs fuzzy + phonetic-ish
matching for spoken contact names.
"""

import difflib
import json
from pathlib import Path
import re
import subprocess
import time
from typing import Any

from jarvis.config import PROJECT_ROOT, get_config, get_logger

logger = get_logger("skills.contacts")

STATE_DIR = PROJECT_ROOT / "state"
CONTACTS_CACHE_PATH = STATE_DIR / "contacts.json"
CACHE_TTL_SECONDS = 24 * 3600  # 24 hours


def _fetch_contacts_from_macos() -> list[dict[str, Any]]:
    """Read all contacts (name + phone numbers) from macOS Contacts in one AppleScript call."""
    script = """
    set out to ""
    tell application "Contacts"
        set allNames to name of every person
        set allPhones to value of phones of every person
        if (count of allNames) > 0 then
            repeat with i from 1 to (count of allNames)
                set pname to item i of allNames
                set plist to item i of allPhones
                if pname is not missing value and (count of plist) > 0 then
                    set pnums to ""
                    repeat with ph in plist
                        if ph is not missing value then
                            set pnums to pnums & (ph as text) & "|"
                        end if
                    end repeat
                    if pnums is not "" then
                        set out to out & (pname as text) & (ASCII character 9) & pnums & (ASCII character 10)
                    end if
                end if
            end repeat
        end if
    end tell
    return out
    """
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            check=True,
            timeout=20,
        )
        contacts: list[dict[str, Any]] = []
        for line in res.stdout.splitlines():
            if "\t" not in line:
                continue
            name_part, phones_part = line.split("\t", 1)
            name = name_part.strip()
            phones = [p.strip() for p in phones_part.split("|") if p.strip()]
            if name and phones:
                contacts.append({"name": name, "phones": phones})
        logger.info("Fetched %d contacts with phone numbers from macOS Contacts.", len(contacts))
        return contacts
    except Exception as exc:
        logger.error("Failed to fetch contacts from macOS Contacts: %s", exc)
        return []


def load_cached_contacts() -> tuple[float, list[dict[str, Any]]]:
    """Load cached contacts and updated_at timestamp from state/contacts.json."""
    if not CONTACTS_CACHE_PATH.exists():
        return 0.0, []
    try:
        with open(CONTACTS_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        updated_at = float(data.get("updated_at", 0.0))
        contacts = data.get("contacts", [])
        if isinstance(contacts, list):
            return updated_at, contacts
    except Exception as exc:
        logger.warning("Failed to read contacts cache: %s", exc)
    return 0.0, []


def save_contacts_cache(contacts: list[dict[str, Any]]) -> None:
    """Persist contacts list to state/contacts.json."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": time.time(),
        "contacts": contacts,
    }
    try:
        with open(CONTACTS_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
    except Exception as exc:
        logger.warning("Failed to write contacts cache: %s", exc)


def get_contacts(force_refresh: bool = False) -> list[dict[str, Any]]:
    """Return contacts, refreshing from macOS Contacts if cache is missing or > 24 h old."""
    updated_at, cached = load_cached_contacts()
    if not force_refresh and CONTACTS_CACHE_PATH.exists():
        if (time.time() - updated_at) < CACHE_TTL_SECONDS:
            return cached

    fresh = _fetch_contacts_from_macos()
    if fresh or not CONTACTS_CACHE_PATH.exists():
        save_contacts_cache(fresh)
        return fresh
    return cached


def normalize_phone(raw_phone: str, country_code: str | None = None) -> str:
    """Normalize a phone number to pure digits including country code (no '+' prefix).

    Example (with country_code='+91'):
        '98765 43210' -> '919876543210'
        '09876543210' -> '919876543210'
        '+91 98765-43210' -> '919876543210'
        '+1 415 555 0100' -> '14155550100'
    """
    cfg_cc = get_config().get("user", {}).get("country_code", "+91")
    cc_digits = re.sub(r"\D", "", country_code if country_code is not None else cfg_cc) or "91"

    cleaned = raw_phone.strip()
    has_plus = cleaned.startswith("+")
    digits = re.sub(r"\D", "", cleaned)
    if not digits:
        return ""

    if has_plus:
        return digits
    if digits.startswith("00") and len(digits) > 4:
        return digits[2:]
    if digits.startswith("0") and len(digits) == 11:
        return cc_digits + digits[1:]
    if len(digits) == 10:
        return cc_digits + digits
    return digits


def _phonetic_key(text: str) -> str:
    """Produce a phonetic-ish lowercase key for fuzzy Indian & English name matching."""
    s = re.sub(r"[^a-z\s]", "", text.lower()).strip()
    replacements = [
        ("ph", "f"),
        ("bh", "b"),
        ("dh", "d"),
        ("gh", "g"),
        ("kh", "k"),
        ("th", "t"),
        ("sh", "s"),
        ("ch", "c"),
        ("zh", "j"),
        ("aa", "a"),
        ("ee", "i"),
        ("oo", "u"),
        ("w", "v"),
        ("z", "s"),
        ("q", "k"),
    ]
    for src, dst in replacements:
        s = s.replace(src, dst)
    # Collapse consecutive duplicate characters (e.g. "siddharth" -> "sidarth")
    s = re.sub(r"(.)\1+", r"\1", s)
    return s


def _score_contact(query: str, contact_name: str) -> float:
    """Score similarity between spoken query and a contact name in [0.0, 1.0]."""
    q = re.sub(r"\s+", " ", query.lower().strip())
    name = re.sub(r"\s+", " ", contact_name.lower().strip())
    if not q or not name:
        return 0.0

    if q == name:
        return 1.0

    q_tokens = q.split()
    name_tokens = name.split()
    first_name = name_tokens[0]
    q_first = q_tokens[0]

    full_ratio = difflib.SequenceMatcher(None, q, name).ratio()
    first_ratio = difflib.SequenceMatcher(None, q, first_name).ratio()

    pq = _phonetic_key(q)
    pname = _phonetic_key(name)
    pfirst = _phonetic_key(first_name)

    phonetic_full = difflib.SequenceMatcher(None, pq, pname).ratio()
    phonetic_first = difflib.SequenceMatcher(None, pq, pfirst).ratio()

    score = max(full_ratio, first_ratio, 0.96 * phonetic_full, 0.94 * phonetic_first)

    # Strong boost for exact first-name match (spoken single name e.g. "Bhavya" -> "Bhavya Sharma")
    if len(q_tokens) == 1 and (q == first_name or pq == pfirst):
        score = max(score, 0.95)
    elif len(q_tokens) == 1 and q_first in name_tokens:
        score = max(score, 0.88)

    # Boost if all query tokens match prefixes or phonetic keys of contact tokens
    if all(any(nt.startswith(qt) or _phonetic_key(nt) == _phonetic_key(qt) for nt in name_tokens) for qt in q_tokens):
        score = max(score, 0.92 if len(q_tokens) >= 2 else 0.90)

    return float(score)


SPOKEN_DIGITS = {
    "zero": "0",
    "oh": "0",
    "o": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
}


def extract_phone_number(text: str) -> str | None:
    """Extract a phone number string from raw digits or spoken digit words (min 7 digits)."""
    s = text.strip()
    if not s:
        return None

    # Digit-based phone string (e.g. "9876543210", "+91 98765-43210")
    if sum(ch.isdigit() for ch in s) >= 7 and not any(ch.isalpha() for ch in s):
        return s

    # Spoken digit words (e.g. "nine eight seven six five four three two one zero")
    tokens = [t.strip(",.-") for t in s.lower().split() if t.strip(",.-")]
    if tokens and all(t in SPOKEN_DIGITS or t.isdigit() for t in tokens):
        converted = "".join(SPOKEN_DIGITS[t] if t in SPOKEN_DIGITS else t for t in tokens)
        if len(converted) >= 7:
            return converted

    return None


def find_contact(
    spoken_name: str,
    contacts_list: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fuzzy-match a spoken name against contacts.

    Returns:
        {
            "status": "ok" | "ambiguous" | "not_found",
            "matches": [{"name": str, "phones": list[str], "score": float}, ...]
        }
    """
    q = spoken_name.strip()
    if not q:
        return {"status": "not_found", "matches": []}

    # Check configured test_contact shortcut
    cfg = get_config()
    test_contact = str(cfg.get("messaging", {}).get("test_contact", "")).strip()
    if test_contact and q.lower() in {"test", "test contact", "myself", "me", "my number"}:
        if any(ch.isdigit() for ch in test_contact):
            return {
                "status": "ok",
                "matches": [{"name": "Test Contact", "phones": [test_contact], "score": 1.0}],
            }
        q = test_contact

    # Direct raw or spoken phone number input
    spoken_phone = extract_phone_number(q)
    if spoken_phone is not None:
        return {"status": "ok", "matches": [{"name": spoken_phone, "phones": [spoken_phone], "score": 1.0}]}

    all_contacts = contacts_list if contacts_list is not None else get_contacts()
    scored: list[dict[str, Any]] = []
    for entry in all_contacts:
        cname = str(entry.get("name", "")).strip()
        phones = [str(p).strip() for p in entry.get("phones", []) if str(p).strip()]
        if not cname or not phones:
            continue
        sc = _score_contact(q, cname)
        if sc >= 0.68:
            scored.append({"name": cname, "phones": phones, "score": round(sc, 4)})

    if not scored:
        return {"status": "not_found", "matches": []}

    scored.sort(key=lambda x: x["score"], reverse=True)
    top_score = scored[0]["score"]

    # If top match is exact full match and clear winner
    if top_score >= 0.99 and (len(scored) == 1 or scored[1]["score"] < 0.96):
        return {"status": "ok", "matches": [scored[0]]}

    # Gather close matches within 0.08 of top_score (and >= 0.72) for disambiguation
    close = [m for m in scored if m["score"] >= max(0.72, top_score - 0.08)]
    if len(close) >= 2:
        return {"status": "ambiguous", "matches": close[:5]}

    return {"status": "ok", "matches": [scored[0]]}


def find_contact_tool(spoken_name: str) -> str:
    """Human/agent-readable contact lookup helper for FRIDAY tools."""
    res = find_contact(spoken_name)
    status = res["status"]
    matches = res["matches"]
    if status == "not_found":
        return f"No contact matching '{spoken_name}' was found."
    if status == "ambiguous":
        names = " or ".join(m["name"] for m in matches[:3])
        return f"Multiple close contact matches found for '{spoken_name}': {names}. Ask the user which one they want to message."
    best = matches[0]
    norm = normalize_phone(best["phones"][0])
    return f"Matched contact '{best['name']}' (phone: {best['phones'][0]}, normalized: {norm})."


if __name__ == "__main__":
    print("Testing jarvis.skills.contacts:")
    sample = [
        {"name": "Bhavya Sharma", "phones": ["9876543210"]},
        {"name": "Bhavya Jain", "phones": ["09811122233"]},
        {"name": "Priya Verma", "phones": ["+91 99887 76655"]},
        {"name": "Siddharth Rao", "phones": ["+1 415 555 0100"]},
    ]
    print("Find 'Bavya' (ambiguous):", find_contact("Bavya", sample))
    print("Find 'Bhavya Jain':", find_contact("Bhavya Jain", sample))
    print("Find 'Sidhart':", find_contact("Sidhart", sample))
    print("Normalize '98765 43210':", normalize_phone("98765 43210", "+91"))
    print("Normalize '+1 415 555 0100':", normalize_phone("+1 415 555 0100", "+91"))
