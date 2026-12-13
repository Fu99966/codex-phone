#!/bin/zsh
set -eu
cd -- "${0:A:h:h}"

"$PWD/codex_phone/双板台架启动.command"

demo_id="j402-$(/bin/date +%s)-$$"
build/red-phone-venv/bin/python -m codex_phone demo callback --id "$demo_id"
printf '%s\n' '收到响铃后，短按白板蓝色 B1 接听并听播报。再按一次挂机。'
