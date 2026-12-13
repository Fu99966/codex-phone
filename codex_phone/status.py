"""Private local status snapshots for the web console."""
import json
import os
import time

from .events import DEFAULT_SOCKET


def publish(path, phone, mode):
    endpoint = phone.endpoint
    connection = "ready" if endpoint.ready else "waiting"
    if mode == "bench" and endpoint.connection is None:
        connection = "disconnected"
    call = "off_hook" if phone.off_hook else "ringing" if phone.ringing else "idle"
    query = getattr(endpoint, "query", None)
    voice = "recording" if query and query.recording else "recognizing" if query else "idle"
    if mode == "bench" and endpoint.dictation is not None:
        voice = "recording"
    pending = sum(alert.event.kind == "request" for alert in phone.alerts.values())
    data = {"connection": connection, "call": call, "pending": pending,
            "callbacks": len(phone.alerts) - pending,
            "voice": voice, "stalled": len(phone.stalled_turns), "updated": time.time()}
    if mode == "bench":
        waiting = endpoint.playback in ("ring_wait", "speech_wait")
        data.update(announcing=bool(endpoint.announcing), completionPending=bool(endpoint.completion_until), statusOnly=bool(endpoint.status_only), hold=bool(endpoint.hold_capable),
                    ackMs=endpoint.ack_ms if isinstance(endpoint.ack_ms, int) else None,
                    ackLate=waiting and time.monotonic() - endpoint.audio_started >= 2,
                    held=bool(endpoint.holding), key=str(endpoint.last_key), keyTime=endpoint.key_at if isinstance(endpoint.key_at, (float, int)) else 0,
                    playback=str(endpoint.playback), recordingTask=endpoint.dictation is not None)
    if mode == "sip":
        data["registration"] = endpoint.registration
        data["extension"] = endpoint.endpoint.split("/", 1)[1]
        data["ending"] = bool(endpoint.pending_hangup)
    temporary = path.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(data, handle)
    os.replace(temporary, path)


def read_status(path):
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
        if abs(time.time() - data["updated"]) <= 12:
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def console_status():
    return {name: read_status(DEFAULT_SOCKET.with_name(stem + ".status.json"))
            for name, stem in (("bench", "events"), ("sip", "analog"))}
