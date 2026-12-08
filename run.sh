#!/usr/bin/env bash
# FRIDAY Startup Script

set -e

# launchd starts with a bare PATH; add Homebrew + /usr/local so ollama/whisper-cli resolve
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

# Resolve directory of this script
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Activate Python virtual environment
if [ -f ".venv/bin/activate" ]; then
    source ".venv/bin/activate"
else
    echo "Error: Virtual environment not found at $SCRIPT_DIR/.venv" >&2
    exit 1
fi

# Run FRIDAY main module
exec python -m jarvis.main "$@"
