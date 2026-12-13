"""The telephone state machine, shared by the B1 bench and SIP endpoint."""
from collections import OrderedDict
from dataclasses import dataclass
import time

from .events import spoken_text

DEFAULT_STALL_SECONDS = 180


@dataclass
class Alert:
    event: object
    expires_at: float
    rang: bool = False


class Telephone:
    def __init__(self, endpoint, clock=time.monotonic, stall_seconds=DEFAULT_STALL_SECONDS):
        self.endpoint = endpoint
        self.clock = clock
        self.stall_seconds = stall_seconds
        self.alerts = OrderedDict()
        self.seen = OrderedDict()
        self.closed_turns = OrderedDict()
        self.active_turns = {}
        self.ringing = None
        self.off_hook = False
        self.current = None
        self.latest = "Codex 暂无新的任务状态。"

    def event(self, event):
        now = self.clock()
        turn_key = (event.source, event.turn)
        key = (event.source, event.turn, event.request)
        if event.kind in {"request", "callback"}:
            if key in self.seen or len(self.alerts) >= 20:
                return
            if event.kind == "request" and turn_key in self.closed_turns:
                return
            self.remember(self.seen, key, now)
            self.alerts[key] = Alert(event, now + 300)
        elif event.kind == "resolved":
            self.remember(self.seen, key, now)
            if key in self.alerts and turn_key in self.active_turns:
                self.active_turns[turn_key] = now
            self.dismiss(key)
        elif event.kind in {"completed", "failed", "interrupted", "reset"}:
            all_from_source = event.kind == "reset"
            if not all_from_source and turn_key in self.closed_turns:
                return
            pending = any(ident[0] == event.source for ident in self.alerts)
            working = any(ident[0] == event.source for ident in self.active_turns)
            if not all_from_source and event.turn:
                self.remember(self.closed_turns, turn_key, now)
            for ident in list(self.alerts):
                if ident[0] == event.source and (all_from_source or ident[:2] == turn_key):
                    self.dismiss(ident)
            if all_from_source:
                for ident in list(self.active_turns):
                    if ident[0] == event.source:
                        del self.active_turns[ident]
            else:
                self.active_turns.pop(turn_key, None)
            if all_from_source and not (pending or working):
                return
            self.latest = event.summary or {
                "completed": "Codex 这轮工作完成了。",
                "failed": "Codex 这一轮遇到错误。",
                "interrupted": "Codex 这一轮已经中断。",
                "reset": "Codex 会话连接已结束。",
            }[event.kind]
        elif event.kind in {"started", "activity"}:
            if turn_key in self.closed_turns:
                return
            if event.turn and (turn_key in self.active_turns or len(self.active_turns) < 20):
                self.active_turns[turn_key] = now
            if event.summary:
                self.latest = event.summary
            elif event.kind == "started":
                self.latest = "Codex 正在处理当前任务。"
        elif event.kind == "notice":
            self.latest = event.summary
        self.tick()

    @staticmethod
    def remember(entries, key, now):
        entries[key] = now + 900
        entries.move_to_end(key)
        if len(entries) > 256:
            entries.popitem(last=False)

    def dismiss(self, key, message="这项请求已经处理。"):
        was_current = self.current == key
        self.alerts.pop(key, None)
        if self.ringing == key:
            self.endpoint.stop()
            self.ringing = None
        if was_current:
            self.current = None
            if self.off_hook:
                self.endpoint.stop_audio()
                self.endpoint.speak(message)

    def tick(self):
        now = self.clock()
        for key, alert in list(self.alerts.items()):
            if now >= alert.expires_at:
                self.dismiss(key, "这项提醒已过期。请在电脑上查看。")
        for entries in (self.seen, self.closed_turns):
            while entries and next(iter(entries.values())) <= now:
                entries.popitem(last=False)
        if self.off_hook or self.ringing is not None or not self.endpoint.ready:
            return
        for key, alert in self.alerts.items():
            if not alert.rang and self.endpoint.ring():
                alert.rang = True
                self.ringing = key
                break

    def pick_up(self, *, dictate=False):
        if self.off_hook or not self.endpoint.ready:
            return
        self.off_hook = True
        if dictate:
            return
        self.current = self.ringing
        if self.current is None and self.alerts:
            self.current = next(iter(self.alerts))
            self.alerts[self.current].rang = True
        self.ringing = None
        self.endpoint.stop_audio()
        self.say_status()

    @property
    def stalled_turns(self):
        if not self.stall_seconds:
            return set()
        cutoff = self.clock() - self.stall_seconds
        pending = {key[:2] for key, alert in self.alerts.items() if alert.event.kind == "request"}
        return {key for key, last in self.active_turns.items() if last <= cutoff and key not in pending}

    def progress(self):
        if not self.current and self.stalled_turns:
            return "Codex 有任务一段时间没有新进展，可能仍在运行。"
        return self.latest

    def say_status(self):
        if not self.off_hook:
            return
        alert = self.alerts.get(self.current)
        text = alert.event.summary if alert else self.progress()
        self.endpoint.speak(spoken_text(text) or "暂无任务状态。")

    def say_progress(self):
        if self.off_hook:
            self.endpoint.speak(spoken_text(self.progress()) or "暂无任务状态。")

    def hang_up(self):
        self.endpoint.stop()
        self.clear_callback(self.current or self.ringing)
        self.off_hook = False
        self.ringing = None
        self.current = None
        self.tick()

    def press(self):
        if self.off_hook:
            self.hang_up()
        else:
            self.pick_up()

    def ring_timeout(self):
        self.clear_callback(self.ringing)
        self.ringing = None
        self.tick()

    def clear_callback(self, key):
        alert = self.alerts.get(key)
        if alert and alert.event.kind == "callback":
            del self.alerts[key]

    def disconnected(self):
        # The board has its own watchdog. Don't reissue already-started calls
        # simply because the serial link briefly disappeared.
        self.clear_callback(self.current or self.ringing)
        self.ringing = None
        self.off_hook = False
        self.current = None
