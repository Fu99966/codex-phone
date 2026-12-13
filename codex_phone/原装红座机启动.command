#!/bin/zsh
set -eu
cd -- "${0:A:h:h}"

asterisk_prefix="$PWD/build/asterisk-mac/prefix"
asterisk="$asterisk_prefix/sbin/asterisk"
state="$HOME/.codex-phone/asterisk"
event_socket="$HOME/.codex-phone/analog.sock"
python="$PWD/build/red-phone-venv/bin/python"
export NO_PROXY=127.0.0.1,localhost,::1

if [[ -n "${CODEX_PHONE_SIP_HOST:-}" ]]; then
    sip_host="$CODEX_PHONE_SIP_HOST"
else
    interface=$(/sbin/route -n get default | /usr/bin/awk '/interface:/ {print $2; exit}')
    sip_host=$(/usr/sbin/ipconfig getifaddr "$interface")
fi
sip_host=$("$python" -c 'from ipaddress import IPv4Address; import sys; print(IPv4Address(sys.argv[1]))' "$sip_host")

if [[ ! -d "$state" ]]; then
    "$python" -m codex_phone.asterisk.prepare_local --prefix "$asterisk_prefix" \
        --directory "$state" --sip-host "$sip_host"
fi
if "$asterisk" -C "$state/etc/asterisk.conf" -rx 'core show version' >/dev/null 2>&1; then
    printf '%s\n' '原装座机服务已经运行。'
    exit 0
fi

sip_config=$(/usr/bin/mktemp "$state/etc/pjsip.XXXXXX")
/usr/bin/sed -E -e "s/^bind=.*/bind=$sip_host:5060/" -e "s/^media_address=.*/media_address=$sip_host/" \
    "$state/etc/pjsip.conf" > "$sip_config"
/bin/mv "$sip_config" "$state/etc/pjsip.conf"

/bin/mkdir -p "$state/spool/recording"
for module in res_ari_applications res_ari_endpoints res_clioriginate app_echo; do
    if ! /usr/bin/grep -qx "require=$module.so" "$state/etc/modules.conf"; then
        printf 'require=%s.so\n' "$module" >> "$state/etc/modules.conf"
    fi
done
# Upgrade the original generated dialplan only when it is still pristine.
if /usr/bin/cmp -s "$state/etc/extensions.conf" - <<'ORIGINAL'
; The FXS extension is reserved for incoming local notifications.
[codex-phone-private]
exten => _X.,1,Hangup()
ORIGINAL
then
    dialplan=$(/usr/bin/mktemp "$state/etc/extensions.XXXXXX")
    /bin/cp "$PWD/codex_phone/asterisk/extensions.conf.example" "$dialplan"
    /bin/mv "$dialplan" "$state/etc/extensions.conf"
fi
source "$state/ari.env"
"$asterisk" -f -C "$state/etc/asterisk.conf" >"$state/logs/console.log" 2>&1 &
pbx_pid=$!
cleanup() {
    if kill -0 "$pbx_pid" 2>/dev/null; then
        "$asterisk" -C "$state/etc/asterisk.conf" -rx 'core stop now' >/dev/null 2>&1 || kill "$pbx_pid"
        wait "$pbx_pid" 2>/dev/null || true
    fi
}
trap cleanup EXIT

for attempt in {1..12}; do
    if "$asterisk" -C "$state/etc/asterisk.conf" -rx 'pjsip show aor 601' 2>/dev/null | /usr/bin/grep -q 'MaxContact'; then
        break
    fi
    if ! kill -0 "$pbx_pid" 2>/dev/null || [[ "$attempt" == 12 ]]; then
        printf '座机服务启动失败，日志在 %s\n' "$state/logs/console.log"
        exit 1
    fi
    /bin/sleep 1
done
printf 'ATA 的 SIP 服务器为 %s:5060，分机与认证 ID 都是 601。\n' "$sip_host"
printf '分机密码文件在 %s，事件 socket 在 %s。\n' "$state/ata-password.txt" "$event_socket"
"$python" -m codex_phone --socket "$event_socket" serve \
    --ari-url http://127.0.0.1:8088/ari --sounds-dir "$state/sounds" \
    --transcriber "${CODEX_PHONE_SIP_TRANSCRIBER:-$PWD/codex_phone/sip-transcriber}"
