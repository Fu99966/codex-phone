#!/bin/zsh
set -eu
cd -- "${0:A:h:h}"
python="$PWD/build/red-phone-venv/bin/python"
label=local.codex-red-phone-bench
if ! /bin/launchctl list "$label" >/dev/null 2>&1; then
    /bin/launchctl submit -l "$label" -o "$PWD/build/bench-microphone/service.log" \
        -e "$PWD/build/bench-microphone/service.err" -- /bin/zsh -c \
        'cd -- "$1" && exec build/red-phone-venv/bin/python -u -m codex_phone serve --serial stlink --recorder build/bench-microphone/recorder --transcriber codex_phone/local-transcriber' \
        codex-bench "$PWD"
fi
"$python" - <<'PY'
import time
from codex_phone.events import DEFAULT_SOCKET
from codex_phone.status import read_status

for attempt in range(120):
    status = read_status(DEFAULT_SOCKET.with_suffix(".status.json"))
    if status and status["connection"] == "ready" and DEFAULT_SOCKET.is_socket():
        print("双板已就绪。")
        break
    if attempt == 8:
        if status and status["connection"] == "waiting":
            print("白板已连接。请接好黑板 J401 数据线并开机，J402 喇叭保持原接法。正在等待黑板回应…", flush=True)
        else:
            print("正在等待白板。请接好白板 ST-LINK 数据线。", flush=True)
    time.sleep(0.25)
else:
    if status and status["connection"] == "waiting":
        raise SystemExit("黑板还未就绪。请检查供电和串口跳线 J308。后台会自动重连，就绪后再打开本次演示。")
    raise SystemExit("请用 USB 数据线接好白板 ST-LINK 和黑板，保留一块相同型号的白板连接后重试。")
PY
