"""Audio capture module for FRIDAY (mini-jarvis package).

Provides a shared sounddevice.InputStream at 16 kHz mono int16,
delivering 1280-sample (80 ms) chunks to an audio queue.
"""

import queue
import sys
import threading
import time
from typing import Any

import numpy as np
import sounddevice as sd

from jarvis.config import get_config, get_logger

logger = get_logger("audio")

SAMPLE_RATE = 16000
BLOCK_SIZE = 1280  # 80 ms at 16 kHz
CHANNELS = 1
DTYPE = "int16"

_lock = threading.Lock()
_stream: sd.InputStream | None = None
_primary_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)
_subscribers: list[queue.Queue[np.ndarray]] = [_primary_queue]


def _audio_callback(indata: np.ndarray, frames: int, time_info: Any, status: sd.CallbackFlags) -> None:
    """Callback from sounddevice InputStream."""
    if status:
        logger.warning("Audio input status: %s", status)

    # Flatten to 1D int16 array of 1280 samples
    chunk = indata[:, 0].copy()

    with _lock:
        for q in _subscribers:
            try:
                q.put_nowait(chunk)
            except queue.Full:
                try:
                    # Drop oldest chunk to keep stream real-time
                    q.get_nowait()
                    q.put_nowait(chunk)
                except Exception:
                    pass


def get_stream() -> sd.InputStream:
    """Get or start the shared InputStream singleton."""
    global _stream
    with _lock:
        if _stream is not None and _stream.active:
            return _stream

        cfg = get_config()
        audio_cfg = cfg.get("audio", {})
        device = audio_cfg.get("device", None)

        logger.info(
            "Starting audio InputStream: rate=%d, blocksize=%d, device=%s",
            SAMPLE_RATE,
            BLOCK_SIZE,
            device,
        )

        _stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            blocksize=BLOCK_SIZE,
            device=device,
            channels=CHANNELS,
            dtype=DTYPE,
            callback=_audio_callback,
        )
        _stream.start()
        return _stream


def stop_stream() -> None:
    """Stop and close the shared InputStream."""
    global _stream
    with _lock:
        if _stream is not None:
            try:
                _stream.stop()
                _stream.close()
            except Exception as exc:
                logger.debug("Error closing audio stream: %s", exc)
            _stream = None


def get_queue() -> queue.Queue[np.ndarray]:
    """Get the primary audio queue."""
    get_stream()
    return _primary_queue


def subscribe(maxsize: int = 200) -> queue.Queue[np.ndarray]:
    """Subscribe a new queue to receive audio chunks."""
    new_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=maxsize)
    with _lock:
        if new_q not in _subscribers:
            _subscribers.append(new_q)
    get_stream()
    return new_q


def unsubscribe(q: queue.Queue[np.ndarray]) -> None:
    """Unsubscribe a queue from receiving audio chunks."""
    with _lock:
        if q in _subscribers:
            _subscribers.remove(q)


def clear_queue(q: queue.Queue[np.ndarray] | None = None) -> None:
    """Drain all items from the given queue or the primary queue."""
    target_q = q if q is not None else _primary_queue
    while not target_q.empty():
        try:
            target_q.get_nowait()
        except queue.Empty:
            break


if __name__ == "__main__":
    print("Testing jarvis.audio standalone...")
    q = get_queue()
    clear_queue(q)

    print("Capturing 20 audio blocks (1.6s)...")
    chunks = []
    for i in range(20):
        chunk = q.get(timeout=2.0)
        chunks.append(chunk)
        rms = np.sqrt(np.mean(chunk.astype(float) ** 2))
        print(f"  Block {i+1:02d}: shape={chunk.shape}, dtype={chunk.dtype}, RMS={rms:.1f}")

    stop_stream()
    print("Audio self-test complete.")
