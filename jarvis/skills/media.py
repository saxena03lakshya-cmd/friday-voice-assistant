"""Media control skills for FRIDAY (mini-jarvis package).

Supports Apple Music and Spotify: play, pause, next, previous, and what's playing.
"""

import subprocess

from jarvis.config import get_logger

logger = get_logger("skills.media")


def _is_app_running(app_name: str) -> bool:
    """Check if application process is running."""
    try:
        res = subprocess.run(
            ["pgrep", "-x", app_name], capture_output=True, text=True, timeout=2
        )
        return res.returncode == 0
    except Exception:
        return False


def _get_active_player() -> str:
    """Determine whether Spotify or Apple Music is active."""
    if _is_app_running("Spotify"):
        return "Spotify"
    return "Music"


def play_media() -> str:
    """Resume playback."""
    player = _get_active_player()
    try:
        subprocess.run(["osascript", "-e", f'tell application "{player}" to play'], check=True, timeout=3)
        return f"Playing on {player}, sir."
    except Exception as exc:
        logger.error("Failed to play media: %s", exc)
        return "Unable to start media playback, sir."


def pause_media() -> str:
    """Pause playback."""
    player = _get_active_player()
    try:
        subprocess.run(["osascript", "-e", f'tell application "{player}" to pause'], check=True, timeout=3)
        return "Media paused, sir."
    except Exception as exc:
        logger.error("Failed to pause media: %s", exc)
        return "Unable to pause media, sir."


def next_track() -> str:
    """Skip to next track."""
    player = _get_active_player()
    try:
        subprocess.run(["osascript", "-e", f'tell application "{player}" to next track'], check=True, timeout=3)
        return "Playing next track, sir."
    except Exception as exc:
        logger.error("Failed to skip track: %s", exc)
        return "Unable to skip to next track, sir."


def previous_track() -> str:
    """Go to previous track."""
    player = _get_active_player()
    try:
        subprocess.run(["osascript", "-e", f'tell application "{player}" to previous track'], check=True, timeout=3)
        return "Playing previous track, sir."
    except Exception as exc:
        logger.error("Failed to go to previous track: %s", exc)
        return "Unable to go to previous track, sir."


def whats_playing() -> str:
    """Get the currently playing track and artist."""
    player = _get_active_player()
    script = f'''
    tell application "{player}"
        if player state is playing then
            return (name of current track) & " by " & (artist of current track)
        else
            return "paused"
        end if
    end tell
    '''
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3)
        out = res.stdout.strip()
        if not out or out == "paused":
            return "No media is currently playing, sir."
        return f"Currently playing {out}, sir."
    except Exception as exc:
        logger.error("Failed to query current track: %s", exc)
        return "No media is currently playing, sir."


if __name__ == "__main__":
    print("Testing media skills:")
    print("Active player:", _get_active_player())
    print("What's playing:", whats_playing())


def play_song(query: str) -> str:
    """Play a song/artist/album/playlist: Music library first, else the Apple Music catalog (applemusic.py)."""
    q = query.strip().strip("\"'")
    if not q:
        return play_media()
    safe = q.replace("\\", "\\\\").replace('"', '\\"')
    script = f'''
    tell application "Music"
        try
            set pl to (first playlist whose name is "{safe}")
            play pl
            return "playlist " & (name of pl)
        end try
        set r to (search playlist "Library" for "{safe}")
        if r is {{}} then return "NONE"
        play item 1 of r
        return (name of item 1 of r) & " by " & (artist of item 1 of r)
    end tell'''
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8)
        found = res.stdout.strip()
        if found and found != "NONE":
            return f"Playing {found}."
    except Exception as exc:
        logger.debug("Music library search failed: %s", exc)
    from jarvis.skills import applemusic

    return applemusic.play(q)  # Apple Music catalog: Friday searches, opens, presses play, verifies
