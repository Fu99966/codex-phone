"""Serialize hardware updates and events on one local service loop."""
import fcntl
import os
import socket
import stat
import time

from .controller import DEFAULT_STALL_SECONDS, Telephone
from .events import Event
from .status import publish


def run(endpoint, path, report=print, mode="bench", stall_seconds=DEFAULT_STALL_SECONDS):
    if not path.is_absolute():
        raise ValueError("the event socket must be absolute")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = path.parent.lstat()
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid() or directory.st_mode & 0o077:
        raise ValueError("the event socket directory must be owned by you with mode 0700")
    lock_path = path.with_suffix(".lock")
    lock = os.fdopen(os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "w")
    with lock, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as listener:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.exists():
            if not stat.S_ISSOCK(path.lstat().st_mode):
                raise ValueError("the requested socket path is already used by a file")
            path.unlink()
        listener.bind(str(path))
        path.chmod(0o600)
        listener.settimeout(0.02)
        phone = Telephone(endpoint, stall_seconds=stall_seconds)
        status_path = path.with_suffix(".status.json")
        next_status = 0.0
        status_healthy = True
        report(f"Listening on {path}")
        try:
            while True:
                try:
                    raw = listener.recv(4096)
                except socket.timeout:
                    raw = None
                if raw:
                    try:
                        event = Event.from_wire(raw)
                        if event.kind == "b1_done":
                            if mode == "bench" and event.turn:
                                endpoint.queue_completion(event, phone)
                        elif event.kind == "control":
                            if mode == "bench" and event.source == "local-panel":
                                endpoint.control(event.request, phone)
                        else:
                            phone.event(event)
                    except (ValueError, UnicodeError):
                        report("Ignored malformed event")
                endpoint.poll(phone)
                phone.tick()
                now = time.monotonic()
                if now >= next_status:
                    next_status = now + (0.20 if mode == "bench" else 0.5)
                    try:
                        publish(status_path, phone, mode)
                        status_healthy = True
                    except OSError as exc:
                        next_status = now + 3
                        if status_healthy:
                            report(f"Status snapshot unavailable: {exc}")
                        status_healthy = False
        except KeyboardInterrupt:
            pass
        finally:
            endpoint.stop()
            endpoint.close()
            path.unlink(missing_ok=True)
            status_path.unlink(missing_ok=True)
