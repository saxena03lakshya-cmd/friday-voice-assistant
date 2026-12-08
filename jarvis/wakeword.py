"""Wake word detection module for FRIDAY (mini-jarvis package).

Implements transcript-based wake detection for "Friday":
1. Runs Silero VAD (onnxruntime on silero_vad.onnx) over 16 kHz mono audio blocks
   with a 300 ms pre-roll, 0.7 s silence cutoff, and 12 s max segment length.
2. Ignores segments with active speech shorter than 0.25 s.
3. Quick-checks the first 1.5 s (+ pre-roll) in a worker thread using
   ggml-tiny.en-q5_1.bin (--prompt "Friday."), logging every quick transcript at DEBUG.
4. Checks whether the cleaned transcript starts with (<= 1 word in, fuzzy)
   a configured wake phrase ("friday", "hey friday", "ok friday", etc.).
5. On wake, transcribes the whole segment with ggml-small.en-q5_1.bin, strips the
   leading wake phrase, and returns the WakeResult (including any trailing command).
6. Also provides monitor_barge_in() to interrupt FRIDAY if "Friday" / "Friday stop"
   is spoken while she is speaking.
"""

from collections import deque
import importlib.util
from pathlib import Path
import queue
import re
import tempfile
import threading
import time
from typing import Any

import numpy as np
import onnxruntime as ort
import soundfile as sf

from jarvis.audio import clear_queue, get_queue, get_stream, stop_stream, subscribe, unsubscribe
from jarvis.config import MODELS_DIR, get_config, get_logger
from jarvis import hud, stt, voice

logger = get_logger("wakeword")

SAMPLE_RATE = 16000
BLOCK_SIZE = 1280  # 80 ms at 16 kHz
BLOCK_DURATION = BLOCK_SIZE / SAMPLE_RATE
SUBFRAME_SIZE = 640  # 40 ms Silero VAD frame
SUBFRAME_DURATION = SUBFRAME_SIZE / SAMPLE_RATE

PRE_ROLL_SECONDS = 0.30
PRE_ROLL_SAMPLES = int(SAMPLE_RATE * PRE_ROLL_SECONDS)  # 4800 samples
SILENCE_END_SECONDS = 0.50
MAX_SEGMENT_SECONDS = 12.0
MIN_SPEECH_SECONDS = 0.25
QUICK_CHECK_SECONDS = 1.50
EARLY_CHECK_SECONDS = 1.0  # check 'Friday' while the user is still talking -> HUD appears instantly
VAD_THRESHOLD = 0.45
COOLDOWN_SECONDS = 1.5

DEFAULT_WAKE_ALIASES = [
    "ok friday",
    "okay friday",
    "hey friday",
    "fri day",
    "fry day",
    "friday's",
    "fridays",
    "frieda",
    "frida",
    "friday",
]

BARGE_IN_STOP_WORDS = {
    "",
    "stop",
    "quiet",
    "silence",
    "shut up",
    "never mind",
    "nevermind",
    "cancel",
    "pause",
    "wait",
}


def _find_silero_vad_path() -> Path:
    """Locate silero_vad.onnx without importing heavy openwakeword modules."""
    local_candidate = MODELS_DIR / "silero_vad.onnx"
    if local_candidate.exists():
        return local_candidate

    spec = importlib.util.find_spec("openwakeword")
    if spec and spec.submodule_search_locations:
        for base in spec.submodule_search_locations:
            candidate = Path(base) / "resources" / "models" / "silero_vad.onnx"
            if candidate.exists():
                return candidate

    raise FileNotFoundError("silero_vad.onnx not found in models/ or openwakeword package")


class SileroVAD:
    """Lightweight onnxruntime wrapper around silero_vad.onnx."""

    def __init__(self, model_path: Path | None = None, threshold: float = VAD_THRESHOLD) -> None:
        self.model_path = model_path if model_path is not None else _find_silero_vad_path()
        self.threshold = threshold

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(self.model_path),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        self._sr = np.array(SAMPLE_RATE, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        """Reset LSTM hidden states."""
        self._h = np.zeros((2, 1, 64), dtype=np.float32)
        self._c = np.zeros((2, 1, 64), dtype=np.float32)

    def reset_states(self) -> None:
        """Alias for reset()."""
        self.reset()

    def predict_subframes(self, chunk_int16: np.ndarray) -> list[float]:
        """Return Silero speech probability for each 40 ms (640-sample) subframe."""
        if len(chunk_int16) == 0:
            return []

        probs: list[float] = []
        n = len(chunk_int16)
        step = SUBFRAME_SIZE if n >= SUBFRAME_SIZE and n % SUBFRAME_SIZE == 0 else n
        for idx in range(0, n, step):
            sub = (chunk_int16[idx : idx + step].astype(np.float32) / 32767.0)[None, :]
            out, self._h, self._c = self.session.run(
                None,
                {"input": sub, "sr": self._sr, "h": self._h, "c": self._c},
            )
            probs.append(float(out[0][0]))
        return probs

    def predict(self, chunk_int16: np.ndarray) -> float:
        """Return max speech probability across the chunk."""
        probs = self.predict_subframes(chunk_int16)
        return max(probs) if probs else 0.0


_vad_instance: SileroVAD | None = None
_vad_lock = threading.Lock()
_last_trigger_time: float = 0.0


def get_vad() -> SileroVAD:
    """Lazy-load and return the singleton SileroVAD instance."""
    global _vad_instance
    with _vad_lock:
        if _vad_instance is None:
            logger.info("Initializing Silero VAD from %s...", _find_silero_vad_path())
            _vad_instance = SileroVAD()
            logger.info("Silero VAD initialized successfully.")
        return _vad_instance


def get_model() -> SileroVAD:
    """Compatibility alias returning the singleton SileroVAD instance."""
    return get_vad()


def reset() -> None:
    """Reset VAD internal state."""
    get_vad().reset()


def play_chime(block: bool = True) -> None:
    """Generate and play a soft 120 ms sine blip chime via the persistent voice stream."""
    duration = 0.12  # 120 ms
    sr = 24000
    t = np.linspace(0, duration, int(sr * duration), endpoint=False)
    freq = 880.0
    envelope = np.sin(np.pi * t / duration) ** 2
    tone = (0.2 * np.sin(2 * np.pi * freq * t) * envelope).astype(np.float32)

    try:
        voice.play_samples(tone, block=block)
    except Exception as exc:
        logger.warning("Could not play chime: %s", exc)


def _edit_distance(a: str, b: str) -> int:
    """Compute Levenshtein edit distance between two short strings."""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > 2:
        return 3
    dp = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        new_dp = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            new_dp.append(min(new_dp[-1] + 1, dp[j] + 1, dp[j - 1] + cost))
        dp = new_dp
    return dp[-1]


def _get_wake_phrases() -> list[str]:
    """Build ordered list of wake phrases from config plus fuzzy phonetic variants."""
    cfg_words = get_config().get("wake", {}).get("words", ["friday", "hey friday", "ok friday"])
    combined: list[str] = []
    seen: set[str] = set()
    for w in list(cfg_words) + DEFAULT_WAKE_ALIASES:
        norm = re.sub(r"[^\w'\s]", "", str(w).lower()).strip()
        if norm and norm not in seen:
            seen.add(norm)
            combined.append(norm)
    # Longest phrases first so "hey friday" strips completely instead of leaving "hey"
    combined.sort(key=lambda s: len(s.split()), reverse=True)
    return combined


# Words people (or whisper) put before "Friday": "hey", "hi", "ok", and mishearings like "a higher Friday"
_WAKE_PREFIX = {
    "hey", "hi", "hello", "ok", "okay", "a", "ah", "oh", "uh", "um", "hmm", "yo", "hai", "hay", "high", "higher",
    "hire", "and", "so", "well", "the", "o", "k", "eh", "yeah", "please", "dear", "my",
}


def _is_friday_word(word: str) -> bool:
    w = word.strip("'").lower()
    if w.endswith("'s"):
        w = w[:-2]
    return len(w) >= 4 and _edit_distance(w, "friday") <= (1 if len(w) < 6 else 2)


def _match_wake_tokens(tokens: list[str], wake_phrases: list[str]) -> tuple[bool, int]:
    """True if the utterance starts with FRIDAY, allowing up to 3 filler words before it.

    "Friday", "Hey Friday", "a higher Friday", "fry day", "Fridey" match;
    "see you on Friday" does not (only filler words may precede the name).
    Returns (matched, end_token_index_exclusive).
    """
    if not tokens:
        return False, 0
    for start_idx in range(0, 4):
        if start_idx >= len(tokens):
            break
        if start_idx > 0 and tokens[start_idx - 1] not in _WAKE_PREFIX:
            break  # a real (non-filler) word came first -> Friday is not being addressed
        for phrase in wake_phrases:
            p_words = phrase.split()
            n = len(p_words)
            if tokens[start_idx : start_idx + n] == p_words:
                return True, start_idx + n
        if _is_friday_word(tokens[start_idx]):
            return True, start_idx + 1
        if start_idx + 1 < len(tokens) and _edit_distance(tokens[start_idx] + tokens[start_idx + 1], "friday") <= 1:
            return True, start_idx + 2  # "fry day", "fri day", "free day"
    return False, 0


def _near_wake(text: str) -> bool:
    """Loose test: did tiny maybe mishear 'Friday'? (then small.en double-checks)."""
    toks = re.sub(r"[^\w'\s]", " ", text.lower()).split()[:5]
    for i, t in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if t.startswith("fr") or t.endswith("day") or "rida" in t or "ryda" in t:
            return True
        if (len(t) >= 4 and _edit_distance(t, "friday") <= 2) or (nxt and len(t + nxt) >= 5 and _edit_distance(t + nxt, "friday") <= 2):
            return True
    return False


def is_wake_match(text: str, wake_words: list[str] | None = None) -> bool:
    """Return True if transcript begins (<= 1 word in) with a FRIDAY wake phrase."""
    cleaned = stt.clean_transcription(text)
    if not cleaned:
        return False
    lowered = re.sub(r"[^\w'\s]", " ", cleaned.lower())
    tokens = lowered.split()
    phrases = wake_words if wake_words is not None else _get_wake_phrases()
    matched, _ = _match_wake_tokens(tokens, phrases)
    return matched


def strip_wake_phrase(text: str, wake_words: list[str] | None = None) -> tuple[bool, str]:
    """Strip leading wake phrase + punctuation if present.

    Returns:
        (matched, remaining_command_text)
    """
    cleaned = stt.clean_transcription(text)
    if not cleaned:
        return False, ""

    # Tokenize keeping character spans so we can slice original casing cleanly
    word_matches = list(re.finditer(r"[A-Za-z0-9']+", cleaned))
    tokens = [m.group(0).lower() for m in word_matches]
    phrases = wake_words if wake_words is not None else _get_wake_phrases()

    matched, end_tok_idx = _match_wake_tokens(tokens, phrases)
    if not matched:
        return False, cleaned

    end_char_idx = word_matches[end_tok_idx - 1].end()
    remainder = cleaned[end_char_idx:].lstrip(" \t\r\n,.;:!?-—\"'")
    return True, remainder.strip()


class SpeechSegmenter:
    """Segments 16 kHz audio chunks using Silero VAD with pre-roll and silence cutoff."""

    def __init__(
        self,
        vad: SileroVAD,
        pre_roll_samples: int = PRE_ROLL_SAMPLES,
        silence_seconds: float = SILENCE_END_SECONDS,
        max_seconds: float = MAX_SEGMENT_SECONDS,
        min_speech_seconds: float = MIN_SPEECH_SECONDS,
    ) -> None:
        self.vad = vad
        self.pre_roll_blocks = max(1, int(np.ceil(pre_roll_samples / BLOCK_SIZE)))
        self.pre_roll_samples = pre_roll_samples
        self.silence_blocks_needed = max(1, int(round(silence_seconds / BLOCK_DURATION)))
        self.max_blocks = max(1, int(round(max_seconds / BLOCK_DURATION)))
        self.min_speech_subframes = max(1, int(round(min_speech_seconds / SUBFRAME_DURATION)))
        self.reset()

    def reset(self) -> None:
        self.vad.reset()
        self.pre_roll: deque[np.ndarray] = deque(maxlen=self.pre_roll_blocks)
        self.active_chunks: list[np.ndarray] = []
        self.in_speech = False
        self.silence_blocks = 0
        self.first_speech_subframe: int | None = None
        self.last_speech_subframe: int = -1
        self.last_speech_block: int = -1
        self.total_subframes = 0
        self.last_vad_prob: float = 0.0

    def partial_seconds(self) -> float:
        return len(self.active_chunks) * BLOCK_DURATION if self.in_speech else 0.0

    def partial_audio(self) -> np.ndarray:
        return np.concatenate(self.active_chunks) if self.in_speech and self.active_chunks else np.empty(0, np.int16)

    def feed(self, chunk_int16: np.ndarray) -> np.ndarray | None:
        """Process one 80 ms chunk. Returns completed segment int16 array or None."""
        probs = self.vad.predict_subframes(chunk_int16)
        self.last_vad_prob = max(probs) if probs else 0.0
        speech_subframes = [i for i, p in enumerate(probs) if p >= self.vad.threshold]
        has_speech = len(speech_subframes) > 0

        if not self.in_speech:
            if has_speech:
                self.in_speech = True
                pre = (
                    np.concatenate(list(self.pre_roll))[-self.pre_roll_samples :]
                    if self.pre_roll
                    else np.empty(0, dtype=np.int16)
                )
                self.pre_roll.clear()
                self.active_chunks = [pre, chunk_int16] if len(pre) > 0 else [chunk_int16]
                self.total_subframes = len(probs)
                self.first_speech_subframe = speech_subframes[0]
                self.last_speech_subframe = speech_subframes[-1]
                self.last_speech_block = len(self.active_chunks) - 1
                self.silence_blocks = 0
            else:
                self.pre_roll.append(chunk_int16)
            return None

        # Currently inside speech segment
        self.active_chunks.append(chunk_int16)
        block_sub_base = self.total_subframes
        self.total_subframes += len(probs)

        if has_speech:
            self.last_speech_subframe = block_sub_base + speech_subframes[-1]
            self.last_speech_block = len(self.active_chunks) - 1
            self.silence_blocks = 0
        else:
            self.silence_blocks += 1

        # End on trailing silence or max duration
        if self.silence_blocks >= self.silence_blocks_needed or len(self.active_chunks) >= self.max_blocks:
            return self._finalize_segment()

        return None

    def flush(self) -> np.ndarray | None:
        """Finalize any in-progress speech segment (used on EOF for prerecorded WAVs)."""
        if not self.in_speech:
            return None
        return self._finalize_segment()

    def _finalize_segment(self) -> np.ndarray | None:
        first_sub = self.first_speech_subframe if self.first_speech_subframe is not None else 0
        speech_span_subs = self.last_speech_subframe - first_sub + 1
        active_dur = speech_span_subs * SUBFRAME_DURATION

        # Keep up to 2 trailing silence blocks (~160 ms) after last active speech block
        cutoff_block = min(len(self.active_chunks), self.last_speech_block + 3)
        segment = np.concatenate(self.active_chunks[:cutoff_block]) if cutoff_block > 0 else np.empty(0, dtype=np.int16)
        self.reset()

        if speech_span_subs < self.min_speech_subframes or len(segment) == 0:
            logger.debug("Ignored short speech segment (%.2fs < %.2fs).", active_dur, MIN_SPEECH_SECONDS)
            return None

        return segment


def _transcribe_array(
    audio_int16: np.ndarray,
    model_path: Path,
    prompt: str,
    log_level: str = "INFO",
) -> str:
    """Write int16 array to temporary WAV, run whisper-cli, and remove temp file."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        tmp_wav = Path(f.name)
    try:
        sf.write(str(tmp_wav), audio_int16, SAMPLE_RATE, subtype="PCM_16")
        return stt.transcribe(
            tmp_wav,
            model_path=model_path,
            prompt=prompt,
            log_level=log_level,
        )
    finally:
        tmp_wav.unlink(missing_ok=True)


_early_woken_at = 0.0  # monotonic time the mid-speech check heard "Friday" (valid for 2 s)


def _show_awake() -> None:
    hud.send("listening", text="Listening…")


def _early_check(partial: np.ndarray) -> None:
    """Mid-utterance check: if the first second says 'Friday', light the HUD now."""
    text = _transcribe_array(partial, model_path=stt.get_tiny_model_path(), prompt="Friday.", log_level="DEBUG")
    global _early_woken_at
    if is_wake_match(text):
        _early_woken_at = time.monotonic()
        _show_awake()
        logger.info("Early wake (mid-speech): '%s'", text)


def evaluate_segment(segment_int16: np.ndarray) -> dict[str, Any] | None:
    """Run tiny.en quick-check and, if woken, small.en full transcription on a segment."""
    t_start = time.perf_counter()
    global _early_woken_at
    if _early_woken_at and time.monotonic() - _early_woken_at < 2.0:
        _early_woken_at = 0.0
        full_text = _transcribe_array(
            segment_int16, model_path=stt.get_default_model_path(), prompt=stt.build_whisper_prompt(), log_level="INFO"
        )
        matched, command = strip_wake_phrase(full_text)
        return {"wake": True, "quick_text": "(early)", "full_text": full_text,
                "command": command if matched else (full_text if not is_wake_match(full_text) and len(full_text.split()) > 1 else ""),
                "decision_ms": (time.perf_counter() - t_start) * 1000.0}
    tiny_model = stt.get_tiny_model_path()

    # Quick-check first 1.5 s of speech (+ 0.3 s pre-roll = 1.8 s window)
    quick_samples = min(len(segment_int16), int((PRE_ROLL_SECONDS + QUICK_CHECK_SECONDS) * SAMPLE_RATE))
    quick_audio = segment_int16[:quick_samples]
    quick_text = _transcribe_array(
        quick_audio,
        model_path=tiny_model,
        prompt="Friday.",
        log_level="DEBUG",
    )
    decision_ms = (time.perf_counter() - t_start) * 1000.0
    logger.debug("Quick wake check (%.0f ms): '%s'", decision_ms, quick_text)

    if is_wake_match(quick_text):
        _show_awake()  # instant visual feedback; full transcription follows
    if not is_wake_match(quick_text):
        if not quick_text or not _near_wake(quick_text):
            return None
        # Near miss ("Good day", "Frank Deh"): confirm the opening with the accurate model before giving up
        confirm_text = _transcribe_array(
            segment_int16[: int(2.4 * SAMPLE_RATE)],
            model_path=stt.get_default_model_path(),
            prompt="Friday.",
            log_level="DEBUG",
        )
        logger.debug("Near-miss recheck: tiny='%s' small='%s'", quick_text, confirm_text)
        if not is_wake_match(confirm_text):
            return None
        _show_awake()
        quick_text = confirm_text

    # Full segment transcription with small.en + app/contact name hints
    full_text = _transcribe_array(
        segment_int16,
        model_path=stt.get_default_model_path(),
        prompt=stt.build_whisper_prompt(),
        log_level="INFO",
    )
    matched, command = strip_wake_phrase(full_text)
    if not matched:
        # Tiny matched wake phrase, small.en cleaned text should still strip cleanly or fall back
        _, command = strip_wake_phrase(quick_text)
        if not is_wake_match(full_text) and full_text:
            # If small.en didn't hear Friday at all, trust small.en and reject false positive
            logger.debug("Wake rejected by small.en verification: '%s'", full_text)
            return None

    return {
        "wake": True,
        "quick_text": quick_text,
        "full_text": full_text,
        "command": command,
        "decision_ms": decision_ms,
    }


def wait_for_wake(
    timeout: float | None = None,
    stop_event: threading.Event | None = None,
) -> dict[str, Any] | None:
    """Block until a speech segment starts with a FRIDAY wake phrase.

    Runs quick-check + full transcription in a background worker thread so
    the 16 kHz audio stream never blocks.

    Returns:
        Wake result dict {'wake': True, 'quick_text', 'full_text', 'command', 'decision_ms'},
        or None if timeout / stopped.
    """
    global _last_trigger_time

    vad = get_vad()
    vad.reset()
    segmenter = SpeechSegmenter(vad)
    audio_q = get_queue()

    # Wait out any active speech + 400 ms echo guard, then flush stale audio
    while voice.in_echo_guard(0.4):
        if stop_event is not None and stop_event.is_set():
            return None
        clear_queue(audio_q)
        time.sleep(0.02)
    clear_queue(audio_q)

    segment_q: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=4)
    result_q: queue.Queue[dict[str, Any]] = queue.Queue()
    worker_stop = threading.Event()

    def _worker() -> None:
        global _last_trigger_time
        while not worker_stop.is_set():
            try:
                seg = segment_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if seg is None:
                break

            now = time.time()
            if now - _last_trigger_time < COOLDOWN_SECONDS:
                continue

            res = evaluate_segment(seg)
            if res is not None:
                _last_trigger_time = time.time()
                result_q.put(res)
                break

    worker = threading.Thread(target=_worker, daemon=True, name="WakeCheckThread")
    worker.start()

    start_time = time.time()
    diag_t = start_time
    diag_peak = 0
    diag_vad = 0.0
    early_started = False

    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                return None

            if timeout is not None and (time.time() - start_time) > timeout:
                return None

            try:
                res = result_q.get_nowait()
                logger.info(
                    "WAKE detected (decision=%.0f ms): quick='%s' full='%s' command='%s'",
                    res["decision_ms"],
                    res["quick_text"],
                    res["full_text"],
                    res["command"],
                )
                clear_queue(audio_q)
                segmenter.reset()
                return res
            except queue.Empty:
                pass

            # Echo guard: discard mic audio while FRIDAY speaks + 400 ms tail
            if voice.in_echo_guard(0.4):
                clear_queue(audio_q)
                segmenter.reset()
                time.sleep(0.02)
                continue

            try:
                chunk = audio_q.get(timeout=0.1)
            except queue.Empty:
                continue

            diag_peak = max(diag_peak, int(np.abs(chunk.astype(np.int32)).max()))
            now = time.time()
            if now - diag_t > 10.0:
                if diag_peak == 0:
                    logger.warning("mic peak=0 (SILENT: microphone permission denied?)")
                else:
                    logger.info("mic peak=%d max_vad=%.3f", diag_peak, diag_vad)
                diag_t = now
                diag_peak = 0
                diag_vad = 0.0

            seg = segmenter.feed(chunk)
            diag_vad = max(diag_vad, segmenter.last_vad_prob)
            if seg is None and not early_started and segmenter.partial_seconds() >= EARLY_CHECK_SECONDS + PRE_ROLL_SECONDS:
                early_started = True
                threading.Thread(target=_early_check, args=(segmenter.partial_audio(),), daemon=True).start()
            if seg is not None:
                early_started = False
                try:
                    segment_q.put_nowait(seg)
                except queue.Full:
                    try:
                        segment_q.get_nowait()
                        segment_q.put_nowait(seg)
                    except queue.Empty:
                        pass
    finally:
        worker_stop.set()
        try:
            segment_q.put_nowait(None)
        except queue.Full:
            pass
        worker.join(timeout=0.5)


def monitor_barge_in(stop_event: threading.Event | None = None) -> str | None:
    """Monitor mic audio while FRIDAY is speaking for 'Friday' / 'Friday stop' barge-in.

    Blocks until FRIDAY finishes speaking or a barge-in occurs.
    Returns:
        None if speech finished normally,
        "" if barge-in stopped speech without a follow-up command,
        or the remaining command string if user said e.g. "Friday, what time is it?".
    """
    if not voice.is_speaking():
        return None

    sub_q = subscribe(maxsize=200)
    barge_vad = SileroVAD()
    segmenter = SpeechSegmenter(barge_vad, silence_seconds=0.45, max_seconds=3.0)
    check_q: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=2)
    barge_result_q: queue.Queue[str] = queue.Queue()
    worker_stop = threading.Event()
    tiny_model = stt.get_tiny_model_path()

    def _barge_worker() -> None:
        while not worker_stop.is_set():
            try:
                seg = check_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if seg is None or not voice.is_speaking():
                continue

            quick_text = _transcribe_array(
                seg[: int(1.6 * SAMPLE_RATE)],
                model_path=tiny_model,
                prompt="Friday.",
                log_level="DEBUG",
            )
            logger.debug("Barge-in quick transcript: '%s'", quick_text)
            if is_wake_match(quick_text) and voice.is_speaking():
                voice.stop(interrupted=True)
                # Check if user issued a non-stop command after "Friday"
                full_text = _transcribe_array(
                    seg,
                    model_path=stt.get_default_model_path(),
                    prompt=stt.build_whisper_prompt(),
                    log_level="INFO",
                )
                matched, cmd = strip_wake_phrase(full_text)
                if not matched:
                    _, cmd = strip_wake_phrase(quick_text)
                norm_cmd = cmd.lower().strip().rstrip(".!?")
                logger.info("BARGE-IN triggered: '%s' -> command='%s'", full_text, cmd)
                if norm_cmd in BARGE_IN_STOP_WORDS:
                    barge_result_q.put("")
                else:
                    barge_result_q.put(cmd)
                break

    worker = threading.Thread(target=_barge_worker, daemon=True, name="BargeInThread")
    worker.start()

    speech_chunks_since_check: list[np.ndarray] = []

    try:
        while voice.is_speaking():
            if stop_event is not None and stop_event.is_set():
                return None

            try:
                cmd = barge_result_q.get_nowait()
                return cmd
            except queue.Empty:
                pass

            try:
                chunk = sub_q.get(timeout=0.05)
            except queue.Empty:
                continue

            seg = segmenter.feed(chunk)
            if seg is not None:
                speech_chunks_since_check.clear()
                try:
                    check_q.put_nowait(seg)
                except queue.Full:
                    pass
            elif segmenter.in_speech:
                speech_chunks_since_check.append(chunk)
                # Periodic check every ~1.5 s during long continuous speech
                if len(speech_chunks_since_check) >= int(1.5 / BLOCK_DURATION):
                    window = np.concatenate(speech_chunks_since_check)
                    speech_chunks_since_check.clear()
                    try:
                        check_q.put_nowait(window)
                    except queue.Full:
                        pass

        # Drain brief result if worker just finished concurrently
        try:
            return barge_result_q.get_nowait()
        except queue.Empty:
            return None
    finally:
        worker_stop.set()
        try:
            check_q.put_nowait(None)
        except queue.Full:
            pass
        worker.join(timeout=0.3)
        unsubscribe(sub_q)


if __name__ == "__main__":
    print("Self-test jarvis.wakeword:")
    print("Loading Silero VAD and warming up audio stream...")
    get_stream()
    get_vad()

    print("Listening for 'Friday' / 'Hey Friday' / 'OK Friday'.")
    print("Press Ctrl+C to exit.\n")

    p_start = time.process_time()
    w_start = time.time()
    last_stat_time = w_start

    try:
        while True:
            res = wait_for_wake(timeout=1.0)
            now = time.time()

            if res is not None:
                print(
                    f"WAKE! quick='{res['quick_text']}' | full='{res['full_text']}' | "
                    f"command='{res['command']}' | decision={res['decision_ms']:.0f}ms"
                )
                if not res["command"]:
                    play_chime(block=True)

            if now - last_stat_time >= 10.0:
                elapsed_w = now - w_start
                elapsed_p = time.process_time() - p_start
                cpu_pct = (elapsed_p / elapsed_w) * 100 if elapsed_w > 0 else 0
                print(f"  [Idle monitor] Elapsed: {elapsed_w:.0f}s | CPU usage: {cpu_pct:.1f}% of one core")
                last_stat_time = now
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        stop_stream()
        elapsed_w = time.time() - w_start
        elapsed_p = time.process_time() - p_start
        cpu_pct = (elapsed_p / elapsed_w) * 100 if elapsed_w > 0 else 0
        print(f"Summary: Monitored for {elapsed_w:.1f}s. Average CPU: {cpu_pct:.1f}% of one core.")
