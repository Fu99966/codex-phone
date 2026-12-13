"""Forward configured Codex hooks without deciding approvals."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import sys

from .events import DEFAULT_SOCKET, Event

TOOL_LABELS = {"Bash": "终端命令", "apply_patch": "文件修改"}
HOOK_TYPES = {
    "UserPromptSubmit": "started", "PermissionRequest": "request", "PostToolUse": "activity",
    "Stop": "completed", "Interrupt": "interrupted", "SessionEnd": "reset",
}


def config(path):
    project = str(Path(__file__).resolve().parent.parent)
    command = (f"cd {shlex.quote(project)} && "
               f"CODEX_PHONE_SOCKET={shlex.quote(str(path))} "
               f"{shlex.quote(sys.executable)} -m codex_phone.hook")
    return {"hooks": {
        name: [{"hooks": [{"type": "command", "command": command, "timeout": 2}]}]
        for name in HOOK_TYPES
    }}


def convert(message):
    name = message.get("hook_event_name")
    kind = HOOK_TYPES.get(name)
    session = message.get("session_id")
    if not kind or not isinstance(session, str) or not session:
        return None
    turn = message.get("turn_id") or "current"
    source = f"hook:{session}"
    if kind not in {"request", "activity"}:
        return [Event(kind, source, turn, "", "Codex 结束了这一轮。" if name == "Stop" else "")]
    tool = message.get("tool_name", "")
    tool_input = message.get("tool_input") or {}
    # PermissionRequest omits tool_use_id, so both hooks use the same fingerprint.
    if isinstance(tool_input, dict):
        tool_input = {key: value for key, value in tool_input.items() if key != "description"}
    token = hashlib.sha256(
        json.dumps([tool, tool_input], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:24]
    if kind == "activity":
        return [Event("resolved", source, turn, token, ""), Event(kind, source, turn, "", "")]
    label = TOOL_LABELS.get(tool, "工具操作")
    return [Event("request", source, turn, token, f"Codex 有一项{label}等你确认，请查看电脑。")]


def main():
    try:
        for event in convert(json.load(sys.stdin)) or ():
            event.send(Path(os.environ.get("CODEX_PHONE_SOCKET", DEFAULT_SOCKET)))
    except (ValueError, OSError, TypeError, AttributeError):
        pass  # The native approval prompt still proceeds if the notifier is unavailable.
    print("{}")


if __name__ == "__main__":
    main()
