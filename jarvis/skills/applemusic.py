"""Apple Music catalog playback, done by FRIDAY herself (no Siri).

1. Find the song with Apple's public iTunes Search API (no key). Hindi titles are often
   transcribed phonetically ("Tom Hiho", "Kafi Hano"), so several searches are made and the
   closest-SOUNDING real track wins.
2. Open it in Music.app at the track and press its row via the Accessibility API (music_ui.py),
   switching back to the app the user was in afterwards (needs Accessibility for Friday).
3. Verify in the mini player that the expected track is really playing before saying so.
"""

import difflib
import re
import subprocess
import time
import urllib.parse

import requests

from jarvis.config import get_logger

logger = get_logger("skills.applemusic")

COUNTRY = "in"
_FILLER = {"the", "song", "songs", "track", "by", "on", "apple", "music", "please", "play", "some", "you", "know", "a", "of", "from"}


_VERSION_RE = re.compile(r"remix|mix\b|version|synthwave|lo-?fi|slowed|reverb|cover|karaoke|instrumental|acoustic|"
                         r"unplugged|reprise|8d|sped up|tribute|mashup|edit\b", re.I)


def _key(s: str) -> str:
    from jarvis.vocab import _key as vkey

    s = re.sub(r"c(?=[aoukr]|$)", "k", s.lower())  # hard c sounds like k ("case area" ~ "kesariya")
    return vkey(s)


def _search(term: str, limit: int = 15, entity: str = "song") -> list[dict]:
    try:
        r = requests.get(
            "https://itunes.apple.com/search",
            params={"term": term, "entity": entity, "country": COUNTRY, "limit": limit},
            timeout=4,
        )
        return [x for x in r.json().get("results", []) if x.get("kind") == "song"]
    except Exception as exc:
        logger.warning("iTunes search failed for %r: %s", term, exc)
        return []


def _score(query: str, track: dict) -> float:
    q = _key(query)
    name = re.sub(r"\s*[\(\[].*?[\)\]]", "", track.get("trackName", ""))  # drop "(From ...)"
    artist = re.split(r",|&| x | feat", track.get("artistName", ""))[0].strip()
    title_q, _, artist_q = re.sub(r"[^\w\s']", " ", query.lower()).partition(" by ")
    if artist_q:  # "kesariya by arijit singh": title and artist compared separately
        t = difflib.SequenceMatcher(None, _key(title_q), _key(name)).ratio()
        a = max(difflib.SequenceMatcher(None, _key(artist_q), _key(x)).ratio()
                for x in re.split(r",|&", track.get("artistName", "")) if x.strip())
        best = 0.7 * t + 0.3 * a
    else:
        best = max(difflib.SequenceMatcher(None, q, _key(c)).ratio() for c in (name, f"{name} {artist}"))
    # bonus when every spoken word sounds like a word in the title/artist
    words = [w for w in re.findall(r"[a-z]+", query.lower()) if w not in _FILLER]
    hay = _key(f"{name} {artist}")
    if words and all(_key(w) and _key(w) in hay for w in words):
        best += 0.15
    if _VERSION_RE.search(track.get("trackName", "")) and not _VERSION_RE.search(query):
        best -= 0.25  # prefer the original over remixes/covers unless asked
    return best


def find_track(query: str) -> dict | None:
    """Best catalog match for a spoken (possibly misheard) song request."""
    q = re.sub(r"[^\w\s']", " ", query).strip()
    q = re.sub(r"\s+(?:on|in) (?:apple )?music$", "", q, flags=re.I)
    if not q:
        return None
    pool: dict[int, tuple[dict, int]] = {}  # trackId -> (track, best rank)
    terms = [q]
    words = [w for w in q.split() if w.lower() not in _FILLER and len(w) >= 3]
    terms += words  # single words find the artist ("Kafi" -> Kaifi Khalil -> Kahani Suno)
    if len(words) >= 2:
        terms.append(" ".join(words[:2]))
    from concurrent.futures import ThreadPoolExecutor

    uniq = list(dict.fromkeys(terms))
    with ThreadPoolExecutor(max_workers=len(uniq)) as ex:  # all searches at once (~0.3 s instead of ~1 s)
        results = list(ex.map(_search, uniq))
    for i, found in enumerate(results):
        for rank, t in enumerate(found):
            tid = t.get("trackId")
            r = rank if i == 0 else rank + 8  # results for the full phrase rank higher than single-word probes
            if tid and (tid not in pool or r < pool[tid][1]):
                pool[tid] = (t, r)
    if not pool:
        return None
    # popularity proxy: hits appear several times (album, single, soundtrack) under the same title + artist
    def _ident(t: dict) -> tuple[str, str]:
        return (_key(re.sub(r"\s*[\(\[].*?[\)\]]", "", t.get("trackName", ""))),
                _key(re.split(r",|&", t.get("artistName", ""))[0]))

    copies: dict[tuple[str, str], int] = {}
    for t, _ in pool.values():
        copies[_ident(t)] = copies.get(_ident(t), 0) + 1
    scored = sorted(
        pool.values(),
        key=lambda tr: _score(q, tr[0]) + 0.04 * min(copies[_ident(tr[0])] - 1, 3) - tr[1] * 0.015,
        reverse=True,
    )
    best, _ = scored[0]
    logger.info("Song match for %r: %s — %s (score %.2f)", q, best.get("trackName"), best.get("artistName"), _score(q, best))
    return best if _score(q, best) >= 0.45 else None


def _osa(script: str, timeout: float = 6) -> str:
    try:
        return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception:
        return ""


def _now_playing() -> tuple[str, str]:
    out = _osa('tell application "Music" to if player state is playing then return (name of current track) & "||" & (artist of current track)')
    name, _, artist = out.partition("||")
    return name, artist


def _is_playing(track: dict) -> bool:
    name, _ = _now_playing()
    want = re.sub(r"\s*[\(\[].*?[\)\]]", "", track.get("trackName", "")).lower()
    return bool(name) and difflib.SequenceMatcher(None, name.lower()[: len(want) + 4], want).ratio() > 0.7



def play_track(track: dict) -> str:
    from jarvis.skills import music_ui

    title = re.sub(r"\s*[\(\[].*?[\)\]]", "", track.get("trackName", "")).strip()
    artist = track.get("artistName", "").split(",")[0].split("&")[0].strip()
    if not music_ui.available():
        return ("I need Accessibility permission to play songs, sir. "
                "Turn on Friday under Privacy and Security, Accessibility.")
    ok, detail = music_ui.play_catalog_track(track)
    logger.info("Apple Music play %r: ok=%s (%s)", title, ok, detail)
    if ok:
        return f"Playing {title} by {artist}."
    if detail == "Apple Music is not loading":
        return "Apple Music isn't loading right now, sir. Check the internet connection and try again."
    return f"I found {title} by {artist}, sir, but Apple Music wouldn't start it."


def play(query: str) -> str:
    track = find_track(query)
    if not track:
        return f"I couldn't find {query} on Apple Music, sir. Could you say the song name again?"
    return play_track(track)


if __name__ == "__main__":
    import sys

    for q in sys.argv[1:] or ["kafi hano", "coffee you know", "tom hiho", "channel media", "kesariya by arijit singh", "case area by arijeet singh"]:
        t = find_track(q)
        print(f"{q!r:30} -> {t and (t['trackName'], t['artistName'])}")
