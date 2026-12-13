from dataclasses import dataclass
import json
from pathlib import Path
import socket
import unicodedata

DEFAULT_SOCKET = Path.home() / ".codex-phone" / "events.sock"
EVENT_TYPES = frozenset({
    "request", "resolved", "started", "activity",
    "completed", "failed", "interrupted", "notice", "reset", "callback", "control", "b1_done",
})


def spoken_text(text, limit=60):
    normalized = unicodedata.normalize("NFKC", text)
    # The EC200U input is UCS-2. Make control characters and emoji silent.
    words = "".join(c if 32 <= ord(c) <= 0xFFFF and unicodedata.category(c)[0] != "C"
                    else " " for c in normalized)
    return " ".join(words.split())[:limit]


@dataclass(frozen=True)
class Event:
    kind: str
    source: str
    turn: str
    request: str
    summary: str

    @classmethod
    def from_wire(cls, raw):
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("expected an event object")
        values = []
        for name in ("kind", "source", "turn", "request", "summary"):
            value = payload.get(name, "")
            if not isinstance(value, str) or len(value) > 180:
                raise ValueError(f"invalid {name}")
            values.append(value)
        event = cls(*values)
        if event.kind not in EVENT_TYPES or not event.source:
            raise ValueError("unknown event")
        if event.kind in {"request", "resolved", "callback"} and not event.request:
            raise ValueError("a request ID is required")
        return event

    def send(self, path=DEFAULT_SOCKET):
        frame = json.dumps(self.__dict__, ensure_ascii=False).encode()
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
            sender.settimeout(0.15)
            sender.sendto(frame, str(path))
