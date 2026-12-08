"""Phase 9 Done-When scripted verification suite for FRIDAY hearing accuracy.

Generates 10 prerecorded Kokoro WAVs mixed with low ambient noise, plus
noise-only, short-click, and non-wake ("See you on Friday") WAVs, and feeds
them through Silero VAD SpeechSegmenter -> tiny.en quick-check -> small.en
transcription & stripping. Also verifies echo guard, transcript cleaning,
follow-up gating, prompt hints, and idle VAD CPU usage.
"""

from pathlib import Path
import queue
import sys
import tempfile
import threading
import time

import numpy as np
import scipy.signal
import soundfile as sf

# Ensure project root is importable
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from jarvis import brain, listen, stt, voice, wakeword


def _make_wav_pcm(
    kokoro_inst: object,
    text: str,
    voice_name: str,
    rng: np.random.Generator,
    noise_std: float = 0.004,
) -> np.ndarray:
    """Synthesize speech with Kokoro, resample to 16 kHz, pad, and mix low noise."""
    try:
        audio_24k, _ = kokoro_inst.create(text, voice=voice_name, speed=0.95, lang="en-us")
    except Exception:
        audio_24k, _ = kokoro_inst.create(text, voice="af_heart", speed=0.95, lang="en-us")

    audio_16k = scipy.signal.resample_poly(audio_24k, 2, 3).astype(np.float32)
    pre_pad = np.zeros(int(0.40 * 16000), dtype=np.float32)
    post_pad = np.zeros(int(0.96 * 16000), dtype=np.float32)
    full = np.concatenate([pre_pad, audio_16k, post_pad])
    noise = rng.normal(0.0, noise_std, size=len(full)).astype(np.float32)
    mixed = np.clip(full + noise, -1.0, 1.0)
    return (mixed * 32767.0).astype(np.int16)


def _segment_pcm(pcm: np.ndarray, vad: wakeword.SileroVAD) -> list[np.ndarray]:
    """Feed int16 PCM in 80 ms (1280-sample) chunks through SpeechSegmenter."""
    seg = wakeword.SpeechSegmenter(vad)
    segments: list[np.ndarray] = []
    for i in range(0, len(pcm), wakeword.BLOCK_SIZE):
        chunk = pcm[i : i + wakeword.BLOCK_SIZE]
        if len(chunk) < wakeword.BLOCK_SIZE:
            chunk = np.pad(chunk, (0, wakeword.BLOCK_SIZE - len(chunk)))
        out = seg.feed(chunk)
        if out is not None:
            segments.append(out)
    tail = seg.flush()
    if tail is not None:
        segments.append(tail)
    return segments


def test_unit_rules() -> None:
    print("1. Verifying FRIDAY persona, transcript cleaning, wake matching, and echo guard...")
    sys_prompt = brain.build_system_prompt()
    assert sys_prompt.startswith("You are FRIDAY"), f"Unexpected system prompt: {sys_prompt}"

    assert stt.clean_transcription("(keyboard clicking) [BLANK_AUDIO] hello world (sigh)") == "hello world"
    assert stt.clean_transcription("[silence] (cough)") == ""

    assert wakeword.is_wake_match("Friday, open Safari")
    assert wakeword.is_wake_match("Hey Friday what time is it")
    assert wakeword.is_wake_match("OK Friday")
    assert wakeword.is_wake_match("Fri day check weather")
    assert wakeword.is_wake_match("Fry day")
    assert wakeword.is_wake_match("Frieda play music")
    assert wakeword.is_wake_match("Friday's volume up")
    assert wakeword.is_wake_match("Uh Friday open Chrome")
    assert not wakeword.is_wake_match("See you on Friday")
    assert not wakeword.is_wake_match("I will call you on Friday")

    matched, rem = wakeword.strip_wake_phrase("Friday.")
    assert matched and rem == "", f"Expected empty remainder, got {rem!r}"
    matched, rem = wakeword.strip_wake_phrase("Hey, Friday! Open WhatsApp.")
    assert matched and rem == "Open WhatsApp.", f"Unexpected remainder: {rem!r}"

    prompt = stt.build_whisper_prompt()
    assert "Friday. WhatsApp, Safari, Chrome, Spotify, YouTube." in prompt

    # Verify echo guard state timing
    voice._mark_speaking_start()
    assert voice.is_speaking()
    assert voice.in_echo_guard(0.4)
    voice._mark_speaking_end()
    assert not voice.is_speaking()
    assert voice.in_echo_guard(0.4)
    time.sleep(0.45)
    assert not voice.in_echo_guard(0.4)
    print("   PASS: Unit checks succeeded.")


def test_10_wavs_and_noise() -> None:
    print("\n2. Running 10-WAV Kokoro + noise test + negative WAVs through Silero VAD + Whisper...")
    kokoro = voice.get_kokoro()
    assert kokoro is not None, "Kokoro must be available"
    vad = wakeword.get_vad()
    rng = np.random.default_rng(12345)

    # Temporarily test prompt with sample contact names without touching real state/contacts.json
    cases = [
        ("af_heart", "Friday.", True, ""),
        ("bm_george", "Hey Friday, what time is it?", True, "time"),
        ("am_adam", "Okay Friday, open WhatsApp.", True, "whatsapp"),
        ("af_bella", "Friday, check my calendar.", True, "calendar"),
        ("am_michael", "Hey Friday, search for quantum computing.", True, "quantum"),
        ("af_heart", "Friday, set volume to fifty.", True, "volume"),
        ("bm_george", "Ok Friday, what is the weather?", True, "weather"),
        ("am_adam", "Friday, pause the music.", True, "pause"),
        ("af_bella", "Hey Friday, open Safari.", True, "safari"),
        ("am_michael", "Friday, take a screenshot.", True, "screenshot"),
    ]

    passed = 0
    decision_times: list[float] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, (v_name, phrase, expect_cmd_or_wake, expected_kw) in enumerate(cases, start=1):
            pcm = _make_wav_pcm(kokoro, phrase, v_name, rng, noise_std=0.004)
            wav_file = Path(tmpdir) / f"sample_{idx:02d}.wav"
            sf.write(str(wav_file), pcm, 16000, subtype="PCM_16")

            loaded, _ = sf.read(str(wav_file), dtype="int16")
            segs = _segment_pcm(loaded, vad)
            res = None
            for seg in segs:
                res = wakeword.evaluate_segment(seg)
                if res is not None:
                    break

            ok = False
            if res is not None and res.get("wake"):
                decision_times.append(res["decision_ms"])
                cmd_lower = res["command"].lower()
                if expected_kw == "":
                    ok = (cmd_lower == "")
                else:
                    ok = (expected_kw in cmd_lower)

            status = "PASS" if ok else "FAIL"
            if res is not None:
                print(
                    f"   [{idx:02d}/10] {status} | {v_name}: {phrase!r} -> "
                    f"cmd={res['command']!r} (decision={res['decision_ms']:.0f}ms)"
                )
            else:
                print(f"   [{idx:02d}/10] {status} | {v_name}: {phrase!r} -> NO WAKE")
            if ok:
                passed += 1

        # Negative test 1: Pure noise-only WAV (3 seconds)
        noise_pcm = (np.clip(rng.normal(0.0, 0.006, size=3 * 16000), -1.0, 1.0) * 32767.0).astype(np.int16)
        noise_wav = Path(tmpdir) / "noise_only.wav"
        sf.write(str(noise_wav), noise_pcm, 16000, subtype="PCM_16")
        noise_loaded, _ = sf.read(str(noise_wav), dtype="int16")
        noise_segs = _segment_pcm(noise_loaded, vad)
        noise_wakes = [wakeword.evaluate_segment(s) for s in noise_segs]
        noise_wakes = [w for w in noise_wakes if w is not None]
        print(f"   [NEG-1] Noise-only WAV segments={len(noise_segs)}, wakes={len(noise_wakes)}")
        assert len(noise_wakes) == 0, f"Noise WAV triggered wake: {noise_wakes}"

        # Negative test 2: Short click transient (< 0.25 s)
        click_pcm = np.zeros(2 * 16000, dtype=np.int16)
        click_pcm[8000:9600] = (rng.normal(0.0, 0.25, size=1600) * 32767.0).astype(np.int16)  # 0.1 s click
        click_segs = _segment_pcm(click_pcm, vad)
        click_wakes = [w for w in (wakeword.evaluate_segment(s) for s in click_segs) if w is not None]
        print(f"   [NEG-2] Short click WAV segments={len(click_segs)}, wakes={len(click_wakes)}")
        assert len(click_wakes) == 0, f"Click WAV triggered wake: {click_wakes}"

        # Negative test 3: Sentence with "Friday" later in the sentence ("See you on Friday.")
        nonwake_pcm = _make_wav_pcm(kokoro, "See you on Friday for lunch.", "af_heart", rng, noise_std=0.004)
        nonwake_wav = Path(tmpdir) / "nonwake_friday.wav"
        sf.write(str(nonwake_wav), nonwake_pcm, 16000, subtype="PCM_16")
        nonwake_loaded, _ = sf.read(str(nonwake_wav), dtype="int16")
        nonwake_segs = _segment_pcm(nonwake_loaded, vad)
        nonwake_res = [w for w in (wakeword.evaluate_segment(s) for s in nonwake_segs) if w is not None]
        print(f"   [NEG-3] Mid-sentence 'Friday' WAV wakes={len(nonwake_res)}")
        assert len(nonwake_res) == 0, f"Mid-sentence Friday triggered wake: {nonwake_res}"

    median_dec = float(np.median(decision_times)) if decision_times else 0.0
    print(f"\n   10-WAV Score: {passed}/10 passed (target >= 9/10). Median quick-decision: {median_dec:.0f} ms.")
    assert passed >= 9, f"Expected >= 9/10 WAVs to pass, got {passed}/10"


def test_idle_vad_cpu() -> None:
    print("\n3. Measuring idle Silero VAD CPU overhead (5 seconds of silence)...")
    vad = wakeword.get_vad()
    seg = wakeword.SpeechSegmenter(vad)
    silence = np.zeros(wakeword.BLOCK_SIZE, dtype=np.int16)

    n_blocks = int(5.0 / wakeword.BLOCK_DURATION)  # 5 s worth of 80 ms chunks
    p0 = time.process_time()
    for _ in range(n_blocks):
        seg.feed(silence)
    p1 = time.process_time()
    cpu_pct = ((p1 - p0) / 5.0) * 100.0
    print(f"   PASS: Idle Silero VAD CPU = {cpu_pct:.2f}% of one core (target < 8%).")
    assert cpu_pct < 8.0


def test_followup_gate() -> None:
    print("\n4. Testing follow-up gate (>= 0.6s speech and RMS >= 2x ambient) and queue flush...")
    orig_get_stream = listen.get_stream
    orig_get_queue = listen.get_queue

    fake_q: queue.Queue[np.ndarray] = queue.Queue()
    listen.get_stream = lambda: None  # type: ignore
    listen.get_queue = lambda: fake_q

    def _feed_after_flush(chunks_list: list[np.ndarray]) -> None:
        time.sleep(0.05)  # allow listen() to flush stale audio first
        for ch in chunks_list:
            fake_q.put(ch)
            time.sleep(0.002)

    try:
        ambient = np.full(listen.BLOCK_SIZE, 200, dtype=np.int16)
        loud = np.full(listen.BLOCK_SIZE, 1000, dtype=np.int16)
        quiet_speech = np.full(listen.BLOCK_SIZE, 350, dtype=np.int16)  # < 2x ambient

        # Case A: Stale audio in queue is flushed before listen + short speech (0.24s < 0.6s) rejected
        for _ in range(5):
            fake_q.put(loud)  # stale audio that must be flushed
        t = threading.Thread(
            target=_feed_after_flush,
            args=([ambient] * 7 + [loud] * 3 + [ambient] * 12,),
            daemon=True,
        )
        t.start()
        res_short = listen.listen(is_follow_up=True)
        t.join(timeout=1.0)
        assert res_short is None, f"Expected short follow-up rejected, got {res_short}"

        # Case B: Too quiet (< 2x ambient = 400) -> rejected
        t = threading.Thread(
            target=_feed_after_flush,
            args=([ambient] * 7 + [quiet_speech] * 10 + [ambient] * 12,),
            daemon=True,
        )
        t.start()
        res_quiet = listen.listen(timeout_seconds=0.35, is_follow_up=True)
        t.join(timeout=1.0)
        assert res_quiet is None, f"Expected quiet follow-up rejected, got {res_quiet}"

        # Case C: Valid follow-up (10 blocks = 0.80 s >= 0.6 s, RMS=1000 >= 2x200) -> accepted
        t = threading.Thread(
            target=_feed_after_flush,
            args=([ambient] * 7 + [loud] * 10 + [ambient] * 12,),
            daemon=True,
        )
        t.start()
        res_ok = listen.listen(is_follow_up=True)
        t.join(timeout=1.0)
        assert res_ok is not None and res_ok.exists(), f"Expected valid follow-up accepted, got {res_ok}"
        res_ok.unlink(missing_ok=True)
        print("   PASS: Follow-up gate and queue flush verified.")
    finally:
        listen.get_stream = orig_get_stream
        listen.get_queue = orig_get_queue


if __name__ == "__main__":
    test_unit_rules()
    test_10_wavs_and_noise()
    test_idle_vad_cpu()
    test_followup_gate()
    print("\nALL PHASE 9 HEARING TESTS PASSED!")
