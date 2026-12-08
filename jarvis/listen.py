"""Listen module for FRIDAY (mini-jarvis package).

Records microphone audio until silence is detected (with auto-calibrated RMS
energy threshold from 0.5 s of ambient noise), up to 12 s max, with a 5 s timeout
if no speech occurs. Enforces a 400 ms echo guard after FRIDAY speaks, flushes
the audio queue before every listen, and enforces >= 0.6 s and >= 2x ambient RMS
for follow-up windows. Returns a 16 kHz mono WAV file path.
"""

from collections import deque
from pathlib import Path
import queue
import tempfile
import threading
import time

import numpy as np
import soundfile as sf

from jarvis.audio import clear_queue, get_queue, get_stream
from jarvis import hud
from jarvis.config import get_config, get_logger
from jarvis import voice

logger = get_logger("listen")

SAMPLE_RATE = 16000
BLOCK_SIZE = 1280  # 80 ms per block
BLOCK_DURATION = BLOCK_SIZE / SAMPLE_RATE  # 0.08 s
ECHO_GUARD_SECONDS = 0.4


def _compute_rms(chunk: np.ndarray) -> float:
    """Compute the Root Mean Square (RMS) energy of an audio chunk."""
    if len(chunk) == 0:
        return 0.0
    return float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))


def calibrate_ambient_noise(
    audio_q: queue.Queue[np.ndarray],
    calibration_duration: float = 0.5,
    rms_multiplier: float = 1.8,
) -> tuple[float, float, list[np.ndarray]]:
    """Measure ambient noise for ~0.5 s and calculate speech RMS threshold.

    Returns:
        (speech_threshold, baseline_rms, initial_chunks)
    """
    num_blocks = max(1, int(round(calibration_duration / BLOCK_DURATION)))
    rms_values: list[float] = []
    chunks: list[np.ndarray] = []

    for _ in range(num_blocks):
        try:
            chunk = audio_q.get(timeout=1.0)
            chunks.append(chunk)
            rms_values.append(_compute_rms(chunk))
        except queue.Empty:
            break

    if not rms_values:
        baseline_rms = 300.0
    else:
        baseline_rms = float(np.median(rms_values))

    speech_threshold = max(baseline_rms * rms_multiplier, baseline_rms + 250.0, 450.0)
    logger.info(
        "Calibrated ambient baseline RMS=%.1f, speech_threshold=%.1f (mult=%.1fx)",
        baseline_rms,
        speech_threshold,
        rms_multiplier,
    )
    return speech_threshold, baseline_rms, chunks


def _wait_echo_guard(
    audio_q: queue.Queue[np.ndarray],
    stop_event: threading.Event | None = None,
) -> bool:
    """Discard mic audio while FRIDAY is speaking and for 400 ms afterwards."""
    while voice.in_echo_guard(ECHO_GUARD_SECONDS):
        if stop_event is not None and stop_event.is_set():
            return False
        clear_queue(audio_q)
        time.sleep(0.02)
    clear_queue(audio_q)
    return True


def listen(
    silence_seconds: float | None = None,
    max_seconds: float | None = None,
    timeout_seconds: float | None = None,
    stop_event: threading.Event | None = None,
    is_follow_up: bool = False,
) -> Path | None:
    """Record microphone audio after wake until silence or timeout.

    Args:
        silence_seconds: Duration of silence (in seconds) to consider speech ended (default: 0.8).
        max_seconds: Maximum total recording duration (default: 12.0).
        timeout_seconds: Timeout if no speech is detected (default: 5.0).
        stop_event: Optional event to cancel recording early.
        is_follow_up: If True, enforce >= 0.6 s speech duration and RMS >= 2x ambient.

    Returns:
        Path to a temporary 16 kHz mono WAV file, or None if no valid speech / cancelled.
    """
    get_stream()
    audio_q = get_queue()

    # Echo guard + queue flush before listening
    if not _wait_echo_guard(audio_q, stop_event=stop_event):
        return None

    cfg = get_config().get("listen", {})
    silence_limit = (
        silence_seconds
        if silence_seconds is not None
        else float(cfg.get("silence_seconds", 0.8))
    )
    max_limit = (
        max_seconds if max_seconds is not None else float(cfg.get("max_seconds", 12.0))
    )
    initial_timeout = (
        timeout_seconds
        if timeout_seconds is not None
        else float(cfg.get("followup_seconds", 5.0))
    )

    silence_blocks_needed = max(1, int(round(silence_limit / BLOCK_DURATION)))
    max_blocks = max(1, int(round(max_limit / BLOCK_DURATION)))

    rms_multiplier = 2.0 if is_follow_up else 1.8

    # Step 1: Calibrate ambient noise from ~0.5 s
    speech_threshold, baseline_rms, cal_chunks = calibrate_ambient_noise(
        audio_q, 0.5, rms_multiplier=rms_multiplier
    )

    # Silero VAD decides "is this speech?" so a calibration polluted by the chime or the tail
    # of "Friday" (baseline 1300 -> threshold 2400) can no longer make FRIDAY deaf to the command.
    from jarvis import wakeword

    vad = wakeword.get_vad()
    vad.reset()
    vad_floor = max(140.0, min(baseline_rms * 0.55, 900.0))

    def _is_speech(chunk: np.ndarray, rms: float) -> bool:
        prob = vad.predict(chunk)
        if rms >= speech_threshold:
            return True
        return prob >= 0.6 and rms >= vad_floor

    recorded_chunks: list[np.ndarray] = []
    recorded_rms: list[float] = []
    pre_buffer: deque[np.ndarray] = deque(maxlen=4)  # ~320 ms pre-speech
    speech_started = False
    first_speech_idx = -1
    last_speech_idx = -1
    consecutive_silence_blocks = 0

    # Check if calibration chunks already contained speech
    for chunk in cal_chunks:
        rms = _compute_rms(chunk)
        if _is_speech(chunk, rms):
            if not speech_started:
                speech_started = True
                recorded_chunks.extend(pre_buffer)
                recorded_rms.extend([0.0] * len(pre_buffer))
                pre_buffer.clear()
                first_speech_idx = len(recorded_chunks)
            recorded_chunks.append(chunk)
            recorded_rms.append(rms)
            last_speech_idx = len(recorded_chunks) - 1
            consecutive_silence_blocks = 0
        else:
            if speech_started:
                recorded_chunks.append(chunk)
                recorded_rms.append(rms)
                consecutive_silence_blocks += 1
            else:
                pre_buffer.append(chunk)

    start_time = time.time()

    # Step 2: Main recording loop
    while True:
        if stop_event is not None and stop_event.is_set():
            logger.info("Listening cancelled by stop_event.")
            return None

        if not speech_started and (time.time() - start_time) > initial_timeout:
            logger.info("No speech detected within %.1f s timeout.", initial_timeout)
            return None

        if len(recorded_chunks) >= max_blocks:
            logger.info("Reached maximum recording limit of %.1f s.", max_limit)
            break

        try:
            chunk = audio_q.get(timeout=0.5)
        except queue.Empty:
            continue

        # Discard mic audio if FRIDAY started speaking
        if voice.in_echo_guard(ECHO_GUARD_SECONDS):
            continue

        rms = _compute_rms(chunk)
        hud.level(min(1.0, rms / (speech_threshold * 2.5)))

        if _is_speech(chunk, rms):
            if not speech_started:
                speech_started = True
                logger.info("Speech detected (RMS=%.1f). Recording...", rms)
                recorded_chunks.extend(pre_buffer)
                recorded_rms.extend([0.0] * len(pre_buffer))
                pre_buffer.clear()
                first_speech_idx = len(recorded_chunks)

            consecutive_silence_blocks = 0
            recorded_chunks.append(chunk)
            recorded_rms.append(rms)
            last_speech_idx = len(recorded_chunks) - 1
        else:
            if speech_started:
                recorded_chunks.append(chunk)
                recorded_rms.append(rms)
                consecutive_silence_blocks += 1
                if consecutive_silence_blocks >= silence_blocks_needed:
                    if (last_speech_idx - first_speech_idx + 1) * BLOCK_DURATION < 0.32:
                        # a click, the chime, or the tail of "Friday" -> not the command; keep listening
                        logger.info("Ignored %.2fs blip; still listening.",
                                    (last_speech_idx - first_speech_idx + 1) * BLOCK_DURATION)
                        speech_started = False
                        recorded_chunks.clear()
                        recorded_rms.clear()
                        first_speech_idx = last_speech_idx = -1
                        consecutive_silence_blocks = 0
                        continue
                    logger.info(
                        "Silence detected (%.1fs). End of speech.", silence_limit
                    )
                    break
            else:
                pre_buffer.append(chunk)

    if not speech_started or not recorded_chunks or first_speech_idx < 0:
        return None

    # Validate follow-up window gates (>= 0.6 s active speech and RMS >= 2x baseline)
    if is_follow_up:
        active_blocks = last_speech_idx - first_speech_idx + 1
        active_duration = active_blocks * BLOCK_DURATION
        active_segment = np.concatenate(recorded_chunks[first_speech_idx : last_speech_idx + 1])
        segment_rms = _compute_rms(active_segment)
        min_required_rms = baseline_rms * 2.0

        if active_duration < 0.6 or segment_rms < min_required_rms:
            logger.info(
                "Follow-up rejected (dur=%.2fs < 0.6s or RMS=%.1f < 2x ambient %.1f). Returning silently.",
                active_duration,
                segment_rms,
                min_required_rms,
            )
            return None

    # Step 3: Write recorded audio into temporary 16 kHz mono WAV
    audio_data = np.concatenate(recorded_chunks)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        wav_path = Path(f.name)
        sf.write(str(wav_path), audio_data, SAMPLE_RATE, subtype="PCM_16")

    duration = len(audio_data) / SAMPLE_RATE
    logger.info("Recorded %.2f s of audio saved to %s", duration, wav_path)
    return wav_path


# Alias record to listen
record = listen


if __name__ == "__main__":
    print("Self-test jarvis.listen:")
    print("Speak something now (or stay silent for 5 s to test timeout)...")
    wav = listen()
    if wav is not None:
        duration = sf.info(str(wav)).duration
        print(f"Captured {duration:.2f} s audio at {wav}")
        wav.unlink(missing_ok=True)
    else:
        print("No speech detected (timed out cleanly).")
