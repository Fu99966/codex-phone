"""Ephemeral voice feedback for the loopback-only console. Never store audio or text in logs."""
from collections import deque
import fcntl
import hashlib
from uuid import UUID
import json
import os
import secrets
from pathlib import Path
import signal
import socket
import subprocess
import threading
import time

from .events import DEFAULT_SOCKET, Event
from .status import console_status
from .voice_thread import binding

ROOT = Path(__file__).resolve().parent.parent
UI_SOCKET = DEFAULT_SOCKET.with_suffix(".screen.sock")


def show(path, phase, text=""):
    if path != DEFAULT_SOCKET or not UI_SOCKET.is_socket():
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as out:
            out.settimeout(.1)
            # macOS local datagrams are small. Use UTF-8 and bound the preview.
            for i in range(0, max(len(text[:6000]), 1), 280):
                payload = [phase, text[i:i+280], i == 0]
                out.sendto(json.dumps(payload, ensure_ascii=False).encode(), str(UI_SOCKET))
    except OSError:
        pass  # A closed page must never block the call.


def control(action, path=DEFAULT_SOCKET):
    Event("control", "local-panel", "", action, "").send(path)


def checked_body(text):
    if (not isinstance(text, str) or not text.strip() or len(text) > 2000
            or any(ord(c) < 32 and c not in "\n\r\t" for c in text)):
        raise ValueError("请填写 1 至 2000 字的正文，本轮尚未发送。")
    return text.strip()


def review_prompt(path, choice=None, message=""):
    if not UI_SOCKET.is_socket():
        raise ValueError("请先打开语音控制台确认转写。本轮没有发送。")
    # A new, single-use socket for each preview, even with several browser tabs.
    token = secrets.token_hex(12)
    address = path.parent / ("review-" + token + ".sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
        channel.bind(str(address))
        channel.listen(1)
        try:
            address.chmod(0o600)
            channel.settimeout(120)
            if choice:
                # Announce the token and destination together. A missing preview
                # chunk must never expose a confirmation for different text.
                meta = [token, choice.target.id, choice.title, choice.target.cwd.name[:32],
                        hashlib.sha256(message.encode()).hexdigest()]
                packet = json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
                if len(packet) > 280:
                    raise ValueError("目标标题太长，无法显示确认信息。本轮未发送。")
                show(path, "address", packet)
            else:
                show(path, "review", token)
            # The edited text may exceed the macOS datagram size. Read one
            # complete decision from the private, single-use review socket.
            client, _ = channel.accept()
            with client:
                client.settimeout(2)
                with client.makefile("rb") as stream:
                    decision = json.loads(stream.read(16384))
            if decision.get("action") != "send":
                raise ValueError("已取消，本轮没有发送。")
            body = checked_body(decision.get("body")) if choice else message
        except socket.timeout as exc:
            raise ValueError("确认超时，本轮没有发送。") from exc
        finally:
            address.unlink(missing_ok=True)
    return body


def locked():
    with DEFAULT_SOCKET.with_suffix(".voice.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


class Desk:
    def __init__(self):
        self.lock = threading.RLock()
        self.child = None
        self.info = {}
        self.rows = deque(maxlen=10)
        self.options = {}
        self.selection = None
        self.last = {}
        self.stop = threading.Event()
        UI_SOCKET.parent.mkdir(mode=0o700, exist_ok=True)
        UI_SOCKET.unlink(missing_ok=True)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.bind(str(UI_SOCKET))
        UI_SOCKET.chmod(0o600)
        self.sock.settimeout(0.4)
        threading.Thread(target=self.receive, daemon=True).start()

    def receive(self):
        while not self.stop.is_set():
            try:
                phase, value, first = json.loads(self.sock.recv(2048))
                if isinstance(phase, str) and isinstance(value, str):
                    with self.lock:
                        self.update(phase, value, first)
            except socket.timeout:
                with self.lock:
                    self.expire()
            except (ValueError, TypeError, OSError):
                continue

    def expire(self):
        if time.time() - self.info.get("time", time.time()) > 600:
            # Discard the transcript on schedule, but keep the live target
            # visible during longer delegated jobs until the observer stops.
            if self.info.get("phase") == "delegated" and locked():
                self.info = {k:v for k,v in self.info.items() if k in
                             {"phase", "destinationId", "destinationTitle", "destinationProject"}}
            else:
                self.info.clear()

    def note(self, title):
        self.rows.appendleft([time.time(), title])

    def update(self, phase, value, first=True):
        if phase in ("ready", "record"):
            self.options.clear()
            self.selection = None
        if phase == "delegated":
            ident, title, project = json.loads(value)
            if str(UUID(str(ident))) != ident or not title:
                return
            self.info.update(destinationId=ident, destinationTitle=title, destinationProject=project)
            self.info.pop("answer", None)
        if phase == "address":
            token, ident, title, project, digest = json.loads(value)
            if (str(UUID(str(ident))) != ident or len(token) != 24 or not title
                    or digest != hashlib.sha256(self.info.get("prompt", "").encode()).hexdigest()):
                return
            self.info.update(destinationId=ident, destinationTitle=title, destinationProject=project)
            phase, value = "review", token
        if phase not in {"matching", "ready", "record", "recognize", "prompt", "review", "sending", "queued", "accepted", "delegated", "answer", "error", "levels", "waiting"}:
            return
        if phase == "review":
            if len(value) != 24 or any(c not in "0123456789abcdef" for c in value):
                return
            self.info["reviewId"] = value
        else:
            self.info.pop("reviewId", None)
        if phase == "record":
            self.info.clear()
            self.info["start"] = time.time()
        if phase == "levels":
            self.info["levels"] = [max(0, min(100, int(x))) for x in value.split()[:60]]
            return
        if phase in {"prompt", "answer", "error"}:
            self.info[phase] = (("" if first else self.info.get(phase, "")) + value)[:6000]
        if phase == "ready" and self.info.get("phase") != "error":
            self.info.pop("error", None)
        if phase != "ready" or not self.info.get("error"):
            self.info.update(phase=phase, time=time.time())
        if first:
            label = {"record":"开始采集语音", "recognize":"正在本机转写", "prompt":"转写完成",
                     "matching":"正在匹配对话标题", "sending":"正在发送到目标对话", "queued":"已投递到 Codex 队列", "review":"请核对本次转写",
                     "accepted":"Codex 已接收本轮输入", "delegated":"已转交，等待目标对话完成",
                     "answer":"已收到 Codex 回复", "error":"语音任务中断"}.get(phase)
            if label:
                self.note(label)

    def alive(self):
        return self.child is not None and self.child.poll() is None

    @staticmethod
    def pickup():
        pick = DEFAULT_SOCKET.with_suffix(".pick.sock")
        if not (pick.is_socket() and DEFAULT_SOCKET.with_suffix(".dictate.sock").is_socket()):
            return None
        try:
            stat = pick.stat()
            return stat.st_ino, stat.st_ctime_ns
        except FileNotFoundError:
            return None

    def list_targets(self):
        from .desktop import titles
        pickup = self.pickup()
        default = binding()
        if not default or not pickup:
            raise ValueError("请等 B1 就绪后选择对话。")
        rows = [item for item in titles(default) if item.selectable()]
        with self.lock:
            if self.pickup() != pickup or binding() != default:
                raise ValueError("录音状态已改变，请在待机时重选。")
            self.options = {secrets.token_hex(12): (pickup, item) for item in rows}
            return [dict(token=key, title=item.title, project=item.target.cwd.name or "/",
                         suffix=item.target.id[-6:]) for key, (_, item) in self.options.items()]

    def choose(self, token):
        with self.lock:
            pickup = self.pickup()
            if not pickup or not isinstance(token, str):
                raise ValueError("请选择下一轮的目标对话。")
            item = None
            if token:
                offered, item = self.options.get(token, (None, None))
                if offered != pickup:
                    raise ValueError("对话列表已过期，请重新打开列表。")
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as dest:
                dest.settimeout(.2)
                dest.sendto(item.key.encode("ascii") if item else b"-", str(DEFAULT_SOCKET.with_suffix(".pick.sock")))
            self.selection = (pickup, item) if item else None
            self.note("已指定下一轮对话" if item else "恢复自动匹配")

    def snapshot(self):
        status = console_status()
        b = status["bench"] or {}
        with self.lock:
            self.expire()
            for key, labels in (
                ("keyTime", None), ("call", {"ringing":"收到来电", "off_hook":"已摘机", "idle":"已挂机"}),
                ("playback", {"ringing":"模组确认响铃", "playing":"模组确认播报", "done":"J402 播报结束", "error":"音频指令失败"})):
                if self.last and b.get(key) != self.last.get(key):
                    label = labels.get(b.get(key)) if labels else {
                        "QUERY":"B1 长按", "BUTTON":"B1 短按", "RELEASE":"B1 已松开"}.get(b.get("key"))
                    if label:
                        if key == "playback" and b.get("playback") in {"ringing", "playing"} and b.get("ackMs") is not None:
                            label += f" · 指令响应 {b['ackMs']} ms"
                        self.note(label)
            self.last = b
            owner = self.alive()
            active = owner or locked()
            armed = active and DEFAULT_SOCKET.with_suffix(".dictate.sock").is_socket()
            status["desk"] = dict(self.info, active=active, armed=armed, owner=owner, history=list(self.rows))
            pickup = self.pickup() if armed else None
            status["desk"]["canPick"] = bool(pickup)
            if pickup and self.selection and self.selection[0] == pickup:
                item = self.selection[1]
                status["desk"].update(nextTitle=item.title, nextProject=item.target.cwd.name or "/",
                                      nextSuffix=item.target.id[-6:])
            try:
                target = binding()
                if target:
                    status["desk"]["threadId"] = self.info.get("destinationId", target.id)
                    status["desk"]["automatic"] = target.automatic
            except ValueError as exc:
                status["desk"]["error"] = str(exc)
            return status

    def act(self, action, review_id=None, edited=None):
        with self.lock:
            if action in {"send", "discard"}:
                if (not review_id or self.info.get("phase") != "review" or
                        self.info.get("reviewId") != review_id or not self.info.get("prompt")):
                    raise ValueError("这条转写已失效，请查看最新内容。")
                address = DEFAULT_SOCKET.parent / ("review-" + review_id + ".sock")
                decision = {"action": action}
                if action == "send" and self.info.get("destinationId"):
                    decision["body"] = checked_body(self.info["prompt"] if edited is None else edited)
                elif action == "send" and edited is not None:
                    raise ValueError("本轮没有指定对话，无法更改正文。")
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
                    channel.settimeout(.5)
                    channel.connect(str(address))
                    channel.sendall(json.dumps(decision, ensure_ascii=False).encode())
                if "body" in decision:
                    self.info["prompt"] = decision["body"]
                self.info.pop("reviewId", None)
                return
            if action == "open-thread":
                target = binding()
                if not target:
                    raise ValueError("尚未绑定 B1 语音。")
                try:
                    subprocess.run(["/usr/bin/open", "codex://threads/" + self.info.get("destinationId", target.id)], check=True, timeout=5)
                except (OSError, subprocess.SubprocessError) as exc:
                    raise ValueError("请在 Codex 侧边栏按标题打开本轮对话。") from exc
                return
            if action == "clear":
                if self.info.get("phase") == "review":
                    raise ValueError("请先取消或发送本轮转写。")
                retained = {"phase", "time", "start"}
                if self.info.get("phase") in {"sending", "queued", "accepted", "delegated"}:
                    # Clearing the transcript must not redirect the pending answer's link.
                    retained.update(("destinationId", "destinationTitle", "destinationProject"))
                self.info = {k:v for k,v in self.info.items() if k in retained}
                self.rows.clear()
                return
            if action == "enable":
                if self.alive() or locked():
                    return
                self.info.pop("error", None)
                self.info.update(phase="waiting", time=time.time())
                self.child = subprocess.Popen([str(ROOT/"codex_phone/B1连续派任务.command")],
                    cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True)
                self.note("已启动连续模式")
                return
            if action == "disable":
                if not self.alive():
                    raise ValueError("请在运行语音任务的终端按 Ctrl+C。")
                os.killpg(self.child.pid, signal.SIGTERM)
                self.note("已关闭连续模式")
                return
            if action not in {"record", "submit", "cancel", "answer", "hangup"}:
                raise ValueError("未知操作")
            if action == "record" and not self.snapshot()["desk"]["armed"]:
                raise ValueError("请先开启连续模式，等待录音就绪。")
            control(action)

    def close(self):
        self.stop.set()
        if self.alive():
            try:
                os.killpg(self.child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        self.sock.close()
        UI_SOCKET.unlink(missing_ok=True)

