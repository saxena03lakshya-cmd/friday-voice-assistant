# MINI-JARVIS → FRIDAY — Upgrade 2: rename to Friday, natural voice, reliable hearing, real task execution

> Antigravity: JARVIS_BUILD.md RULES still apply, with these changes:
> - Disk budget raised to **700 MB** for ~/mini-jarvis.
> - The LLM for tool use is the ALREADY INSTALLED `qwen2.5-coder:7b` (supports Ollama tools). Do not download other LLMs.
> - Do NOT touch `Friday.app`, `launch/`, or anything in ~/Library. Claude manages startup and permissions.
> - To test the running app: `pkill -f jarvis.main` and the wrapper restarts it within 10 s. Or stop the wrapper with
>   `pkill -f Friday.app/Contents/MacOS/applet` and run `./run.sh` in a terminal.
> - Execute ONE phase per message, update PROGRESS.md (new section "Upgrade 2"), then STOP.

## Evidence from real-use logs (why this upgrade exists)
- Voice breaks between sentences: `voice.py` calls `sd.play()` per sentence → gaps, clicks, restarts.
- Wake word missed: real attempts scored 0.28 / 0.38 against threshold 0.50.
- Names misheard: "send hi to Bhavya" → "text for bear", "BHA/VIA". (base.en model, no name hints.)
- Noise accepted as commands: "(keyboard clicking)", and in the follow-up window Jarvis heard the tail of its own speech ("Here's our address.").
- "Hey Jarvis" itself got transcribed as a command.
- No WhatsApp/messaging skill exists; the regex router + 3B model can't do multi-step tasks.

---

## Phase 8 — Seamless, natural voice
- Replace per-sentence `sd.play` with ONE persistent `sounddevice.OutputStream` (24 kHz, float32) owned by a playback thread that reads from a queue.
  Synthesis thread produces chunks → queue → continuous playback with no gaps. `stop()` clears the queue and outputs silence immediately.
- Chunking: merge sentences so each synthesized chunk is ≥ 80 characters (except the very first, so first audio is fast). Never split mid-sentence.
- Trim leading/trailing silence of each chunk (amplitude < 0.005), then insert exactly 120 ms of silence between sentences and 250 ms after paragraph breaks. Apply a 10 ms fade-in/out per chunk (no clicks).
- Pre-warm Kokoro at startup with a silent dummy synthesis so the first real reply isn't slow.
- Text normalisation before TTS: expand "12:55 AM" → "twelve fifty-five A M", "°C" → "degrees", "%" → "percent", strip markdown/emojis/URLs.
- Voice and speed come from config (`[voice] kokoro_voice`, `speed`); default speed 0.95.
- **Done when:** a 4-sentence reply plays as one continuous stream with no audible gaps or clicks (verify by recording output timestamps: the gap between chunks must be < 150 ms beyond the intended pause).

## Phase 9 — Hearing accuracy
- **RENAME: the assistant is now called "FRIDAY"** (female voice af_heart). Update persona/system prompt ("You are FRIDAY…"), greetings,
  all spoken text, privacy commands ("Friday, go to sleep" / "Friday, wake up"), exit phrase "thank you Friday", logs, PROGRESS.md command reference.
  Keep the Python package folder name `jarvis/` and file paths unchanged (Friday.app/launch are Claude's).
- **NEW WAKE WORD = the single word "Friday"** (no pretrained openWakeWord model exists, and training needs torch — not allowed). Implement transcript-based wake detection, replacing `wakeword.py`'s openWakeWord loop:
  1. Voice activity detection on the 16 kHz stream with the already-present `silero_vad.onnx` (in `.venv/.../openwakeword/resources/models/`, run it with onnxruntime directly) — or energy VAD if silero is awkward. Speech segment = speech start → 0.7 s silence (max 12 s), keep a 300 ms pre-roll.
  2. Quick-check the FIRST 1.5 s of each segment with a tiny model: download `ggml-tiny.en-q5_1.bin` (~31 MB). Run whisper-cli with `--prompt "Friday."`.
  3. Wake if the quick transcript, lowercased and stripped of punctuation, STARTS WITH (fuzzy, ≤ 1 word in) one of: friday, hey friday, ok friday, fri day, fry day, frieda, friday's. Do NOT wake when "friday" appears later in the sentence ("see you on Friday").
  4. On wake: transcribe the WHOLE segment with the small.en model, strip the leading wake phrase, and if a command remains ("Friday, open WhatsApp") execute it directly — no chime/second utterance needed. If only "Friday" was said → chime + "Yes?" and listen for the command.
  5. Ignore speech segments shorter than 0.25 s. Run the quick check in a worker thread so the audio stream never blocks. Log every quick transcript at DEBUG.
  - Wake words list lives in config: `[wake] words = ["friday", "hey friday", "ok friday"]`, `engine = "transcript"`. Delete `hey_jarvis` usage.
  - Target: speech end → wake decision < 0.6 s; idle CPU (silence) < 8 %.
- **Echo guard:** while FRIDAY is speaking AND for 400 ms afterwards, discard mic audio for listening/STT. Barge-in: a segment starting with "Friday" (or "Friday stop") while speaking stops speech. Flush the audio queue before every listen.
- **STT model:** download `ggml-small.en-q5_1.bin` (~190 MB) from huggingface.co/ggerganov/whisper.cpp, switch config to it, delete `ggml-base.en-q5_1.bin`. Keep `-t 6`. Target transcription < 1.2 s.
- **Name/vocabulary hints:** pass `--prompt` to whisper-cli with: "Friday. WhatsApp, Safari, Chrome, Spotify, YouTube." + the user's top 60 contact first names (from Phase 11's contact cache). This strongly fixes Indian name spelling.
- **Transcript cleaning:** drop anything in () or [] ; strip the leading wake phrase (+ punctuation) from the command; if what remains is empty, say "Yes?" and listen again.
- **Follow-up window:** only accept follow-up speech if it lasted ≥ 0.6 s and RMS is ≥ 2× the calibrated ambient level; otherwise return to wake-word mode silently.
- **Done when:** in a scripted test with 10 prerecorded WAVs (generate them with Kokoro voices, mixed with low noise), wake + transcription succeed ≥ 9/10, and noise-only WAVs produce no command.

## Phase 10 — Agent brain with real tool calling
- Replace the regex-first router with an **Ollama native tool-calling agent** (`/api/chat` with `tools=[...]`) using `qwen2.5-coder:7b`.
  Keep a tiny regex fast-path ONLY for: time, date, volume up/down/mute, pause/play/next, stop. Everything else → agent.
- Expose every existing skill as a tool with a JSON schema (name, description, typed params). Add these generic tools:
  - `run_shortcut(name)` / `list_shortcuts()`: macOS Shortcuts via `shortcuts run` / `shortcuts list`. (Any automation the user builds in the Shortcuts app becomes a Jarvis ability.)
  - `find_file(query)` via `mdfind -name`, `open_path(path)`, `open_url(url)`
  - `type_text(text)` and `press_keys(combo)` via System Events (front app); `get_frontmost_app()`
  - `ask_user(question)`: Jarvis speaks the question and returns the transcribed answer (for clarifications)
- Agent loop: up to 6 tool calls per request; feed results back; final reply spoken (1–2 sentences, persona rules from brain.py).
  Destructive or outward-facing tools (send message, shutdown, empty trash, delete) MUST go through a confirmation tool before executing.
- Latency: preload the model at startup (`keep_alive: "60m"`, empty prompt). If the agent will call a tool, speak a short acknowledgement immediately ("On it, sir.") while it works.
- Conversation memory: keep last 10 turns including tool results, so "send it to him too" works.
- Plain chat (no tool needed) still answers in persona.
- **Done when:** `tests/agent_eval.py` (text-only, no audio, mocks side-effecting tools) runs 40 commands and picks the correct tool + args for ≥ 36. Include messy phrasings like "yo open whatsapp and text bhavya hi", "what's on my calendar", "make it quieter", "remind me at 6 to call mom". Report median latency to first tool call.

## Phase 11 — Messaging: WhatsApp + iMessage
- `skills/contacts.py`: read all contacts (name + phone numbers) from macOS Contacts via one AppleScript call; cache to `state/contacts.json`, refresh every 24 h.
  `find_contact(spoken_name)` → fuzzy match (difflib ratio + first-name match + phonetic-ish lowercase compare). If 2+ close matches, return them so the agent asks "Bhavya Sharma or Bhavya Jain, sir?"
- `skills/whatsapp.py`: `send_whatsapp(contact_name, message)`:
  1. resolve contact → phone; normalise to digits with country code (default `+91` from config `[user] country_code`).
  2. open `whatsapp://send?phone=<digits>&text=<urlencoded message>` (WhatsApp desktop is installed at /Applications/WhatsApp.app).
  3. wait until WhatsApp is frontmost (poll up to 8 s), wait 1.2 s for the chat to load.
  4. confirmation: speak "Sending 'hi' to Bhavya on WhatsApp. Shall I send it?" → on yes, `keystroke return` via System Events. Config `[messaging] confirm_before_send = true` (if false, send immediately and say "Sent.").
  5. if the keystroke fails (Accessibility not granted), leave the draft open and say "The draft is ready, sir. I need Accessibility permission to press send."
- The LLM composes the message text when the user describes it ("tell her I'll be 10 minutes late" → "Hey, I'll be 10 minutes late!"). Speak back the exact text before sending.
- `skills/imessage.py`: `send_imessage(contact_name, message)` via Messages AppleScript (`send ... to buddy`), same confirmation flow.
- **Done when:** end-to-end voice test "Friday, send hi to <a real contact> on WhatsApp" opens the right chat with "hi" pre-filled and asks for confirmation; "yes" sends it. Test with the user's own number first if they provide it in config `[messaging] test_contact`.

## Phase 12 — Polish + report
- Remove dead code from the old router. Update the command reference in PROGRESS.md.
- Measure and record: wake→chime latency, end-of-speech→first-audio latency for chat and for a tool task, idle CPU, RAM, `du -sh`.
- List anything that still fails and why.

---
### KICKOFF PROMPT (paste into Antigravity)
```
Read UPGRADE_2.md completely (and the RULES section of JARVIS_BUILD.md, with the overrides at
the top of UPGRADE_2.md). Execute ONLY Phase 8, update PROGRESS.md under "Upgrade 2", then stop.
```
### FOLLOW-UP PROMPT
```
Continue with the next phase in UPGRADE_2.md. Only that phase, update PROGRESS.md, then stop.
```
- Phase 8 note: voice/lang come from config `[voice] kokoro_voice` and `kokoro_lang` (user chose af_heart, en-us). Keep both configurable.
