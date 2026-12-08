# MINI-JARVIS — Build Spec for Antigravity

> **How to use this file (for the human):** Open the folder `~/mini-jarvis` in Antigravity.
> Paste the "KICKOFF PROMPT" below into the agent chat. After each phase the agent stops;
> you then send `Continue with the next phase.` One phase per message keeps the agent accurate.
> Claude (in the terminal) checks each phase by reading `PROGRESS.md`, then does setup, permissions and final integration.

### KICKOFF PROMPT (paste this into Antigravity)
```
Read JARVIS_BUILD.md in this workspace completely. It is the single source of truth.
Follow the RULES section strictly, especially the disk-space rules.
Execute ONLY Phase 1. When its "Done when" checks pass, update PROGRESS.md
as described, then STOP and wait for me. Do not start the next phase on your own.
```

### FOLLOW-UP PROMPT (after each phase)
```
Re-read the RULES and the next phase in JARVIS_BUILD.md. Execute only that phase,
update PROGRESS.md, then stop.
```

### IF SOMETHING BREAKS
```
Phase N failed with the error below. Fix it inside the rules (no new heavy
dependencies). Explain the root cause in PROGRESS.md under "Issues".
<paste error>
```

---

## 0. GOAL

A fully offline, voice-controlled assistant for macOS (Apple M2, 16 GB RAM) in the style of
JARVIS from Iron Man:
- Greets the user by voice ("Good morning, sir…") when they log in or wake the Mac.
- Listens all the time for the wake phrase **"Hey Jarvis"**, then hears a command, answers out loud, and can control the Mac.
- Runs locally: no cloud APIs, no API keys. Internet is used only for weather/news/web search when asked.
- **Total extra disk footprint must stay under 500 MB.**

## 1. RULES (apply to every phase — never break these)

1. **Disk budget is the #1 constraint.** The Mac has ~10 GB free.
   - NEVER install: `torch`, `tensorflow`, `transformers`, `kokoro` (the PyTorch one), `spacy`,
     `faster-whisper`, `openai-whisper`, `pyaudio`, `langchain`, `llama-index`, `chromadb`, Docker, Node packages.
   - Use `pip install --no-cache-dir` always. Use only the venv at `~/mini-jarvis/.venv`.
   - Do NOT download any new LLM. Use the existing Ollama model `llama3.2:3b` (fallback `gemma2:2b`).
   - After any install, run `du -sh ~/mini-jarvis` and record it in PROGRESS.md. If over 500 MB, stop and report.
2. **Allowed dependencies only:** `numpy`, `sounddevice`, `soundfile`, `requests`, `openwakeword`,
   `onnxruntime`, `kokoro-onnx`, and the Python standard library. Anything else: ask first.
3. Python 3.13 (already installed). Create the venv with `python3 -m venv .venv`.
4. Keep the code small and readable: plain Python modules, no frameworks, no classes where a function will do.
   Target < 1,500 lines total.
5. Every module must run standalone for testing: `python -m jarvis.<module>` does a self-test.
6. Never let the LLM run arbitrary shell commands. Mac actions are a fixed whitelist (Phase 5).
   Anything destructive (shutdown, restart, emptying the Trash, deleting files) must ask "Shall I proceed, sir?" and wait for "yes".
7. All settings live in `config.toml` (read with stdlib `tomllib`). No hard-coded paths except defaults.
8. Log to `~/mini-jarvis/logs/jarvis.log` (rotate at 1 MB, keep 2 files).
9. After each phase, update `PROGRESS.md` with: phase done, files changed, how to test,
   current `du -sh` size, known issues. Keep it short: Claude reads this file to check your work.
10. Do not modify files outside `~/mini-jarvis` except where a phase explicitly says so.

## 2. ARCHITECTURE

```
mic (16 kHz mono) ──► wakeword.py ("hey jarvis", openWakeWord/ONNX)
                         │ triggered
                         ▼
                     listen.py (record until silence, energy-based VAD)
                         ▼
                     stt.py (whisper-cli, ggml-base.en q5 model, offline)
                         ▼ text
                     router.py ──► skills/ (fixed Mac actions, fast, regex intents)
                         │ no match
                         ▼
                     brain.py (Ollama llama3.2:3b, JARVIS persona, short memory)
                         ▼ reply text
                     voice.py (kokoro-onnx int8, voice "bm_george"; fallback macOS `say -v Daniel`)
                         ▼
                     speaker
greeting.py: runs at login and after wake-from-sleep (time-aware greeting + weather + briefing)
main.py: wires everything; single long-running process started by a LaunchAgent
```

### Folder layout
```
~/mini-jarvis/
  JARVIS_BUILD.md   PROGRESS.md   config.toml   requirements.txt   run.sh
  models/           # kokoro + whisper + wakeword model files (gitignored)
  logs/
  jarvis/
    __init__.py  main.py  config.py  audio.py  wakeword.py  listen.py  stt.py
    brain.py  router.py  voice.py  greeting.py
    skills/ __init__.py  apps.py  system.py  web.py  productivity.py  media.py  info.py
  launch/com.jarvis.mini.plist
```

### Model files (download into `models/`)
| File | Source | Size |
|---|---|---|
| `kokoro-v1.0.int8.onnx` | github.com/thewh1teagle/kokoro-onnx releases, tag `model-files-v1.0` | ~88 MB |
| `voices-v1.0.bin` | same release | ~27 MB |
| `ggml-base.en-q5_1.bin` | huggingface.co/ggerganov/whisper.cpp | ~57 MB |
| `hey_jarvis` wake-word ONNX | `openwakeword.utils.download_models(["hey_jarvis"])` | ~2 MB + small shared feature models |

`whisper-cli` is already installed at `/opt/homebrew/bin/whisper-cli` — do not reinstall it.

## 3. PHASES

### Phase 1 — Scaffold + voice output
- Create the folder layout, `.venv`, `requirements.txt`, `config.toml`, `.gitignore`, `PROGRESS.md`.
- Install `numpy sounddevice soundfile requests kokoro-onnx` (no cache).
- Download the two Kokoro files into `models/`.
- `voice.py`: `speak(text, block=True)`: synthesize with kokoro-onnx (`voice="bm_george"`, `lang="en-gb"`, speed from config, default 1.0)
  and play with sounddevice. Split long text into sentences and start playing sentence 1 while synthesizing sentence 2 (low latency).
  Add `stop()` to interrupt speech. If Kokoro fails to load, fall back to `say -v Daniel`.
  Load the model once (module-level lazy singleton).
- **Done when:** `python -m jarvis.voice "Good evening, sir. All systems are online."` speaks in a British male voice; size recorded.

### Phase 2 — Microphone + wake word
- `audio.py`: one shared `sounddevice.InputStream` at 16 kHz mono int16, 1280-sample (80 ms) blocks, pushed to a queue.
  Microphone device selectable in config (default system input).
- Install `openwakeword` + `onnxruntime`; download only the `hey_jarvis` model; use `inference_framework="onnx"`.
- `wakeword.py`: `wait_for_wake()` blocks until the score > threshold (config, default 0.5), with a 2-second cooldown and model reset after a trigger.
- On trigger play a short soft chime (generate a 120 ms sine "blip" with numpy; no audio files).
- **Done when:** self-test prints `WAKE (score=…)` each time the user says "Hey Jarvis", with no false triggers in 60 s of normal talking.
  Record CPU usage while idle (target < 10 % of one core).

### Phase 3 — Listen + speech-to-text
- `listen.py`: after wake, record until 0.8 s of silence (RMS energy threshold auto-calibrated from 0.5 s of ambient noise), max 12 s,
  with a 5 s timeout if the user says nothing. Return a 16 kHz mono WAV in a temp file.
- Download `ggml-base.en-q5_1.bin`. `stt.py`: `transcribe(wav_path) -> str` via
  `whisper-cli -m models/ggml-base.en-q5_1.bin -f <wav> -nt -np -l en -t 4`; strip whitespace; ignore outputs like `[BLANK_AUDIO]`, `(music)`.
- **Done when:** self-test: say "What time is it" → prints the text in < 2 s after you stop speaking.

### Phase 4 — Brain (local LLM) + conversation loop
- `brain.py`: call Ollama `http://localhost:11434/api/chat` with streaming, model from config (`llama3.2:3b`), `keep_alive: "30m"`.
  System prompt: JARVIS persona: calm, witty, British butler; addresses the user as "sir"; **answers in 1–3 short spoken sentences**;
  no markdown, lists, emojis or code in replies (it is spoken aloud). Inject current date/time and the user's name from config.
- Short-term memory: last 8 turns in RAM; clear after 10 minutes idle.
- Stream tokens → cut at sentence boundaries → send each sentence to `voice.speak` immediately (first audio fast).
- If Ollama is not running: start it with `ollama serve` in the background, retry once, else say "My core systems are offline, sir."
- `main.py` loop: wait_for_wake → chime → listen → stt → (router or brain) → speak → **follow-up window**:
  listen again for 5 s without the wake word so a conversation flows; return to wake-word mode on silence.
  Saying "stop" / "that's all" / "thank you Jarvis" ends the conversation. Saying "Hey Jarvis" while it is talking interrupts speech.
- **Done when:** full voice round-trip works; time from end of speech to first spoken word < 3 s (log it).

### Phase 5 — Mac skills (router)
- `router.py`: fast regex/keyword intent matching FIRST (no LLM latency). Each skill = function + patterns + spoken confirmation.
  If no pattern matches, ask the LLM once to classify into `{"intent": <one of the skill names or "chat">, "args": {...}}`
  using Ollama `format: "json"`; if still "chat", go to brain.py normal reply.
- Skills (use `open`, `osascript`, `pmset`, `pbcopy` etc. via `subprocess.run` with argument lists, never `shell=True`):
  - **apps.py:** open/quit app ("open Safari", "close Spotify"), fuzzy-match against `/Applications` and `/System/Applications`.
  - **system.py:** volume set/up/down/mute, battery %, lock screen (`pmset displaysleepnow`), sleep, Do Not Disturb (skip if not scriptable),
    Wi-Fi status, free disk space, screenshot to Desktop, empty Trash (confirm), shutdown/restart (confirm).
  - **web.py:** "search for X" → open Google in default browser; "open youtube / gmail / github"; "play X on YouTube" → open search URL.
  - **productivity.py:** create reminder (Reminders via AppleScript), create note (Notes), read today's calendar events (Calendar via AppleScript, 10 s timeout),
    set a timer ("timer for 5 minutes" → threading.Timer → spoken alert), dictate to clipboard ("copy that …").
  - **media.py:** Music/Spotify play, pause, next, previous, "what's playing".
  - **info.py:** time, date, weather (`https://wttr.in/<city>?format=j1`, city from config, 5 s timeout, graceful offline message),
    top 5 news headlines (an RSS feed from config, parsed with stdlib `xml.etree`), simple math via the LLM.
- **Done when:** a test table in PROGRESS.md lists every command phrase tried and pass/fail. At least 25 phrases pass.

### Phase 6 — Greeting + morning briefing
- `greeting.py`: `greet(kind)` where kind = `login` | `wake`.
  - Time-aware: Good morning (5–12), afternoon (12–17), evening (17–22), "Working late, sir?" (22–5).
  - Login greeting: greeting + time + weather in one sentence + battery if < 30 % + today's first calendar event if any.
  - Wake greeting: shorter ("Welcome back, sir."). Don't repeat the full briefing more than once per 3 hours (store timestamp in `~/mini-jarvis/state.json`).
  - "Jarvis, brief me" / "morning briefing": weather + calendar + 3 headlines, under 45 seconds spoken.
- **Wake-from-sleep detection with no extra dependencies:** a background thread checks `time.time()` every 5 s; a jump > 60 s means the Mac slept → `greet("wake")`.
  Also restart the audio stream after wake (CoreAudio streams often die across sleep).
- **Done when:** running `main.py` greets; sleeping the Mac for 2 min and waking it triggers the wake greeting and the wake word still works.

### Phase 7 — Auto-start + hardening
- `run.sh`: activates the venv, `cd`s to the project, runs `python -m jarvis.main`.
- `launch/com.jarvis.mini.plist`: LaunchAgent with `RunAtLoad=true`, `KeepAlive` (restart on crash, with `ThrottleInterval` 10),
  stdout/stderr to `logs/`. **Do NOT install it into ~/Library/LaunchAgents.** Claude does that step (microphone permission needs manual handling).
- Single-instance lock (pid file) so two Jarvis processes never run.
- A "Jarvis, go to sleep" / "Jarvis, wake up" voice toggle that pauses listening (mic privacy).
- Menu-bar icon: SKIP (would need extra deps).
- Graceful shutdown on SIGTERM.
- **Done when:** `./run.sh` runs for 30 min with no crash; idle CPU < 10 %; RAM of the Python process < 400 MB (Ollama separate); final `du -sh` < 500 MB.
  Write a final summary in PROGRESS.md: every voice command supported, and how to change voice/model/city in `config.toml`.

## 4. config.toml (initial values)
```toml
[user]
name = "sir"            # how Jarvis addresses the user
city = "Delhi"          # for weather; user may change

[llm]
model = "llama3.2:3b"
fallback_model = "gemma2:2b"
url = "http://localhost:11434"

[voice]
engine = "kokoro"       # kokoro | say
kokoro_voice = "bm_george"
speed = 1.0
say_voice = "Daniel"

[wake]
model = "hey_jarvis"
threshold = 0.5

[listen]
silence_seconds = 0.8
max_seconds = 12
followup_seconds = 5

[news]
rss = "https://feeds.bbci.co.uk/news/rss.xml"
```

## 5. PROGRESS.md format
```
# Progress
## Current phase: N — <name> — DONE / IN PROGRESS / BLOCKED
## Size: <du -sh output>
## Phase log
- Phase 1: done — files: … — test: `python -m jarvis.voice "…"` — notes: …
## Issues
- …
## Command test table (Phase 5+)
| Phrase | Expected | Result |
```
