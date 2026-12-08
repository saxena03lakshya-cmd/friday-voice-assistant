# Progress
## Current phase: Phase 12 (Polish + report) — DONE (Upgrade 2 Complete)
## Size: 615M
## Upgrade 2
### Phase log
- Phase 8: done — files: jarvis/voice.py, jarvis/config.py, config.toml — test: `.venv/bin/python -m jarvis.voice` — notes: Replaced per-sentence playback with ONE persistent sounddevice.OutputStream (24 kHz, float32) owned by a dedicated playback thread consuming from an audio queue; low-latency first chunk emitted immediately; subsequent sentences merged to >= 80 characters without mid-sentence splits; trimmed leading/trailing silence (amplitude < 0.005), applied 10 ms linear fade-in and fade-out per chunk, and inserted exact pause silence (120 ms between sentences, 250 ms after paragraph breaks); text normalization before TTS expands times ("12:55 AM" -> "twelve fifty-five A M"), units ("°C" -> "degrees", "%" -> "percent"), and strips markdown, emojis, and URLs; Kokoro pre-warmed at startup with silent dummy synthesis; configurable voice (af_heart), lang (en-us), and speed (0.95); verified 4-sentence playback continuity with gap between chunks measured at 0.024-0.051 ms beyond intended pause (well within < 150 ms target); directory footprint 447M (under 700M budget).
- Phase 9: done — files: config.toml, jarvis/__init__.py, jarvis/config.py, jarvis/wakeword.py, jarvis/stt.py, jarvis/listen.py, jarvis/voice.py, jarvis/brain.py, jarvis/greeting.py, jarvis/router.py, jarvis/main.py, jarvis/audio.py, jarvis/skills/*.py, run.sh, models/ggml-tiny.en-q5_1.bin, models/ggml-small.en-q5_1.bin, tests/test_phase9_hearing.py — test: `.venv/bin/python tests/test_phase9_hearing.py` and `.venv/bin/python -m jarvis.stt` — notes: Renamed assistant persona, spoken prompts, privacy commands ("Friday, go to sleep" / "Friday, wake up"), exit phrase ("thank you Friday"), and logs to FRIDAY (keeping jarvis/ package paths unchanged); replaced openWakeWord hey_jarvis with Silero VAD (onnxruntime on silero_vad.onnx: 300 ms pre-roll, 0.7 s silence end, 12 s max, ignores < 0.25 s) + worker-thread tiny.en quick-check (--prompt "Friday.", logged at DEBUG, median decision 212 ms < 0.6 s target) + fuzzy start match (<= 1 word in); full segment transcribed via small.en (-t 6, 0.71 s < 1.2 s target) with app/contact prompt hints; deleted ggml-base.en-q5_1.bin; implemented 400 ms echo guard, barge-in speech interruption, ()/[] cleaning, wake-phrase stripping with one-shot command execution or chime+"Yes?", and follow-up gating (>= 0.6 s and >= 2x ambient RMS); scripted 10-WAV Kokoro + noise test passed 10/10 with 0 noise/click/mid-sentence false wakes; idle Silero VAD CPU 0.26% (< 8% target); disk usage 614M (under 700M budget).
- Phase 10: done — files: jarvis/brain.py, jarvis/router.py, jarvis/skills/tools.py, jarvis/skills/__init__.py, jarvis/main.py, jarvis/config.py, config.toml, tests/agent_eval.py — test: `.venv/bin/python tests/agent_eval.py`, `.venv/bin/python -m jarvis.brain`, `.venv/bin/python -m jarvis.router`, `.venv/bin/python -m jarvis.skills.tools` — notes: Replaced regex-first router with Ollama native tool-calling agent (/api/chat with tools=[...]) using qwen2.5-coder:7b (extracting both native tool_calls and JSON tool payloads); slimmed router.py fast-path ONLY to time, date, volume up/down/mute, pause/play/next, stop; exposed all existing skills + new generic OS tools (run_shortcut, list_shortcuts, find_file, open_path, open_url, type_text, press_keys, get_frontmost_app, ask_user, confirm_action) as 44 typed JSON schemas; enforced up to 6 tool calls per turn with confirmation gate before destructive/outward actions; added startup model preload (keep_alive="60m", empty prompt), immediate "On it, sir." acknowledgement on tool calls, and 10-turn conversation memory retaining tool calls/results; 40-command agent_eval.py passed 40/40 (target >= 36) with median first-tool latency 2241 ms, plain chat without tools verified, confirmation refusal verified, and multi-turn tool memory verified; disk usage 615M (under 700M budget).
- Phase 11: done — files: jarvis/skills/contacts.py, jarvis/skills/whatsapp.py, jarvis/skills/imessage.py, jarvis/skills/tools.py, jarvis/skills/__init__.py, jarvis/brain.py, jarvis/main.py, jarvis/config.py, config.toml, state/contacts.json, tests/test_phase11_messaging.py, tests/agent_eval.py — test: `.venv/bin/python tests/test_phase11_messaging.py`, `.venv/bin/python -m jarvis.skills.contacts`, `.venv/bin/python -m jarvis.skills.whatsapp`, `.venv/bin/python -m jarvis.skills.imessage` — notes: Implemented contacts.py reading macOS Contacts in one AppleScript call with 24 h caching to state/contacts.json (feeding top 60 first names to Whisper hints), phone normalization with [user].country_code (+91), and fuzzy/phonetic matching returning ambiguous candidates for agent disambiguation; implemented whatsapp.py (whatsapp://send deep link, 8 s frontmost poll + 1.2 s chat load wait, exact-text confirmation before System Events keystroke return, graceful Accessibility fallback) and imessage.py (Messages AppleScript send with same [messaging].confirm_before_send flow); registered find_contact, send_whatsapp, and send_imessage tools in brain.py; verified mocked messaging flows, Accessibility fallback, and qwen2.5-coder:7b message composition; live macOS Contacts returned 0 phone-bearing cards and [messaging].test_contact is unset so live send remains unverified until Contacts/test_contact and Accessibility are configured; disk usage 615M (under 700M budget).
- Phase 11b: done — files: jarvis/skills/whatsapp.py, jarvis/skills/contacts.py, tests/test_phase11_messaging.py — test: `.venv/bin/python tests/test_phase11_messaging.py` — notes: Removed send_whatsapp dependency on Apple Contacts by adding WhatsApp Desktop UI search fallback when find_contact returns no phone number (activates WhatsApp, presses Cmd+F, types spoken name, waits 1.5 s, presses Down then Return to open top chat, reads opened chat name and speaks "I found <name>." before spoken confirmation, types ASCII via keystroke or non-ASCII via pbcopy + Cmd+V, then presses Return on confirmation); added spoken phone number extraction (both raw digits like "98xxxxxxxx" and spoken digit words) directly opening whatsapp://send without Contacts; mocked Phase 11b test suite passed; disk usage 615M (under 700M budget).
- Phase 12: done — files: jarvis/main.py, jarvis/router.py, PROGRESS.md — test: full suite (`tests/test_phase9_hearing.py`, `tests/test_phase11_messaging.py`, `tests/agent_eval.py`, and all module self-tests) — notes: Removed dead confirmation helper (`_has_pending_confirmation`) from old router integration and unused `args` unpacking in router.py; updated Supported Voice Commands Reference in PROGRESS.md; measured and recorded full Upgrade 2 latency, CPU, RAM, and disk metrics plus remaining limitations below; all verification suites passed 100% after final edits (10/10 hearing WAVs, 40/40 agent evals, 4/4 messaging suites).

### Upgrade 2 Benchmark Report (Phase 12)
| Metric | Measured Result | Target / Budget |
|---|---|---|
| Wake quick-check decision (`tiny.en`) | **253 ms** median (10-WAV), **392 ms** standalone | < 600 ms |
| Wake -> chime latency (quick-check + `small.en` verify + chime) | **1739 ms** (0 ms chime needed when command accompanies "Friday") | — |
| End-of-speech -> first-audio (Plain Chat) | **1.76 s** (`0.76 s` STT + `0.65 s` LLM + `0.36 s` Kokoro 1st chunk) | — |
| End-of-speech -> first-audio (Tool Task `"On it, sir."` ack) | **1.73 s** (`0.74 s` STT + `972 ms` 1st tool call; `7.82 s` full reply cycle) | — |
| Agent tool selection accuracy (`agent_eval.py`) | **40/40** (median first-tool latency **1252 ms**) | >= 36/40 |
| Hearing wake + transcription (`test_phase9_hearing.py`) | **10/10** Kokoro + noise WAVs, **0** noise/click/mid-sentence false wakes | >= 9/10 |
| Steady-state idle CPU (Audio Input + Silero VAD + VoiceEngine) | **3.76%** of one core (Silero VAD alone: **0.29%**) | < 8% |
| Python Process Resident RAM (RSS) | **213.2 MB** (`qwen2.5-coder:7b` runs separately in Ollama daemon) | — |
| Directory Disk Footprint (`du -sh ~/mini-jarvis`) | **615M** | < 700M |

### Known Limitations & Failures (What Still Fails and Why)
1. **Live WhatsApp / iMessage End-to-End Voice Send**: Not executed live because macOS Contacts on this machine returned `0` phone-bearing cards and `[messaging].test_contact` in `config.toml` is empty (`""`). Setting `test_contact` or populating Contacts (and granting Contacts access to `Friday.app`) enables live testing.
2. **macOS Accessibility Dependency for UI Actions**: `type_text`, `press_keys`, `get_frontmost_app`, and `send_whatsapp`'s final `keystroke return` require Accessibility permission on `Friday.app`. Without it, `send_whatsapp` opens the pre-filled chat draft cleanly and speaks `"The draft is ready, sir. I need Accessibility permission to press send."`
3. **Clamshell Closed Audio Blocking**: When the MacBook Air lid is closed, macOS CoreAudio suspends speaker hardware (`Observed clamshell state change: Closed`), causing blocking `sd.OutputStream.write()` calls to pause until the display/speakers wake.
4. **Cold-Start Calendar Timeout**: `get_calendar_events` occasionally exceeds its 10 s `osascript` timeout on first launch when `Calendar.app` is closed and must warm up.

## Phase 1–7 (Build 1)
### Phase log
- Phase 1: done — files: .gitignore, config.toml, requirements.txt, models/kokoro-v1.0.int8.onnx, models/voices-v1.0.bin, jarvis/__init__.py, jarvis/config.py, jarvis/voice.py, jarvis/skills/__init__.py — test: `.venv/bin/python -m jarvis.voice "Good evening, sir. All systems are online."` — notes: Kokoro ONNX model loaded and verified with bm_george British voice; low-latency sentence-by-sentence streaming pipelining and stop() interruption implemented; macOS say -v Daniel fallback tested; logging configured to logs/jarvis.log with 1 MB rotation; disk usage 295M (under 500M budget).
- Phase 2: done — files: jarvis/audio.py, jarvis/wakeword.py, requirements.txt, models/melspectrogram.onnx, models/embedding_model.onnx, models/hey_jarvis_v0.1.onnx, models/silero_vad.onnx — test: `.venv/bin/python -m jarvis.wakeword` and `.venv/bin/python -m jarvis.audio` — notes: Shared 16 kHz mono InputStream implemented in audio.py; openWakeWord hey_jarvis ONNX model loaded; soft 120 ms sine chime on trigger with 2-second cooldown and model buffer reset; tested 60s live idle listening with 0 false triggers; idle CPU usage measured at 3.91% of one core (target < 10%); disk usage 457M (under 500M budget).
- Phase 3: done — files: models/ggml-base.en-q5_1.bin, jarvis/listen.py, jarvis/stt.py — test: `.venv/bin/python -m jarvis.stt` and `.venv/bin/python -m jarvis.listen` — notes: Downloaded 57 MB ggml-base.en-q5_1.bin; removed bundled wheel test suites to keep footprint at 446M (under 500M budget); listen.py auto-calibrates ambient noise (0.5s), records with rolling pre-buffer, and cuts off on 0.8s silence (or 5s timeout); stt.py runs whisper-cli to transcribe with non-speech token filtering; transcription latency measured at 0.30s (target < 2.0s).
- Phase 4: done — files: jarvis/brain.py, jarvis/main.py — test: `.venv/bin/python -m jarvis.brain` and `.venv/bin/python -m jarvis.main` — notes: Ollama streaming with llama3.2:3b (keep_alive: 30m); JARVIS persona prompt with live date/time/user injection; 8-turn RAM memory with 10-minute idle expiry; sentence boundary streaming pipelined directly to voice synthesis; full conversation loop in main.py with 5s follow-up window, exit phrase detection ("stop", "that's all", etc.), and speech interruption support; end of speech to first spoken word latency measured at 0.79s (target < 3.0s); disk usage 447M (under 500M budget).
- Phase 5: done — files: jarvis/router.py, jarvis/skills/apps.py, jarvis/skills/system.py, jarvis/skills/web.py, jarvis/skills/productivity.py, jarvis/skills/media.py, jarvis/skills/info.py — test: `.venv/bin/python -m jarvis.router` and test suite across 31 commands — notes: Implemented fast regex/keyword intent matcher with fallback to Ollama JSON format classifier; implemented 6 skill modules using subprocess argument lists (open, osascript, pmset, screencapture, pbcopy); confirmation gate enforced for destructive actions (empty trash, shutdown, restart); 31 command phrases tested and passing (target at least 25); disk usage 447M (under 500M budget).
- Phase 6: done — files: jarvis/greeting.py, jarvis/router.py, jarvis/main.py, state.json — test: `.venv/bin/python -m jarvis.greeting` and `.venv/bin/python -m jarvis.main` — notes: Time-aware greetings (morning/afternoon/evening/night); login greeting combines time, weather, battery warning if < 30%, and first calendar event; wake greeting prevents repeat briefings within 3 hours via state.json; morning briefing command delivers weather, calendar, and top 3 headlines under 45s; background wake-from-sleep detector monitors time jumps > 60s and recovers CoreAudio InputStream and wakeword buffers; disk usage 447M (under 500M budget).
- Phase 7: done — files: run.sh, launch/com.jarvis.mini.plist, jarvis/main.py — test: `./run.sh` standalone test, PID lock verification, memory and CPU checks — notes: Added executable run.sh; generated validated LaunchAgent plist with KeepAlive and ThrottleInterval 10 (not installed in ~/Library/LaunchAgents per instructions); implemented single-instance lock via jarvis.pid; implemented voice privacy mode ("Jarvis, go to sleep" / "Jarvis, wake up"); clean atexit and signal shutdown handlers for SIGINT/SIGTERM; steady-state idle CPU measured at 7.07% of one core (target < 10%); resident memory 381 MB (target < 400 MB); final directory size 447M (target < 500 MB).
## Issues
- None.
## Command test table (Phase 5+)
| Phrase | Expected | Result |
|---|---|---|
| what time is it | Time report | PASS |
| what's the date | Date report | PASS |
| what is the weather | Weather report | PASS |
| what's in the news | News headlines | PASS |
| calculate 45 * 12 | Arithmetic answer | PASS |
| how much battery | Battery percentage | PASS |
| how much disk space | Disk space in GB | PASS |
| volume up | Volume increased | PASS |
| volume down | Volume decreased | PASS |
| set volume to 40 | Volume set to 40 | PASS |
| toggle mute | Mute toggled | PASS |
| wifi status | Wi-Fi connection status | PASS |
| take a screenshot | Screenshot saved to Desktop | PASS |
| empty trash | Confirmation question | PASS |
| no | Operation cancelled | PASS |
| shutdown | Shutdown confirmation question | PASS |
| cancel | Operation cancelled | PASS |
| search for quantum computing | Search Google for query | PASS |
| open youtube | Open YouTube site | PASS |
| open github | Open GitHub site | PASS |
| play lofi hip hop on youtube | Play on YouTube | PASS |
| open Safari | Open Safari app | PASS |
| close Safari | Close Safari app | PASS |
| create a reminder to buy milk | Create Reminder in Reminders app | PASS |
| note that project deadline is tomorrow | Create note in Notes app | PASS |
| what do i have today | Calendar events | PASS |
| timer for 10 seconds | Set background timer | PASS |
| copy that hello world | Copy text to clipboard | PASS |
| play music | Start media playback | PASS |
| pause music | Pause media playback | PASS |
| what's playing | Report current track | PASS |

## Supported Voice Commands Reference
### Core & Conversation Controls
- **"Friday"** / **"Hey Friday"** / **"OK Friday"**: Wake word; executes trailing command directly (e.g. "Friday, open WhatsApp"), or plays soft chime + "Yes?" and listens.
- **"Friday"** / **"Friday stop"** (while speaking): Barge-in stops FRIDAY's current speech immediately.
- **"stop"** / **"that's all"** / **"thank you Friday"** / **"goodbye"**: Exits conversation and returns to standby.
- **"Friday, go to sleep"** / **"pause listening"**: Enters microphone privacy mode.
- **"Friday, wake up"** / **"resume listening"**: Resumes active listening from privacy mode.

### Greetings & Briefings
- **"Friday, brief me"** / **"morning briefing"**: Speaks weather, calendar, and top 3 headlines in under 45 seconds.
- **Login Greeting**: Spoken automatically on startup (salutation, time, weather, battery warning if < 30%, first calendar event).
- **Wake Greeting**: Spoken automatically when waking from sleep ("Welcome back, sir." with 3-hour briefing cooldown).

### System Controls
- **"how much battery"** / **"battery status"**: Speaks battery percentage and charging state.
- **"how much disk space"** / **"storage"**: Speaks free disk space in GB.
- **"volume up"** / **"volume down"**: Adjusts output volume by 10%.
- **"set volume to <0-100>"**: Sets output volume to specified level.
- **"toggle mute"** / **"mute"** / **"unmute"**: Toggles audio mute.
- **"wifi status"**: Speaks current Wi-Fi network name.
- **"take a screenshot"**: Saves full screenshot to `~/Desktop`.
- **"lock screen"**: Locks display immediately.
- **"sleep"**: Puts the Mac to sleep.
- **"empty trash"**: Asks "Shall I proceed, sir?"; empties Trash upon confirmation.
- **"shutdown"**: Asks "Shall I proceed, sir?"; shuts down upon confirmation.
- **"restart"**: Asks "Shall I proceed, sir?"; restarts upon confirmation.

### Applications & Web
- **"open <app>"** (e.g. "open Safari", "open Chrome", "open Visual Studio Code"): Launches app with fuzzy matching.
- **"close <app>"** / **"quit <app>"**: Closes application via AppleScript.
- **"search for <query>"** / **"google <query>"**: Searches Google in default browser.
- **"open <site>"** (e.g. "open YouTube", "open GitHub", "open Gmail", "open Reddit"): Opens website.
- **"play <query> on youtube"**: Opens YouTube search results.

### Productivity, Files & Automation
- **"create a reminder to <task>"**: Adds reminder in Apple Reminders.
- **"note that <text>"**: Creates note in Apple Notes.
- **"what do I have today"** / **"calendar"**: Reads today's scheduled Calendar events.
- **"timer for <N> minutes/seconds"**: Starts asynchronous countdown timer with spoken alert.
- **"copy that <text>"**: Copies text to macOS clipboard via `pbcopy`.
- **"find <filename>"**: Searches files on Mac via Spotlight (`mdfind -name`).
- **"open <path/url>"**: Opens a local file/folder path or HTTP/HTTPS URL.
- **"what shortcuts do I have"** / **"run <shortcut name> shortcut"**: Lists or executes macOS Shortcuts (`shortcuts list` / `shortcuts run`).
- **"type <text>"** / **"press <combo>"** / **"which app is open"**: Types text, sends keyboard shortcuts, or reads the frontmost app via System Events.

### Messaging (WhatsApp + iMessage)
- **"send hi to <contact or phone> on WhatsApp"** / **"tell <contact> I'll be 10 minutes late on WhatsApp"**: Resolves contact or spoken phone number (`98xxxxxxxx`) via Contacts/`whatsapp://send`, or falls back to WhatsApp Desktop search (`Cmd+F` $\to$ `Down` $\to$ `Return`) if not in Contacts; speaks `"I found <chat name>."` and exact text for yes/no confirmation before pressing Return.
- **"send an iMessage to <contact> saying <text>"**: Sends via Apple Messages AppleScript with the same exact-text confirmation flow.

### Media & Entertainment
- **"play music"** / **"resume music"**: Plays Apple Music / Spotify.
- **"pause music"**: Pauses Apple Music / Spotify.
- **"next song"** / **"next track"**: Skips to next track.
- **"previous song"**: Plays previous track.
- **"what's playing"**: Speaks current track title and artist.

### Information & Knowledge
- **"what time is it"**: Speaks current time (fast-path).
- **"what's the date"**: Speaks current date (fast-path).
- **"what is the weather [in <city>]"**: Speaks current temperature and conditions via wttr.in.
- **"what's in the news"** / **"headlines"**: Speaks top 5 BBC news headlines.
- **"calculate <expression>"** (e.g. "calculate 45 * 12"): Computes math.
- **General conversational queries**: Answered in 1–2 short spoken sentences by Ollama `qwen2.5-coder:7b` (10-turn tool-aware memory; plain chat uses no tools).

## How to Configure Settings in `config.toml`
All user settings are located in [config.toml](file:///Users/lakshyasaxena/mini-jarvis/config.toml):

```toml
[user]
name = "sir"            # How FRIDAY addresses you (e.g., "Tony", "sir")
city = "Delhi"          # City for weather queries (e.g., "London", "New York")
country_code = "+91"    # Default country code for messaging phone numbers

[llm]
model = "qwen2.5-coder:7b"    # Primary local Ollama tool-calling model
fallback_model = "llama3.2:3b" # Fallback Ollama model
url = "http://localhost:11434"
keep_alive = "60m"

[voice]
engine = "kokoro"       # "kokoro" (high-quality local neural) or "say" (macOS built-in)
kokoro_voice = "af_heart"  # Voice name (default: "af_heart")
kokoro_lang = "en-us"      # Kokoro language code
speed = 0.95               # Speech rate (0.8 - 1.2)
say_voice = "Daniel"       # Fallback macOS voice name

[wake]
engine = "transcript"
words = ["friday", "hey friday", "ok friday"]

[stt]
model = "models/ggml-small.en-q5_1.bin"
tiny_model = "models/ggml-tiny.en-q5_1.bin"
threads = 6

[listen]
silence_seconds = 0.8   # Silence duration to conclude speech
max_seconds = 12        # Maximum recording duration
followup_seconds = 5    # Duration to listen without wake word during conversations

[news]
rss = "https://feeds.bbci.co.uk/news/rss.xml" # RSS feed for news headlines

[messaging]
confirm_before_send = true # Speak exact text and ask "Shall I send it?" before sending
test_contact = ""          # Optional phone number or contact name for testing
```

## Upgrade 3 (done by Claude, 1 Dec) — UPGRADE_3.md phases 13–16 are COMPLETE, do not redo
- Speed: router.py fast path (open/close app, sites, folders, search, YouTube, weather incl. "what's it like outside", volume, media, screenshot, lock, battery, WhatsApp "text/tell/send X to Y", power-off) — zero LLM. Agent: no 2nd LLM round for self-spoken tools (SELF_SPOKEN_TOOLS), "On it." only for slow tools, fixed num_ctx 8192, brief persona, no "Yes?" on bare wake (chime + HUD), command silence 0.55 s. TIMING line per turn in jarvis.log.
  Measured: fast path ~1.0 s end-of-speech→reply; agent actions 1.3–2.1 s; chat 0.55 s; two-step 3.4 s (was ~10 s).
- Accuracy: jarvis/vocab.py (vocab.txt + state/usage.json + contacts → whisper prompt; spelled letters joined; phonetic name correction "Bhabhaya"/"BHA/VIA"/"Spinning BHAVYA" → Bhavya; names recorded after successful sends).
- HUD: hud/FridayHUD.swift + hud/index.html → hud/FridayHUD.app (140 KB, build with hud/build.sh). jarvis/hud.py sends UDP 127.0.0.1:47474. States listening/thinking/speaking/done/shutdown; 0.8 % CPU idle. Icon: hud/friday_icon.png, hud/Friday.icns.
- Power-off: "Friday, turn off completely" → goodbye, HUD collapse, LLM unloaded (keep_alive 0), HUD + wrapper + main exit. Verified: zero processes, 0 models loaded. Next launch says "FRIDAY online." if briefed < 3 h ago.
- Fixed pre-existing crash: wakeword.monitor_barge_in referenced undefined diag_vad (barge-in never worked before).

## Upgrade 4 (Claude, 1 Dec 2026, afternoon)
- **F5 toggle**: `hud/FridayKey.app` (LaunchAgent `com.friday.key`, build/install `hud/build_key.sh`) remaps the
  top-row Dictation key to F5 (hidutil) and registers F5 globally (Carbon hotkey). F5 = wake / close FRIDAY via
  UDP 47475 (`jarvis/hotkey.py`); if FRIDAY is off it launches Friday.app. Log: `logs/fridaykey.log`.
- **Apple Music fixed**: real cause was Music's catalogue erroring ("Something went wrong") and Music's window
  living on another Space, so keystrokes hit Chrome. Now `jarvis/skills/music_ui.py` drives Music through the
  Accessibility API (pyobjc): open music:// link -> press Play (single) / double-click the song row -> verify in
  mini player -> switch back to the previous app. Auto-restarts Music if the catalogue errors. ~2-4 s.
- **Responsiveness**: listen() uses Silero VAD (a chime-polluted noise calibration no longer deafens her);
  Ollama keep_alive = -1 (model never unloads while FRIDAY runs); song search requests run in parallel.
- **WhatsApp safety**: never types unless WhatsApp is verified frontmost (stops instead of typing into Chrome).
- **Teaching FRIDAY**: `commands.toml` (own voice routines), `about_me.md` (personal facts in the prompt),
  `logs/misses.txt` (requests she couldn't do = list of skills to add next).
