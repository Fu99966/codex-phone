"""Listen for one dictated task on the private FXS handset."""
from configparser import ConfigParser, Error as ConfigError
from contextlib import suppress
import fcntl
import math
from pathlib import Path
import re
import threading
import time
from urllib.parse import quote
import uuid
import wave

import websocket

from .sip import AriClient


def _local_client(state):
    http = ConfigParser(interpolation=None)
    try:
        http.read(state / "etc/http.conf")
        port = http.getint("general", "bindport")
        values = {}
        for line in (state / "ari.env").read_text().splitlines():
            key, _, value = line.removeprefix("export ").partition("=")
            values[key] = value
        return AriClient(f"http://127.0.0.1:{port}/ari", values["CODEX_PHONE_ARI_USER"],
                         values["CODEX_PHONE_ARI_PASSWORD"])
    except (ValueError, ConfigError, KeyError) as exc:
        raise OSError("请先运行原装红座机启动程序。") from exc


def capture_handset(output: Path, state: Path, timeout: float, *, wait_for_pickup=False) -> None:
    """Write one 8 kHz mono WAV only after the handset hangs up."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise TimeoutError("等待语音任务超时。")
    deadline = None if wait_for_pickup else time.monotonic() + timeout
    client = _local_client(state)
    with (state / "run/handset.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise OSError("另一个终端正在等待座机输入。") from exc
        _capture(client, state, deadline, output, timeout)


def _capture(client, state, deadline, output, timeout=90):
    done = threading.Event()
    channel = None
    finished = False
    hangup_requested = False
    hung_up = False
    name = "task_" + uuid.uuid4().hex
    audio = state / "spool/recording" / (name + ".wav")

    def connected():
        print("请用 601 拨 700，听到提示音后说话，说完放回听筒。", flush=True)

    def handle(event):
        nonlocal channel, finished, hangup_requested, hung_up, deadline
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("等待语音任务超时。")
        kind = event.get("type")
        call = event.get("channel") or {}
        incoming = call.get("id")
        if kind == "StasisStart" and incoming:
            path = "/channels/" + quote(incoming, safe="")
            dialplan = call.get("dialplan") or {}
            if (channel or not re.fullmatch("PJSIP/601-[a-fA-F0-9]+", call.get("name", ""))
                    or dialplan.get("context") != "codex-phone-private"
                    or dialplan.get("exten") != "700"):
                client.request("DELETE", path)
                return
            channel = incoming
            client.request("POST", path + "/answer")
            if deadline is None:
                deadline = time.monotonic() + timeout
            client.request("POST", path + "/record", name=name, format="wav", beep="true",
                           ifExists="fail", terminateOn="none",
                           maxDurationSeconds=max(1, math.ceil(deadline - time.monotonic())))
        elif (event.get("recording") or {}).get("name") == name:
            if kind == "RecordingFailed":
                raise OSError("听筒录音失败。")
            if kind == "RecordingFinished":
                finished = True
        elif channel and incoming == channel:
            if kind == "ChannelHangupRequest":
                if event.get("cause") not in (None, 16):
                    raise OSError("座机异常断开。")
                hangup_requested = True
            elif kind == "StasisEnd":
                if not hangup_requested:
                    raise OSError("座机连接中断。")
                hung_up = True
        if finished and hung_up:
            done.set()

    try:
        client.events(handle, connected, done, app="codex-handset", deadline=lambda: deadline)
        if not done.is_set():
            raise OSError("座机连接中断。")
        with wave.open(str(audio), "rb") as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 8000):
                raise OSError("听筒录音格式不匹配。")
            if source.getnframes() == 0:
                raise OSError("听筒录音为空。")
        # Both paths are private local files. Never overwrite an existing task.
        with output.open("xb") as result:
            try:
                result.write(audio.read_bytes())
                result.flush()
            except BaseException:
                output.unlink(missing_ok=True)
                raise
    except (websocket.WebSocketException, ValueError) as exc:
        raise OSError("座机连接中断。") from exc
    except (wave.Error, EOFError) as exc:
        raise OSError("听筒录音不完整。") from exc
    finally:
        if channel and not hung_up:
            for path in ("/recordings/live/" + name, "/channels/" + quote(channel, safe="")):
                with suppress(OSError):
                    client.request("DELETE", path)
        audio.unlink(missing_ok=True)
