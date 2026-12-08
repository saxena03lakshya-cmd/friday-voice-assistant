# FRIDAY

A local, offline voice assistant for macOS. Say "Friday" (or press F5) and she listens, answers and
does things on the Mac: opens apps, plays Apple Music, sends WhatsApp/iMessage, sets alarms, reads the
news and weather. Speech-to-text (whisper.cpp), the language model (Ollama) and the voice (Kokoro) all
run on the machine.

- `jarvis/` - the assistant (Python): wake word, listening, router, brain, skills
- `hud/` - the on-screen reactor (FridayHUD) and the F5 key helper (FridayKey), in Swift
- `Friday.app` - the launcher that keeps `run.sh` running
- `commands.toml`, `about_me.md`, `vocab.txt` - personal shortcuts, facts and names
- `PROGRESS.md`, `JARVIS_BUILD.md`, `UPGRADE_2.md`, `UPGRADE_3.md` - build history and design notes

## Set up again on a Mac

1. Clone into `~/mini-jarvis` (paths in the launcher and the F5 agent assume that folder).
2. Python environment:
   ```
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt pyobjc-framework-ApplicationServices pyobjc-framework-Quartz pyobjc-framework-Cocoa
   ```
3. Models are not in the repo (too large). Download into `models/`:
   - `ggml-small.en-q5_1.bin` and `ggml-tiny.en-q5_1.bin` from https://huggingface.co/ggerganov/whisper.cpp/tree/main
   - `kokoro-v1.0.int8.onnx` and `voices-v1.0.bin` from https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0
4. Install Ollama and pull the models: `ollama pull qwen2.5-coder:7b` and `ollama pull llama3.2:3b`.
5. whisper.cpp must be installed (`brew install whisper-cpp`).
6. Build the helpers: `hud/build.sh` (reactor) and `hud/build_key.sh` (F5 key; also installs its LaunchAgent).
7. Open `Friday.app` and grant Microphone, Accessibility and Automation when macOS asks.

Stop her with "Friday, turn off completely".
