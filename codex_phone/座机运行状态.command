#!/bin/zsh
set -eu
cd -- "${0:A:h:h}"

# launchd starts with a minimal PATH. Use the same bundled CLI as B1.
if ! command -v codex >/dev/null; then
    export PATH="$PATH:/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS"
fi
export ELDER_WEB_MODE=codex
export ELDER_WEB_PORT="${ELDER_WEB_PORT:-8093}"
export PYTHONPATH="$PWD"
if /usr/bin/curl -fsS --max-time 1 "http://127.0.0.1:$ELDER_WEB_PORT/api/codex-state" >/dev/null 2>&1; then
    exec /usr/bin/open "http://127.0.0.1:$ELDER_WEB_PORT/"
fi
exec "${CODEX_PHONE_PYTHON:-$PWD/build/red-phone-venv/bin/python}" web/server.py
