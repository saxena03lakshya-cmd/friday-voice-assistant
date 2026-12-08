"""Voice output module for MINI-JARVIS / FRIDAY.

Uses Kokoro ONNX for local neural voice synthesis with a persistent
sounddevice.OutputStream (24 kHz, float32) fed from a producer-consumer queue
for continuous, click-free playback with precise sentence-boundary timing.
Falls back to macOS `say -v <say_voice>`.
"""

import queue
import re
import subprocess
import sys
import threading
import time
from typing import Any

import numpy as np
import sounddevice as sd

from jarvis import hud
from jarvis.config import MODELS_DIR, get_config, get_logger

last_speak_call: float = 0.0  # perf_counter of the latest speak() (for TIMING logs)

logger = get_logger("voice")

# Module singletons
_kokoro_instance: Any = None
_kokoro_load_failed: bool = False
_active_say_process: subprocess.Popen | None = None
_producer_thread: threading.Thread | None = None
_is_speaking_event = threading.Event()
_interrupted_event = threading.Event()
_last_speak_end: float = 0.0
_speak_state_lock = threading.Lock()


def was_interrupted() -> bool:
    """Return True if the last speech was interrupted by user barge-in."""
    return _interrupted_event.is_set()


def clear_interrupted() -> None:
    """Reset user barge-in interruption flag."""
    _interrupted_event.clear()


def _mark_speaking_start() -> None:
    with _speak_state_lock:
        _is_speaking_event.set()


def _mark_speaking_end() -> None:
    global _last_speak_end
    with _speak_state_lock:
        if _is_speaking_event.is_set():
            _is_speaking_event.clear()
            _last_speak_end = time.monotonic()
            hud.send("speak_end", level=0.0)


def is_speaking() -> bool:
    """Return True while FRIDAY is actively synthesizing or playing speech."""
    return _is_speaking_event.is_set()


def last_speak_end_time() -> float:
    """Return monotonic timestamp when FRIDAY last finished speaking (0.0 if never)."""
    with _speak_state_lock:
        return _last_speak_end


def in_echo_guard(guard_seconds: float = 0.4) -> bool:
    """Return True while speaking or within `guard_seconds` after speech ends."""
    with _speak_state_lock:
        if _is_speaking_event.is_set():
            return True
        if _last_speak_end <= 0.0:
            return False
        return (time.monotonic() - _last_speak_end) < guard_seconds

# Number pronunciation tables for time normalization
NUM_WORDS_SMALL = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
]
TENS = ["", "", "twenty", "thirty", "forty", "fifty"]


def _int_to_words_60(n: int) -> str:
    """Convert an integer between 0 and 59 to spoken words."""
    if 0 <= n < 20:
        return NUM_WORDS_SMALL[n]
    tens_val = n // 10
    rem = n % 10
    if rem == 0:
        return TENS[tens_val]
    return f"{TENS[tens_val]}-{NUM_WORDS_SMALL[rem]}"


def _replace_time_ampm(m: re.Match) -> str:
    """Expand time strings with AM/PM like '12:55 AM' -> 'twelve fifty-five A M'."""
    hour = int(m.group(1))
    minute = int(m.group(2))
    period = m.group(3).upper() if m.group(3) else ""

    h_str = _int_to_words_60(hour)
    if minute == 0:
        m_str = ""
    elif minute < 10:
        m_str = f"oh {NUM_WORDS_SMALL[minute]}"
    else:
        m_str = _int_to_words_60(minute)

    parts = [h_str]
    if m_str:
        parts.append(m_str)
    if period:
        # Separate letters so TTS pronounces "A M" rather than the word "am"
        parts.append(" ".join(list(period)))
    return " ".join(parts)


def normalize_text_for_speech(text: str) -> str:
    """Normalize text before TTS synthesis: expand times, units, strip markdown/emojis/URLs."""
    if not text:
        return ""

    # Strip URLs
    text = re.sub(r"https?://\S+|www\.\S+", "", text)

    # Markdown links: [anchor](url) -> anchor
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)

    # Strip Markdown syntax characters: *, _, #, `, ~, >
    text = re.sub(r"[*_#`~>]", " ", text)

    # Expand times with AM/PM: 12:55 AM -> twelve fifty-five A M
    text = re.sub(r"\b(\d{1,2}):(\d{2})\s*(am|pm|AM|PM)\b", _replace_time_ampm, text)

    # Units: °C, °F, ° -> degrees
    text = re.sub(r"°[CF]?\b|°", " degrees", text)

    # Units: % -> percent
    text = re.sub(r"%", " percent", text)

    # Strip emojis and miscellaneous symbols
    text = re.sub(r"[\U00010000-\U0010ffff]", "", text)
    text = re.sub(r"[\u2600-\u27bf]", "", text)

    # Clean multiple spaces while preserving single newlines
    lines = []
    for line in text.split("\n"):
        cleaned = re.sub(r"[ \t]+", " ", line).strip()
        lines.append(cleaned)
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_text(text: str) -> list[tuple[str, float]]:
    """Chunk text for synthesis.

    Rules:
    - Paragraph breaks get 250 ms pause.
    - Sentence ends (.!?) get 120 ms pause.
    - Very first chunk emits the first sentence immediately for low latency.
    - Subsequent sentences merge until accumulated chunk length >= 80 characters.
    - Never split mid-sentence.
    """
    text = text.strip()
    if not text:
        return []

    # Split by paragraph boundaries
    paragraphs = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    if not paragraphs:
        return []

    chunks: list[tuple[str, float]] = []
    current_acc: list[str] = []
    is_first_chunk = True

    for p_idx, para in enumerate(paragraphs):
        is_last_para = (p_idx == len(paragraphs) - 1)
        raw_sentences = re.split(r"(?<=[.!?])\s+", para)
        sentences = [s.strip() for s in raw_sentences if s.strip()]

        for s_idx, sentence in enumerate(sentences):
            is_last_sentence_in_para = (s_idx == len(sentences) - 1)

            if is_first_chunk:
                # Fast first audio: emit first sentence immediately
                pause = 250.0 if (is_last_sentence_in_para and not is_last_para) else 120.0
                chunks.append((sentence, pause))
                is_first_chunk = False
            else:
                current_acc.append(sentence)
                acc_len = sum(len(s) for s in current_acc) + len(current_acc) - 1

                # Merge until >= 80 characters or paragraph boundary
                if acc_len >= 80 or is_last_sentence_in_para:
                    pause = 250.0 if (is_last_sentence_in_para and not is_last_para) else 120.0
                    chunks.append((" ".join(current_acc), pause))
                    current_acc = []

    if current_acc:
        chunks.append((" ".join(current_acc), 120.0))

    return chunks


def post_process_chunk(
    samples: np.ndarray, sr: int = 24000, pause_ms: float = 120.0
) -> np.ndarray:
    """Trim leading/trailing silence (< 0.005), apply 10 ms fade in/out, and append exact pause."""
    if len(samples) == 0:
        return samples

    # 1. Trim leading and trailing silence where abs(amplitude) < 0.005
    nonzero = np.where(np.abs(samples) >= 0.005)[0]
    if len(nonzero) == 0:
        return np.zeros(int(sr * pause_ms / 1000.0), dtype=np.float32)

    start_idx = nonzero[0]
    end_idx = nonzero[-1] + 1
    trimmed = samples[start_idx:end_idx].copy()

    # 2. Apply 10 ms linear fade-in and fade-out to prevent clicks
    fade_len = int(sr * 0.010)  # 240 samples at 24 kHz
    if len(trimmed) > 2 * fade_len:
        fade_in = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
        fade_out = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
        trimmed[:fade_len] *= fade_in
        trimmed[-fade_len:] *= fade_out
    elif len(trimmed) > 0:
        half = len(trimmed) // 2
        trimmed[:half] *= np.linspace(0.0, 1.0, half, dtype=np.float32)
        trimmed[half:] *= np.linspace(1.0, 0.0, len(trimmed) - half, dtype=np.float32)

    # 3. Append intended pause silence
    silence_len = int(sr * pause_ms / 1000.0)
    silence = np.zeros(silence_len, dtype=np.float32)
    return np.concatenate([trimmed, silence])


def get_kokoro() -> Any | None:
    """Lazy-load, pre-warm, and return the Kokoro ONNX singleton."""
    global _kokoro_instance, _kokoro_load_failed
    if _kokoro_instance is not None:
        return _kokoro_instance
    if _kokoro_load_failed:
        return None

    try:
        from kokoro_onnx import Kokoro

        model_path = MODELS_DIR / "kokoro-v1.0.int8.onnx"
        voices_path = MODELS_DIR / "voices-v1.0.bin"

        if not model_path.exists() or not voices_path.exists():
            logger.warning(
                "Kokoro model files missing at %s or %s", model_path, voices_path
            )
            _kokoro_load_failed = True
            return None

        logger.info("Loading Kokoro ONNX model from %s...", model_path)
        inst = Kokoro(str(model_path), str(voices_path))

        # Pre-warm Kokoro with silent dummy synthesis
        cfg = get_config().get("voice", {})
        voice_name = cfg.get("kokoro_voice", "af_heart")
        speed = float(cfg.get("speed", 0.95))
        lang = cfg.get("kokoro_lang", "en-us")

        inst.create(".", voice=voice_name, speed=speed, lang=lang)
        logger.info("Kokoro ONNX pre-warmed successfully.")

        _kokoro_instance = inst
        return _kokoro_instance
    except Exception as exc:
        logger.error("Failed to load Kokoro ONNX: %s", exc, exc_info=True)
        _kokoro_load_failed = True
        return None


class _DoneMarker:
    """Sentinel indicating that synthesis and queuing for an utterance is complete."""

    def __init__(self, event: threading.Event, update_speaking: bool = True) -> None:
        self.event = event
        self.update_speaking = update_speaking


class PersistentPlaybackEngine:
    """Persistent output stream manager running on a dedicated playback thread."""

    def __init__(self, sample_rate: int = 24000) -> None:
        self.sample_rate = sample_rate
        self.queue: queue.Queue[tuple[np.ndarray, float] | _DoneMarker | None] = (
            queue.Queue()
        )
        self.stop_event = threading.Event()
        self.stream: sd.OutputStream | None = None
        self.worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self.playback_records: list[tuple[float, float, float, float]] = []
        self._ensure_started()

    def _ensure_started(self) -> None:
        with self._lock:
            if self.worker is None or not self.worker.is_alive():
                self.stop_event.clear()
                try:
                    self.stream = sd.OutputStream(
                        samplerate=self.sample_rate, channels=1, dtype="float32"
                    )
                    self.stream.start()
                except Exception as exc:
                    logger.error("Failed to start sounddevice OutputStream: %s", exc)
                    self.stream = None

                self.worker = threading.Thread(
                    target=self._loop, daemon=True, name="VoicePlaybackThread"
                )
                self.worker.start()

    def _loop(self) -> None:
        slice_size = 1200  # 50 ms slices at 24000 Hz for responsive interruption
        while True:
            try:
                item = self.queue.get()
            except Exception:
                break

            if item is None:
                break

            if isinstance(item, _DoneMarker):
                if item.update_speaking:
                    _mark_speaking_end()
                item.event.set()
                continue

            samples, pause_ms = item
            if len(samples) == 0:
                continue

            t_start = time.perf_counter()
            offset = 0
            stopped = False
            while offset < len(samples):
                if self.stop_event.is_set():
                    stopped = True
                    break
                slice_end = min(offset + slice_size, len(samples))
                chunk_slice = samples[offset:slice_end]

                if self.stream is not None and self.stream.active:
                    try:
                        hud.level(min(1.0, float(np.sqrt(np.mean(chunk_slice ** 2))) * 6.0))
                        self.stream.write(chunk_slice)
                    except Exception as exc:
                        logger.error("Error writing audio slice: %s", exc)
                        break
                offset = slice_end

            t_end = time.perf_counter()
            self.playback_records.append(
                (t_start, t_end, pause_ms, len(samples) / float(self.sample_rate))
            )

            if stopped and self.stream is not None and self.stream.active:
                # Flush with brief silence slice
                try:
                    self.stream.write(np.zeros(slice_size, dtype=np.float32))
                except Exception:
                    pass

    def stop(self) -> None:
        """Clear queue and stop active playback immediately."""
        self.stop_event.set()
        while not self.queue.empty():
            try:
                item = self.queue.get_nowait()
                if isinstance(item, _DoneMarker):
                    item.event.set()
            except queue.Empty:
                break

    def reset_stop(self) -> None:
        self.stop_event.clear()

    def close(self) -> None:
        self.stop()
        self.queue.put(None)
        if self.worker and self.worker.is_alive():
            self.worker.join(timeout=0.5)
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None


_engine_instance: PersistentPlaybackEngine | None = None
_engine_lock = threading.Lock()


def get_playback_engine() -> PersistentPlaybackEngine:
    """Get or create the singleton persistent playback engine."""
    global _engine_instance
    with _engine_lock:
        if _engine_instance is None:
            _engine_instance = PersistentPlaybackEngine(sample_rate=24000)
        else:
            _engine_instance._ensure_started()
        return _engine_instance


def stop(interrupted: bool = False) -> None:
    """Interrupt any ongoing speech immediately, clear queue, and output silence."""
    global _active_say_process, _producer_thread
    if interrupted:
        _interrupted_event.set()
    engine = get_playback_engine()
    engine.stop()

    # Terminate say process if running
    if _active_say_process is not None:
        try:
            if _active_say_process.poll() is None:
                _active_say_process.terminate()
        except Exception as exc:
            logger.debug("Error terminating say process: %s", exc)
        _active_say_process = None

    if _producer_thread is not None and _producer_thread.is_alive():
        if _producer_thread != threading.current_thread():
            _producer_thread.join(timeout=0.2)
    _producer_thread = None
    _mark_speaking_end()


def play_samples(samples: np.ndarray, block: bool = True) -> None:
    """Play raw 24 kHz float32 audio samples on the persistent output stream (e.g., chimes)."""
    if len(samples) == 0:
        return
    engine = get_playback_engine()
    engine.reset_stop()
    done_event = threading.Event()
    engine.queue.put((samples.astype(np.float32), 0.0))
    engine.queue.put(_DoneMarker(done_event, update_speaking=False))
    if block:
        done_event.wait()


def _speak_say(text: str, say_voice: str, block: bool) -> None:
    """Fallback speech using macOS `say` command."""
    global _active_say_process
    cmd = ["say", "-v", say_voice, text]
    logger.info("Speaking via fallback `say -v %s`: %s", say_voice, text)
    try:
        _mark_speaking_start()
        proc = subprocess.Popen(cmd)
        _active_say_process = proc
        if block:
            while proc.poll() is None:
                engine = get_playback_engine()
                if engine.stop_event.is_set():
                    proc.terminate()
                    break
                time.sleep(0.05)
            _mark_speaking_end()
        else:
            def _wait_say() -> None:
                proc.wait()
                _mark_speaking_end()
            threading.Thread(target=_wait_say, daemon=True).start()
    except Exception as exc:
        _mark_speaking_end()
        logger.error("Fallback say failed: %s", exc)


def speak(text: str, block: bool = True) -> None:
    """Speak text aloud using Kokoro ONNX, falling back to macOS `say`.

    Args:
        text: Spoken text string.
        block: If True, blocks until all speech finishes. If False, runs in background.
    """
    global _active_say_process, _producer_thread
    if not text or not text.strip():
        return
    from jarvis import hotkey

    if hotkey.cancel_event.is_set():  # F5 closed FRIDAY mid-turn: stay quiet
        return

    # 1. Normalize text before synthesis
    normalized = normalize_text_for_speech(text)
    if not normalized:
        return

    # Stop any ongoing speech
    stop()
    engine = get_playback_engine()
    engine.reset_stop()
    _mark_speaking_start()
    global last_speak_call
    last_speak_call = time.perf_counter()
    hud.send("speaking", text=text)

    cfg = get_config()
    voice_cfg = cfg.get("voice", {})
    engine_name = voice_cfg.get("engine", "kokoro")
    kokoro_voice = voice_cfg.get("kokoro_voice", "af_heart")
    speed = float(voice_cfg.get("speed", 0.95))
    kokoro_lang = voice_cfg.get("kokoro_lang", "en-us")
    say_voice = voice_cfg.get("say_voice", "Daniel")

    if engine_name == "kokoro":
        kokoro_inst = get_kokoro()
        if kokoro_inst is not None:
            chunks = chunk_text(normalized)
            done_event = threading.Event()

            def producer() -> None:
                try:
                    for chunk_str, pause_ms in chunks:
                        if engine.stop_event.is_set():
                            break
                        samples, sr = kokoro_inst.create(
                            chunk_str,
                            voice=kokoro_voice,
                            speed=speed,
                            lang=kokoro_lang,
                        )
                        if engine.stop_event.is_set():
                            break
                        processed = post_process_chunk(
                            samples, sr=sr, pause_ms=pause_ms
                        )
                        engine.queue.put((processed, pause_ms))
                except Exception as exc:
                    logger.error("Error in Kokoro synthesis: %s", exc)
                    # If stopped or failed, fallback to say if nothing produced
                    if not engine.stop_event.is_set():
                        _speak_say(normalized, say_voice, block=True)
                finally:
                    engine.queue.put(_DoneMarker(done_event))

            _producer_thread = threading.Thread(
                target=producer, daemon=True, name="VoiceSynthesisThread"
            )
            _producer_thread.start()

            if block:
                done_event.wait()
                if _producer_thread.is_alive():
                    _producer_thread.join(timeout=0.5)
            return

    # Fallback to macOS `say`
    if block:
        _speak_say(normalized, say_voice, block=True)
    else:
        _producer_thread = threading.Thread(
            target=_speak_say, args=(normalized, say_voice, True), daemon=True
        )
        _producer_thread.start()


if __name__ == "__main__":
    print("=== Testing jarvis.voice Phase 8 ===")
    test_phrase = (
        " ".join(sys.argv[1:])
        if len(sys.argv) > 1
        else (
            "Good evening, sir. "
            "All core operating subsystems have been successfully initialized and fully verified. "
            "The neural voice engine is streaming directly through a persistent output stream with zero latency. "
            "Please let me know how I may assist you tonight."
        )
    )

    print(f"Original text: '{test_phrase}'")
    normalized = normalize_text_for_speech(test_phrase)
    print(f"Normalized text: '{normalized}'")

    engine = get_playback_engine()
    engine.playback_records.clear()

    t0 = time.perf_counter()
    speak(test_phrase, block=True)
    total_time = time.perf_counter() - t0
    print(f"\nSpeech completed in {total_time:.2f}s.")

    records = engine.playback_records
    print(f"Total chunks played: {len(records)}")
    for i, rec in enumerate(records):
        print(f"  Chunk {i+1}: duration={rec[3]:.3f}s, playback took {rec[1]-rec[0]:.3f}s")

    gaps_passed = True
    for i in range(len(records) - 1):
        gap_ms = (records[i+1][0] - records[i][1]) * 1000.0
        print(f"  Gap between chunk {i+1} and chunk {i+2}: {gap_ms:.3f} ms (target: < 150 ms beyond pause)")
        if gap_ms >= 150.0:
            gaps_passed = False

    if gaps_passed and len(records) >= 3:
        print("\nPASS: 4-sentence reply played as continuous stream with gap < 150 ms beyond intended pause!")
    elif gaps_passed:
        print("\nPASS: Speech played with gap < 150 ms beyond intended pause!")
    else:
        print("\nFAIL: One or more chunk gaps exceeded 150 ms.")
        sys.exit(1)
