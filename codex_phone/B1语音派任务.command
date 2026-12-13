#!/bin/zsh
set -eu
cd -- "${0:A:h:h}"
if ! command -v codex >/dev/null; then
    export PATH="$PATH:/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS"
fi
export NO_PROXY="127.0.0.1,localhost,::1,${NO_PROXY:-}"
for option in "$@"; do
    case "$option" in
        --handset|--help|-h) exec build/red-phone-venv/bin/python -m codex_phone dictate "$@" ;;
    esac
done
"$PWD/codex_phone/双板台架启动.command"
exec build/red-phone-venv/bin/python -m codex_phone dictate "$@"
