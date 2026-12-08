"""Main application loop and daemon controller for FRIDAY (mini-jarvis package).

Provides:
- Single-instance process lock (jarvis.pid)
- Voice privacy mode ('Friday, go to sleep' / 'Friday, wake up')
- Wake-from-sleep monitoring and audio stream recovery
- Transcript-based wake ('Friday') with direct command execution or chime + 'Yes?'
- Barge-in speech interruption ('Friday' / 'Friday stop')
- Follow-up window with >= 0.6 s duration and >= 2x ambient RMS filtering
- Graceful shutdown handling on SIGINT/SIGTERM
"""

import atexit
from collections.abc import Callable
import os
import signal
import sys
import threading
import time
from typing import Any

import subprocess

import requests

from jarvis import audio, brain, greeting, hotkey, hud, listen, stt, voice, wakeword
from jarvis.config import get_config
from jarvis.config import PROJECT_ROOT, get_logger
from jarvis.skills import contacts

logger = get_logger("main")

PID_FILE = PROJECT_ROOT / "jarvis.pid"

EXIT_PHRASES = {
    "stop",
    "that's all",
    "thats all",
    "thank you friday",
    "thank you",
    "thanks friday",
    "goodbye",
    "bye friday",
    "never mind",
    "nevermind",
    "dismissed",
}

SLEEP_PHRASES = {
    "friday go to sleep",
    "go to sleep",
    "pause listening",
    "privacy mode",
    "sleep friday",
}

WAKE_PHRASES = {
    "friday wake up",
    "wake up",
    "resume listening",
    "unpause",
    "wake up friday",
}

_running = True
_mic_paused = False
_tm: dict[str, float] = {}  # per-turn timings collected before the command runs (wake/listen/stt)


def acquire_pid_lock() -> bool:
    """Ensure only one instance of FRIDAY runs concurrently."""
    if PID_FILE.exists():
        try:
            with open(PID_FILE, "r") as f:
                old_pid = int(f.read().strip())
            os.kill(old_pid, 0)
            logger.error("Another FRIDAY instance is running (PID %d).", old_pid)
            print(f"Error: FRIDAY is already running with PID {old_pid}.", file=sys.stderr)
            return False
        except (ProcessLookupError, ValueError):
            logger.warning("Found stale PID file. Clearing.")
            PID_FILE.unlink(missing_ok=True)
        except PermissionError:
            logger.error("Existing process owns PID file. Cannot proceed.")
            return False

    try:
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))
        return True
    except Exception as exc:
        logger.error("Failed to write PID file: %s", exc)
        return False


def release_pid_lock() -> None:
    """Remove PID file on termination."""
    try:
        if PID_FILE.exists():
            with open(PID_FILE, "r") as f:
                pid = int(f.read().strip())
            if pid == os.getpid():
                PID_FILE.unlink(missing_ok=True)
    except Exception as exc:
        logger.debug("Error releasing PID lock: %s", exc)


def handle_signal(sig: int, frame: Any) -> None:
    """Handle shutdown signals gracefully."""
    global _running
    logger.info("Termination signal received (%d). Shutting down...", sig)
    _running = False
    cleanup()
    sys.exit(0)


def cleanup() -> None:
    """Cleanup resources on exit."""
    logger.info("Cleaning up FRIDAY resources...")
    greeting.stop_sleep_monitor()
    voice.stop()
    hud.stop()
    audio.stop_stream()
    release_pid_lock()
    logger.info("Shutdown complete.")


def power_off() -> None:
    """'Friday, turn off completely': goodbye, free the LLM from RAM/GPU, stop every FRIDAY process."""
    logger.info("Power-off requested by voice.")
    voice.speak("Powering down. Goodbye, sir.", block=True)
    hud.send("shutdown")
    llm = get_config().get("llm", {})
    url = llm.get("url", "http://localhost:11434")
    for model in {llm.get("model"), llm.get("fallback_model")} - {None}:
        try:
            requests.post(f"{url}/api/generate", json={"model": model, "keep_alive": 0}, timeout=5)
        except Exception:
            pass
    time.sleep(0.9)  # let the HUD collapse animation play
    try:
        cleanup()
    except Exception:
        pass
    # stop the Friday.app wrapper so it does not restart us
    subprocess.run(["pkill", "-f", "Friday.app/Contents/MacOS/applet"], capture_output=True)
    logger.info("FRIDAY powered off.")
    os._exit(0)


def process_query(text: str) -> None:
    """Route user input to skills router or LLM brain."""
    voice.clear_interrupted()
    try:
        from jarvis import router
        if hasattr(router, "handle"):
            handled = router.handle(text)
            if handled:
                return
    except ImportError:
        pass

    brain.ask(text, speak_output=True)


def _run_with_barge_in(fn: Callable[[], None]) -> str | None:
    """Execute a speaking function while monitoring for 'Friday' barge-in.

    Returns:
        None if completed normally,
        "" if stopped via barge-in without follow-up command,
        or a command string captured during barge-in.
    """
    fn_done = threading.Event()
    barge_result: list[str | None] = [None]

    def _watcher() -> None:
        while not fn_done.is_set():
            if voice.is_speaking():
                cmd = wakeword.monitor_barge_in(stop_event=fn_done)
                if cmd is not None:
                    barge_result[0] = cmd
                    break
            time.sleep(0.02)

    watcher = threading.Thread(target=_watcher, daemon=True, name="BargeInWatcher")
    watcher.start()
    try:
        fn()
    finally:
        fn_done.set()
        watcher.join(timeout=0.5)

    return barge_result[0]


def _handle_command_text(user_text: str, full_text: str | None = None) -> tuple[bool, bool, str | None]:
    """Process a transcribed user text string (sleep/exit/skill/brain).

    Returns:
        (continue_conversation, exit_application, barge_in_command)
    """
    global _mic_paused

    clean_text = user_text.lower().strip().rstrip(".!?")
    clean_full = full_text.lower().strip().rstrip(".!?") if full_text else clean_text
    hud.send("thinking", text=(full_text or user_text).strip())

    if clean_text in SLEEP_PHRASES or clean_full in SLEEP_PHRASES:
        logger.info("Voice privacy mode enabled by user.")
        _mic_paused = True
        voice.speak(
            "Entering privacy mode, sir. Microphone paused. Say 'Friday, wake up' to resume.",
            block=True,
        )
        return False, False, None

    if clean_text in EXIT_PHRASES or clean_full in EXIT_PHRASES:
        logger.info("Exit phrase matched: '%s'", clean_text)
        voice.speak("Very well, sir. Standing by.", block=True)
        return False, False, None

    t_response_start = time.time()
    brain.turn_begin(**_tm)
    voice.last_speak_call = 0.0
    barge_cmd = _run_with_barge_in(lambda: process_query(user_text))
    t_response_end = time.time()
    logger.info("Reply complete in %.2fs", t_response_end - t_response_start)
    _log_timing()
    _tm.clear()

    if barge_cmd == "":
        # User said "Friday" / "Friday stop" to stop speaking -> stay ready or follow up?
        # Return to standby cleanly after explicit stop.
        return False, False, None
    if barge_cmd is not None:
        # User barged in with a new command (e.g. "Friday, what time is it")
        return True, False, barge_cmd

    # Only keep listening without the wake word if FRIDAY just asked a question.
    # (An open mic after every reply made her answer TV/background chatter.)
    last_reply = next(
        (str(m.get("content", "")) for m in reversed(brain.get_memory()) if m.get("role") == "assistant"), ""
    )
    if not last_reply.strip().endswith("?"):
        return False, False, None
    return True, False, None


def _log_timing() -> None:
    """One TIMING line per turn: where the seconds went (used to tune speed)."""
    tm = brain.timing()
    t0 = tm.get("t0")
    if not t0:
        return
    first_audio = (voice.last_speak_call - t0) if voice.last_speak_call > t0 else None
    tool = (tm["tool_done"] - t0) if tm.get("tool_done") else None
    pre = tm.get("listen", 0.0) + tm.get("stt", 0.0)
    logger.info(
        "TIMING wake=%s listen=%.2f stt=%.2f route=%s llm1=%s tool_done=%s llm2=%s reply_start=%s total_after_speech=%s",
        f"{tm['wake_ms']:.0f}ms" if "wake_ms" in tm else "-",
        tm.get("listen", 0.0), tm.get("stt", 0.0), tm.get("route", "?"),
        f"{tm['llm1_ms']}ms" if "llm1_ms" in tm else "-",
        f"{tool:.2f}s" if tool is not None else "-", tm.get("llm2", "-"),
        f"{first_audio:.2f}s" if first_audio is not None else "-",
        f"{(tm.get('stt', 0.0) + first_audio):.2f}s" if first_audio is not None else "-",
    )


def run_conversation_turn(
    is_follow_up: bool = False,
    initial_command: str | None = None,
    initial_full_text: str | None = None,
) -> tuple[bool, bool, str | None]:
    """Execute one conversation turn (optional direct command, else listen -> stt -> process).

    Returns:
        (continue_conversation, exit_application, pending_barge_command)
    """
    if initial_command:
        return _handle_command_text(initial_command, full_text=initial_full_text)

    timeout = 5.0 if is_follow_up else 7.0
    effective_follow_up = is_follow_up

    for attempt in range(2):
        logger.info(
            "Listening for user input (follow_up=%s, timeout=%.1fs)...",
            effective_follow_up,
            timeout,
        )

        hud.send("listening", text="Listening…")
        t_listen_start = time.time()
        wav_path = listen.listen(
            timeout_seconds=timeout,
            is_follow_up=effective_follow_up,
            stop_event=hotkey.cancel_event,
        )
        t_listen_end = time.time()

        if wav_path is None:
            logger.info("No valid speech detected (timeout or filtered follow-up).")
            return False, False, None

        try:
            t_stt_start = time.time()
            user_text = stt.transcribe(wav_path)
            t_stt_end = time.time()
        finally:
            try:
                if wav_path.exists():
                    wav_path.unlink()
            except Exception:
                pass

        if hotkey.cancel_event.is_set():
            return False, False, None
        if not user_text:
            logger.info("Transcription was empty or non-speech noise.")
            if attempt == 0 and not effective_follow_up:
                continue  # just woken up: give the user a second chance to speak the command
            return False, False, None

        _tm.update(listen=t_stt_start - t_listen_start, stt=t_stt_end - t_stt_start)
        logger.info(
            "User said: '%s' (transcribed in %.2fs, listen+stt=%.2fs)",
            user_text,
            t_stt_end - t_stt_start,
            t_stt_end - t_listen_start,
        )

        clean_lower = user_text.lower().strip().rstrip(".!?")
        if clean_lower in SLEEP_PHRASES or clean_lower in EXIT_PHRASES:
            return _handle_command_text(user_text)

        # Strip accidental leading wake phrase; if empty, say "Yes?" and listen again
        had_wake, remainder = wakeword.strip_wake_phrase(user_text)
        if had_wake and not remainder:
            if attempt == 0:
                logger.info("Wake-only utterance during listen; chime and listen again.")
                wakeword.play_chime(block=True)
                effective_follow_up = False
                continue
            return False, False, None

        cmd_to_run = remainder if had_wake else user_text
        return _handle_command_text(cmd_to_run, full_text=user_text)

    return False, False, None


TEST_CMD_PATH = PROJECT_ROOT / "state" / "test_command.txt"


def _test_command_watcher() -> None:
    """Debug hook: a line written to state/test_command.txt runs as if it were spoken."""
    while _running:
        time.sleep(1.0)
        try:
            if TEST_CMD_PATH.exists():
                text = TEST_CMD_PATH.read_text(encoding="utf-8").strip()
                TEST_CMD_PATH.unlink()
                if text:
                    logger.info("Test command: '%s'", text)
                    hud.send("thinking", text=text)
                    brain.turn_begin()
                    process_query(text)
                    _log_timing()
                    hud.send("done")
        except Exception as exc:
            logger.error("Test command failed: %s", exc, exc_info=True)


def _check_accessibility() -> None:
    """Typing/clicking (WhatsApp send, Apple Music play, brightness) needs Accessibility for Friday.app."""
    try:
        out = subprocess.run(["osascript", "-e", 'tell application "System Events" to get UI elements enabled'],
                             capture_output=True, text=True, timeout=8).stdout.strip()
    except Exception:
        out = ""
    if out == "true":
        logger.info("Accessibility: granted.")
        return
    logger.warning("Accessibility NOT granted to Friday: sending WhatsApp, pressing play and brightness will fail.")
    time.sleep(6)  # after the greeting
    subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"], capture_output=True)
    voice.speak("Lakshya, I need Accessibility permission to type, click and send messages for you. "
                "I've opened the settings. Please switch Friday on.", block=True)


def run_loop() -> None:
    """Main application loop."""
    global _running, _mic_paused

    if not acquire_pid_lock():
        sys.exit(1)

    atexit.register(cleanup)
    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    logger.info("Starting FRIDAY main loop...")
    audio.get_stream()
    wakeword.get_vad()
    voice.get_kokoro()
    hud.start()
    hotkey.start()

    # Preload qwen2.5-coder:7b (keep_alive="60m", empty prompt) and warm contacts cache
    threading.Thread(
        target=brain.preload_model,
        kwargs={"warm_tools_cache": True},
        daemon=True,
        name="OllamaPreloadThread",
    ).start()
    threading.Thread(
        target=contacts.get_contacts,
        daemon=True,
        name="ContactsWarmupThread",
    ).start()

    print("=" * 50, flush=True)
    print("  FRIDAY Voice Assistant", flush=True)
    print("  Say 'Friday' to wake up.", flush=True)
    print("  Say 'stop' or 'that's all' to return to standby.", flush=True)
    print("  Say 'Friday, go to sleep' to pause microphone.", flush=True)
    print("  Press Ctrl+C to terminate.", flush=True)
    print("=" * 50, flush=True)

    # Start wake-from-sleep background monitor
    greeting.start_sleep_monitor()
    from jarvis.skills import controls

    controls.restore_alarms()
    threading.Thread(target=_check_accessibility, daemon=True, name="AccessibilityCheck").start()
    threading.Thread(target=_test_command_watcher, daemon=True, name="TestCommandWatcher").start()

    # Initial time-aware login greeting (supports barge-in)
    barge_after_greet = _run_with_barge_in(
        lambda: greeting.greet("login", speak_output=True)
    )

    pending_cmd: str | None = barge_after_greet if barge_after_greet else None

    while _running:
        try:
            if _mic_paused:
                # Privacy mode: only listen for 'Friday, wake up' (or F5)
                if hotkey.wake_event.is_set():
                    _mic_paused = False
                    logger.info("Privacy mode ended by F5.")
                    continue
                wav_path = listen.listen(timeout_seconds=5.0, is_follow_up=False, stop_event=hotkey.wake_event)
                if wav_path is not None:
                    try:
                        text = stt.transcribe(wav_path)
                    finally:
                        try:
                            if wav_path.exists():
                                wav_path.unlink()
                        except Exception:
                            pass

                    clean = text.lower().strip().rstrip(".!?")
                    if clean in WAKE_PHRASES:
                        _mic_paused = False
                        logger.info("Voice privacy mode disabled by user.")
                        voice.speak("I am awake and listening, sir.", block=True)
                continue

            if pending_cmd:
                in_conversation = True
                is_follow_up = False
                next_cmd: str | None = pending_cmd
                next_full: str | None = pending_cmd
                pending_cmd = None
            else:
                logger.info("Waiting for wake word 'Friday'...")
                wake_res = wakeword.wait_for_wake(stop_event=hotkey.wake_event)
                if wake_res is None and hotkey.wake_event.is_set():
                    wake_res = {"wake": True, "quick_text": "[F5]", "full_text": "", "command": "", "decision_ms": 0.0}
                hotkey.wake_event.clear()
                if wake_res is None or not _running:
                    continue

                command = wake_res.get("command", "").strip()
                full_text = wake_res.get("full_text", "").strip()
                print(
                    f"\n[WAKE] '{wake_res.get('quick_text', '')}' -> "
                    f"command='{command}' ({wake_res.get('decision_ms', 0.0):.0f} ms)",
                    flush=True,
                )

                _tm.clear()
                _tm["wake_ms"] = float(wake_res.get("decision_ms", 0.0))
                if command:
                    # One-shot command included with wake word: execute directly without chime
                    in_conversation = True
                    is_follow_up = False
                    next_cmd = command
                    next_full = full_text
                else:
                    # Only "Friday" was said -> chime + HUD, then listen immediately
                    hud.send("listening", text="Listening…")
                    wakeword.play_chime(block=False)
                    in_conversation = True
                    is_follow_up = False
                    next_cmd = None
                    next_full = None

            hotkey.set_busy(True)
            while in_conversation and _running and not _mic_paused and not hotkey.cancel_event.is_set():
                continue_flow, should_exit, barge_cmd = run_conversation_turn(
                    is_follow_up=is_follow_up,
                    initial_command=next_cmd,
                    initial_full_text=next_full,
                )
                if should_exit:
                    _running = False
                    break
                in_conversation = continue_flow
                next_cmd = barge_cmd
                next_full = barge_cmd
                is_follow_up = barge_cmd is None

            hud.send("done")
            hotkey.set_busy(False)
            hotkey.wake_event.clear()  # an F5 press that closed FRIDAY must not immediately re-open her
            logger.info("Returning to wake word standby mode.")

        except KeyboardInterrupt:
            print("\nExiting FRIDAY...", flush=True)
            break
        except Exception as exc:
            logger.error("Unexpected error in main loop: %s", exc, exc_info=True)
            hotkey.set_busy(False)
            hud.send("done")
            time.sleep(1.0)

    cleanup()


if __name__ == "__main__":
    run_loop()
