"""Speech-to-text (STT) module for FRIDAY (mini-jarvis package).

Transcribes audio using whisper-cli with ggml-small.en-q5_1.bin (-t 6),
injects app and contact-name vocabulary hints via --prompt,
and strips anything inside (...) or [...] plus non-speech artifacts.
"""

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from jarvis.config import MODELS_DIR, PROJECT_ROOT, get_config, get_logger

logger = get_logger("stt")

DEFAULT_MODEL_PATH = MODELS_DIR / "ggml-small.en-q5_1.bin"
TINY_MODEL_PATH = MODELS_DIR / "ggml-tiny.en-q5_1.bin"
CONTACTS_CACHE_PATH = PROJECT_ROOT / "state" / "contacts.json"
BASE_PROMPT = "Friday. WhatsApp, Safari, Chrome, Spotify, YouTube."


def get_whisper_cli() -> str:
    """Find the whisper-cli executable on the system."""
    cli_path = shutil.which("whisper-cli")
    if cli_path is not None:
        return cli_path
    opt_path = Path("/opt/homebrew/bin/whisper-cli")
    if opt_path.exists():
        return str(opt_path)
    raise FileNotFoundError(
        "whisper-cli not found in PATH or at /opt/homebrew/bin/whisper-cli"
    )


def _resolve_model_path(path_value: str | Path | None, fallback: Path) -> Path:
    """Resolve a relative or absolute model path against PROJECT_ROOT."""
    if path_value is None:
        return fallback
    p = Path(path_value)
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p


def get_default_model_path() -> Path:
    """Return configured main STT model path (defaults to ggml-small.en-q5_1.bin)."""
    cfg_val = get_config().get("stt", {}).get("model")
    return _resolve_model_path(cfg_val, DEFAULT_MODEL_PATH)


def get_tiny_model_path() -> Path:
    """Return configured tiny STT model path (defaults to ggml-tiny.en-q5_1.bin)."""
    cfg_val = get_config().get("stt", {}).get("tiny_model")
    return _resolve_model_path(cfg_val, TINY_MODEL_PATH)


def get_top_contact_first_names(limit: int = 60) -> list[str]:
    """Read up to `limit` unique contact first names from state/contacts.json."""
    if not CONTACTS_CACHE_PATH.exists():
        return []

    try:
        with open(CONTACTS_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        logger.debug("Could not read contacts cache %s: %s", CONTACTS_CACHE_PATH, exc)
        return []

    entries = data.get("contacts", []) if isinstance(data, dict) else data
    if not isinstance(entries, list):
        return []

    names: list[str] = []
    seen: set[str] = set()
    for item in entries:
        raw_name = ""
        if isinstance(item, dict):
            raw_name = str(item.get("name", "")).strip()
        elif isinstance(item, str):
            raw_name = item.strip()
        if not raw_name:
            continue

        first = raw_name.split()[0].strip(",.;:!?\"'()[]{}")
        if len(first) < 2 or not any(ch.isalpha() for ch in first):
            continue
        key = first.lower()
        if key not in seen:
            seen.add(key)
            names.append(first)
            if len(names) >= limit:
                break

    return names


def build_whisper_prompt() -> str:
    """Build whisper-cli --prompt with FRIDAY, key apps, and up to 60 contact first names."""
    from jarvis import vocab

    first_names = vocab.names(limit=40)  # vocab.txt + most-messaged + contacts, most-used first
    if not first_names:
        return BASE_PROMPT
    return f"{BASE_PROMPT} {', '.join(first_names)}."


def clean_transcription(text: str) -> str:
    """Drop anything in () or [] and normalize whitespace."""
    # Drop parenthesized or bracketed annotations such as (keyboard clicking), [BLANK_AUDIO]
    cleaned = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    from jarvis import vocab

    cleaned = vocab.join_spelled(cleaned)  # "B H A V Y A" -> "Bhavya"

    # If nothing alphanumeric remains (e.g. only punctuation like '.' or '?'), treat as empty
    if not re.search(r"[a-zA-Z0-9]", cleaned):
        return ""

    return cleaned


def transcribe(
    wav_path: str | Path,
    model_path: Path | None = None,
    prompt: str | None = None,
    threads: int | None = None,
    log_level: str = "INFO",
) -> str:
    """Transcribe a 16 kHz mono WAV file to text using whisper-cli.

    Args:
        wav_path: Path to the WAV audio file.
        model_path: Optional path to the ggml model file (defaults to config small.en).
        prompt: Optional --prompt override (defaults to build_whisper_prompt()).
        threads: Optional thread count (defaults to config [stt].threads = 6).
        log_level: 'INFO' or 'DEBUG' for logging the transcription line.

    Returns:
        Transcribed text string (empty string if no valid speech).
    """
    model_file = (
        Path(model_path) if model_path is not None else get_default_model_path()
    )
    if not model_file.exists():
        logger.error("Whisper model file not found at %s", model_file)
        raise FileNotFoundError(f"Whisper model file not found: {model_file}")

    wav_file = Path(wav_path)
    if not wav_file.exists():
        logger.error("Audio file to transcribe not found at %s", wav_file)
        return ""

    whisper_bin = get_whisper_cli()
    stt_cfg = get_config().get("stt", {})
    n_threads = int(threads if threads is not None else stt_cfg.get("threads", 6))
    hint_prompt = prompt if prompt is not None else build_whisper_prompt()

    cmd = [
        whisper_bin,
        "-m",
        str(model_file),
        "-f",
        str(wav_file),
        "-nt",
        "-np",
        "-l",
        "en",
        "-t",
        str(n_threads),
    ]
    if hint_prompt:
        cmd.extend(["--prompt", hint_prompt])

    t0 = time.time()
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        elapsed = time.time() - t0
        raw_text = proc.stdout
        cleaned_text = clean_transcription(raw_text)
        msg = "Transcribed (%s) in %.2fs: '%s'"
        if log_level.upper() == "DEBUG":
            logger.debug(msg, model_file.name, elapsed, cleaned_text)
        else:
            logger.info(msg, model_file.name, elapsed, cleaned_text)
        return cleaned_text
    except subprocess.CalledProcessError as exc:
        logger.error("whisper-cli failed (exit %d): %s", exc.returncode, exc.stderr)
        return ""
    except Exception as exc:
        logger.error("Transcription error: %s", exc)
        return ""


if __name__ == "__main__":
    import numpy as np
    import soundfile as sf

    print("Self-test jarvis.stt:")
    print(f"Main model: {get_default_model_path()}")
    print(f"Tiny model: {get_tiny_model_path()}")
    print(f"Prompt: {build_whisper_prompt()}")

    if len(sys.argv) > 1:
        test_wav = sys.argv[1]
        print(f"Transcribing file: {test_wav}")
        text = transcribe(test_wav)
        print(f"Result: '{text}'")
    else:
        print("Creating synthetic test audio for 'Friday, what time is it?'...")
        from jarvis.voice import get_kokoro
        import scipy.signal

        k = get_kokoro()
        if k is not None:
            audio_24k, _ = k.create("Friday, what time is it?", voice="af_heart", lang="en-us")
            audio_16k = scipy.signal.resample_poly(audio_24k, 2, 3)
            audio_int16 = (audio_16k * 32767).astype(np.int16)

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                sf.write(f.name, audio_int16, 16000, subtype="PCM_16")
                tmp_path = Path(f.name)

            try:
                t0 = time.time()
                result = transcribe(tmp_path)
                t1 = time.time()
                print(f"Transcription result: '{result}' (took {t1 - t0:.2f} s)")
            finally:
                if tmp_path.exists():
                    tmp_path.unlink()
        else:
            print("Kokoro unavailable for synthetic test; pass a WAV path argument.")
