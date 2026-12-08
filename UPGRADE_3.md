> STATUS: Phases 13–16 were implemented by Claude on 1 Dec (see PROGRESS.md "Upgrade 3"). Only Phase 17 polish remains.

# FRIDAY — Upgrade 3: speed, accuracy, arc-reactor HUD, power-off

> Antigravity: RULES of JARVIS_BUILD.md + overrides at top of UPGRADE_2.md still apply. Disk budget 720 MB.
> Swift is available (`/usr/bin/swiftc`, Swift 6.3) — allowed ONLY for the HUD app in Phase 15. No Xcode project, no SPM packages.
> Do NOT edit or re-sign `Friday.app` (re-signing resets the user's mic/Accessibility permissions). Do NOT kill it during tests:
> run tests with `./run.sh` only after `pkill -f jarvis.main` if needed; at the end of each phase run `open ~/mini-jarvis/Friday.app` so FRIDAY is running again.
> ONE phase per message. Update PROGRESS.md under "## Upgrade 3", then stop.

## Evidence from real use (logs, 1 Dec)
"Friday" → "Open Chrome" took ~10 s end to end:
- wake → user's command transcribed: 3.1 s (chime + spoken "Yes?" + listening + 0.7 s end silence)
- agent picks `open_app`: 1.2 s (OK)
- **after the tool, a second LLM round wrote "Chrome is now open, sir. How can I assist you further?" + TTS: 4.6 s** ← biggest waste
- Names misheard: "Bhavya" → "Bhabhaya", "Spinning BHAVYA" (Contacts on this Mac is empty, so there are no name hints).
- The agent put the misheard name into the message text ("Bhabhaya Hai").

---

## Phase 13 — Speed (target: simple command < 2.5 s from end of speech to action + spoken confirmation started)
1. **No second LLM round for action tools.** Every tool returns `{"ok": bool, "say": "<short spoken line>", "data": ...}`.
   For action tools (open/close app, open url/path, volume, media, screenshot, reminders, notes, timer, clipboard, messages, shortcuts)
   speak `say` directly ("Opening Chrome.") and END the turn. Only info tools whose data needs phrasing (weather, calendar, news, find_file results, battery, disk)
   may get a second LLM round, and only if `say` is empty.
2. **Bigger regex fast path (zero LLM)**, run BEFORE the agent: open/launch/start X, close/quit X, open <website>, search (for) X, play X on youtube,
   weather (in X), volume up/down/set N/mute, pause/play/next/previous, screenshot, lock screen, battery, time/date,
   "send/text/message <name> <msg> (on whatsapp)" and "tell <name> <msg>" → send_whatsapp. Unknown or ambiguous → agent.
3. **Bare "Friday"**: no spoken "Yes?". Only the chime + HUD appears (Phase 15), then listen immediately.
4. **Listening end-of-speech silence** 0.7 s → 0.55 s for commands (config), keep 0.7 s for the wake segment.
5. **Prompt caching:** system prompt + tool schemas must be byte-identical on every request (Ollama reuses the KV cache for an identical prefix).
   Move date/time/frontmost app into a short context line at the END of the latest user message. Fixed `num_ctx` (8192) — never change it at runtime.
   Send only the tools relevant to the request when easy (e.g. group tools; always include the generic ones), but keep the ordering stable.
6. **Persona brevity:** replies max 1 sentence for actions, max 2 for answers. Never end with "How can I assist you further?" or similar.
7. Log a per-turn timing line: `TIMING wake=… listen=… stt=… route=fast|agent llm1=… tool=… llm2=… tts_first_audio=… total=…`.
- **Done when:** 20 typical commands run through a text harness + 5 real voice tests; median total for fast-path commands < 1.5 s, agent action commands < 3 s. Record the table.

## Phase 14 — Accuracy
1. **Vocabulary file** `vocab.txt` (one word/name per line, user-editable) + names from WhatsApp fallback chats + Contacts cache → whisper `--prompt`
   ("Friday. " + comma-joined names, max ~200 chars, most-used first). Track names the user successfully messaged in `state/usage.json` and rank them first.
   Seed `vocab.txt` with: Bhavya.
2. **Spelling mode:** if the user spells ("B H A V Y A", "b-h-a-v-y-a", "spelled B H…") join single letters into a word and use it as the name.
3. **Name correction:** before any message tool, fuzzy-match the spoken name against vocab + contacts + recent chats (difflib, phonetic lowercase,
   handle "bh"/"b", "v"/"w", "aa"/"a" variants) — "Bhabhaya" must resolve to "Bhavya".
4. **Message text must never contain the recipient's name or wake word by accident.** "Text Bhavya hi" → recipient Bhavya, message "hi".
   Add 10 such cases to agent_eval.
5. **Confirmation readback:** "Send 'hi' to Bhavya on WhatsApp?" Accept yes/yeah/send it/go ahead; "no/cancel/wait" aborts; anything else = correction of the message text.
6. WhatsApp fallback when there's no phone number (if Phase 11b isn't done yet): WhatsApp search (cmd+f) → type name → open top chat → type message → confirm → Return.
- **Done when:** agent_eval ≥ 47/50, including the 10 name/message-split cases and 5 misspelled-name cases.

## Phase 15 — Siri-style arc-reactor HUD (native overlay)
Build `hud/FridayHUD.swift` → compiled with `swiftc -O` to `hud/FridayHUD.app` (create the bundle folder + Info.plist with `LSUIElement=true` by hand; ad-hoc codesign).
It hosts a `WKWebView` that loads `hud/index.html` (local file, no network, no frameworks; plain canvas/JS/CSS).
- **Window:** borderless, transparent background, non-activating, click-through (`ignoresMouseEvents = true`), level `.statusBar`,
  `collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]`, 360×420 pt, bottom-right of the main screen with a 24 pt margin
  (position configurable: `[hud] position = "bottom-right" | "center"`). Retina-sharp (devicePixelRatio).
- **Look (original design, inspired by the user's reference image — do NOT copy any film logo or "Avengers" text):**
  dark translucent disc (rgba(18,10,6,0.82)) with a soft orange outer glow; colours orange `#FF7A1A`, deep orange `#C8500A`, teal accent `#2EC4B6`, warm white text.
  Layers from outside in: thin full ring with 60 tick marks; a thick segmented arc band (≈ 240°, 18 segments with gaps); a teal arc (≈ 70°) with a 3-dot cluster;
  a second thin ring; 4 small dot clusters at 45° offsets; faint concentric inner circles + crosshair; centre text **"F.R.I.D.A.Y."** in a wide geometric font
  (system "Avenir Next Condensed"/"Helvetica Neue" bold, letter-spacing 0.12em); faint grid texture inside the disc.
- **States** (driven by JSON messages over UDP `127.0.0.1:47474`: `{"state": ..., "level": 0..1, "text": "..."}`):
  - `hidden`: window fully transparent (alpha 0) — zero drawing (stop requestAnimationFrame) so it uses ~0 CPU/GPU.
  - `listening`: appears with 250 ms scale(0.85→1) + fade-in; rings rotate slowly in opposite directions; the thick band segments light up proportional to mic `level`
    (Python sends RMS ~20×/s while listening); live caption below the ring shows the partial/final transcript.
  - `thinking`: band dims, teal arc spins fast, segments chase around like a loader.
  - `speaking`: inner glow + centre text pulse with TTS output `level` (send ~20×/s from the playback thread); caption shows FRIDAY's reply text.
  - `done`: hold 1.5 s then fade out to `hidden`.
  - `shutdown`: rings collapse inward + fade (800 ms), then the HUD process exits.
- **Python side:** `jarvis/hud.py` — `start()` launches the HUD app (`open -g hud/FridayHUD.app` or exec the binary), `send(state, level=None, text=None)` (UDP, fire-and-forget,
  never blocks or raises), `stop()`. Wire into main loop: wake → listening; transcript → caption; agent/LLM → thinking; TTS → speaking; end of turn → done.
  Config `[hud] enabled = true`.
- Also render a 1024×1024 PNG of the idle HUD design (draw via the same canvas code; export from the WebView with `takeSnapshot`, run once via a `--export-icon <path>` flag) to `hud/friday_icon.png`
  and a `.icns` (via `sips` + `iconutil`) at `hud/Friday.icns`. Claude will apply it to Friday.app.
- **Done when:** saying "Friday, open Safari" shows the HUD listening → thinking → speaking → fades out; HUD idle CPU ≈ 0 % when hidden; < 15 % of one core while animating;
  total HUD size < 2 MB. Save screenshots of each state to `hud/screens/` (state names in file names).

## Phase 16 — "Friday, turn off completely"
- Phrases (fast path, no LLM): "turn off completely", "shut yourself down", "power down", "friday off", "turn yourself off", "go offline".
- No confirmation needed (it is not destructive). Sequence:
  1. say "Powering down. Goodbye, sir." with HUD `shutdown` animation;
  2. unload the LLM from RAM/GPU: `POST /api/generate {"model": <model>, "keep_alive": 0}` for every model FRIDAY loaded;
  3. stop the HUD, close audio streams, delete the pid file;
  4. kill the wrapper so it does not restart: `pkill -f "Friday.app/Contents/MacOS/applet"`; then `os._exit(0)`.
- After this, no FRIDAY process may remain (`pgrep -fl "jarvis.main|FridayHUD|Friday.app"` empty) and Ollama's `ollama ps` shows no FRIDAY model loaded.
- Starting again: double-click Friday.app, Spotlight "Friday", or next login — make the startup greeting say "FRIDAY online." in that case (not the full morning briefing if one was given < 3 h ago).
- Distinguish from "Friday, go to sleep" (mic pause only, process stays) — document both in PROGRESS.md.
- **Done when:** the voice command leaves zero processes and frees the model's RAM (record `ollama ps` before/after).

## Phase 17 — Final polish
- Replace leftover "Jarvis" strings in user-visible output/banners (keep package name `jarvis/`).
- Full test run, final metrics table (latency per route, CPU idle/active, RAM, disk), updated voice-command reference.

---
### KICKOFF PROMPT
```
Read UPGRADE_3.md completely (plus the RULES in JARVIS_BUILD.md and the overrides at the top of UPGRADE_2.md).
Execute ONLY Phase 13, update PROGRESS.md under "## Upgrade 3", then stop.
```
### FOLLOW-UP PROMPT
```
Continue with the next phase in UPGRADE_3.md. Only that phase, update PROGRESS.md, then stop.
```
