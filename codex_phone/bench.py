"""USB transport for the dedicated STM32 phone firmware."""
from dataclasses import dataclass
from pathlib import Path
import secrets
import select
import socket
import subprocess
from tempfile import TemporaryDirectory
import time

import serial
from serial.tools.list_ports import comports

from .voice import voice_action


# Must exceed the firmware's five-second host watchdog.
WATCHDOG_GRACE_SECONDS = 5.5
# Firmware rings 300 ms on / 300 ms off. Switch during the third silent
# interval, before a fourth pulse. P SAY stops the tone and waits for release.
CHIME_SECONDS = 1.56
CHIME_LIMIT = 1.72
COMPLETION_TEXT = "工作已完成，请查收。"


def stlink_port():
    # VID/PID reported by OpenOCD for this board's ST-LINK/V2-1.
    devices = [port.device for port in comports() if (port.vid, port.pid) == (0x0483, 0x374B)]
    return devices[0] if len(devices) == 1 else None


@dataclass
class VoiceQuery:
    directory: TemporaryDirectory
    process: subprocess.Popen
    deadline: float
    recording: bool = True


class BenchEndpoint:
    def __init__(self, path, report=print, recorder=None, transcriber=None, dictation_path=None):
        self.path = path
        self.report = report
        self.recorder = recorder
        self.transcriber = transcriber
        self.dictation_path = dictation_path
        self.dictation = None
        self.query = None
        self.connection = None
        self.ready = False
        self.buffer = bytearray()
        self.next_connect = 0
        self.next_ping = 0
        self.last_reply = 0
        self.sequenced = False
        self.caps_retries = 0
        self.status_only = False
        self.hold_capable = False
        self.holding = False
        self.last_key = ""
        self.key_at = 0
        self.sequence = secrets.randbits(32)
        self.completion_until = 0
        self.reset_audio()

    def queue_completion(self, event, phone):
        key = (event.source, event.turn, "b1_done")
        if key not in phone.seen:
            phone.remember(phone.seen, key, phone.clock())
            # The bound desktop listener runs one turn at a time.
            self.completion_until = time.monotonic() + 30

    def poll_completion(self, phone, now):
        if self.announcing:
            elapsed = now - self.audio_started
            if self.ring_id is not None:
                if elapsed >= CHIME_LIMIT or (self.ack_ms is not None and
                        elapsed >= CHIME_SECONDS + self.ack_ms / 1000):
                    self.speak_completion()
            elif elapsed >= 12:
                self.stop_audio()
                self.playback = "error"
            return
        if self.completion_until <= now:
            self.completion_until = 0
            return
        if not self.ready or self.dictation or self.query or phone.ringing or phone.alerts:
            return
        if phone.off_hook:
            if not self.status_only:
                return
            phone.hang_up()
        self.completion_until = 0
        phone.latest = COMPLETION_TEXT
        self.announcing = self.ring()
        if not self.announcing:
            self.speak_completion()

    def speak_completion(self):
        self.announcing = self.speak(COMPLETION_TEXT)
        if not self.announcing:
            self.stop_audio()
            self.playback = "error"

    def reset_audio(self):
        self.announcing = False
        self.ring_id = self.speech_id = None
        self.audio_started = self.ack_ms = None
        self.playback = "idle"

    def audio_reply(self, line, now, phone):
        event, marker, suffix = line.partition(" #")
        tag = marker + suffix
        if tag == self.ring_id:
            if event in {"P RING_TIMEOUT", "P ERROR TONE"}:
                if self.announcing:
                    self.speak_completion()
                    return
                self.reset_audio()
                if event == "P ERROR TONE":
                    self.playback = "error"
                phone.ring_timeout()
            elif event == "P RINGING" and self.playback == "ring_wait":
                self.playback = "ringing"
                self.ack_ms = max(0, round((now - self.audio_started) * 1000))
        elif tag == self.speech_id:
            if event == "P SPEAKING" and self.playback == "speech_wait":
                self.playback = "playing"
                self.ack_ms = max(0, round((now - self.audio_started) * 1000))
            elif event in {"P SPOKEN", "P ERROR AUDIO", "P CANCELLED"}:
                self.speech_id = None
                self.announcing = False
                self.playback = "done" if event == "P SPOKEN" else "error"

    def write(self, command):
        if not self.connection:
            return False
        try:
            frame = command.encode("ascii") + b"\n"
            return self.connection.write(frame) == len(frame)
        except (serial.SerialException, OSError):
            self.close()
            return False

    def write_audio(self, command):
        tag = ""
        if self.sequenced:
            self.sequence = (self.sequence + 1) & 0xFFFFFFFF or 1
            tag = f" #{self.sequence:08X}"
        self.reset_audio()
        started = time.monotonic()
        sent = self.write(command + tag)
        # None means no ring. A legacy ring expects an empty suffix.
        if sent and command == "P RING":
            self.ring_id = tag
            self.playback = "ring_wait"
            self.audio_started = started
        elif sent and command.startswith("P SAY "):
            self.speech_id = tag
            self.playback = "speech_wait"
            self.audio_started = started
        return sent

    def ring(self):
        return not self.announcing and self.write_audio("P RING")

    def speak(self, summary):
        return self.write_audio("P SAY " + summary.encode("utf-16-be").hex().upper())

    def stop_audio(self):
        self.cancel_query()
        return self.write_audio("P STOP")

    def stop(self):
        self.status_only = False
        self.cancel_dictation()
        self.stop_audio()

    def close(self):
        self.status_only = False
        self.cancel_dictation()
        self.cancel_query()
        connection = self.connection
        self.connection = None
        self.ready = False
        self.sequenced = False
        self.hold_capable = False
        self.reset_audio()
        self.buffer.clear()
        if connection:
            connection.close()

    def poll(self, phone):
        now = time.monotonic()
        if not self.connection and now >= self.next_connect:
            self.next_connect = now + 1
            port = stlink_port() if self.path == "stlink" else self.path
            if not port:
                phone.disconnected()
                return
            try:
                self.connection = serial.Serial(port, 115200, timeout=0, write_timeout=0.25, exclusive=True)
            except (serial.SerialException, OSError):
                return
            # Older firmware ignores this probe and keeps its original format.
            if not self.write("P CAPS"):
                self.close()
                phone.disconnected()
                return
            self.caps_retries = 2
            self.next_ping = 0
            self.last_reply = now
        if not self.connection:
            phone.disconnected()
            return
        try:
            read = self.connection.read(min(self.connection.in_waiting or 1, 2048))
            for byte in read:
                if byte == 10:
                    line = self.buffer.decode("ascii", errors="replace").strip()
                    self.buffer.clear()
                    self.handle(line, now, phone)
                elif len(self.buffer) < 300:
                    self.buffer.append(byte)
            if now - self.last_reply > 3:
                # An interrupted receive path may still deliver our heartbeats.
                # Silence the board before letting its watchdog expire.
                self.next_connect = now + WATCHDOG_GRACE_SECONDS
                self.stop()
                self.close()
                phone.disconnected()
                return
            if now >= self.next_ping:
                if self.next_ping and not self.sequenced and self.caps_retries:
                    self.caps_retries -= 1
                    if not self.write("P CAPS"):
                        self.close()
                        phone.disconnected()
                        return
                self.next_ping = now + 1
                if not self.write("P PING"):
                    phone.disconnected()
                    return
            self.poll_query(phone, now)
            self.poll_completion(phone, now)
            if self.dictation and select.select([self.dictation], [], [], 0)[0]:
                # The one-shot client exited or timed out before the second press.
                phone.hang_up()
            # A status check between submitting a task and its callback is not
            # a live call. Yield it only when an unplayed callback is waiting.
            if (self.status_only and phone.off_hook and phone.current is None
                    and self.query is None and self.dictation is None
                    and any(not a.rang and a.event.kind == "callback" for a in phone.alerts.values())):
                self.report("结束状态查询，接收任务回拨。")
                phone.hang_up()
        except (serial.SerialException, OSError):
            self.close()
            phone.disconnected()

    def control(self, action, phone):
        # Recheck in the serial loop. An outdated page must never toggle a new call.
        if not self.ready:
            return
        if action == "release" and self.status_only and not self.query and not self.dictation and not phone.alerts:
            phone.hang_up()
        elif action == "hangup" and phone.off_hook and not self.dictation:
            phone.hang_up()
        elif action == "answer" and phone.ringing and not phone.off_hook:
            phone.pick_up()
        elif action == "record" and not self.announcing and not phone.off_hook and not phone.alerts and self.begin_dictation():
            self.status_only = False
            self.holding = False
            phone.pick_up(dictate=True)
        elif action in {"submit", "cancel"} and self.dictation:
            self.finish_dictation(phone, action == "submit")

    def finish_dictation(self, phone, submit):
        if submit:
            try:
                self.dictation.sendall(b"submit")
            except OSError:
                self.report("语音任务已取消。")
        phone.hang_up()

    def handle(self, line, now, phone):
        if line in {"P CAPS SEQ", "P CAPS SEQ HOLD"}:
            self.sequenced = True
            self.hold_capable = line.endswith(" HOLD")
            self.report(line)
            return
        if line in {"P BUTTON", "P QUERY", "P RELEASE"}:
            self.last_key = line[2:]
            self.key_at = time.time()
        if line in {"P READY", "P WAIT"}:
            self.ready = line == "P READY"
            self.last_reply = now
            if not self.ready:
                self.status_only = False
                self.reset_audio()
                self.cancel_dictation()
                self.cancel_query()
                phone.disconnected()
        elif line == "P RELEASE" and self.ready:
            if self.holding and self.dictation:
                self.finish_dictation(phone, True)
        elif line in {"P BUTTON", "P QUERY"} and self.ready and not self.announcing:
            if self.dictation:
                self.finish_dictation(phone, line == "P BUTTON")
            elif not phone.off_hook and not phone.alerts:
                recording = self.begin_dictation()
                self.holding = recording and self.hold_capable and line == "P QUERY"
                self.status_only = not recording
                phone.pick_up(dictate=recording)
            elif line == "P BUTTON":
                phone.press()
            elif not phone.off_hook:
                phone.pick_up()
            elif self.query is None:
                self.start_query(phone, now)
        else:
            self.audio_reply(line, now, phone)
        if line.startswith("P ") and line not in {"P READY", "P WAIT"}:
            self.report(line)

    def begin_dictation(self):
        if not self.dictation_path or not self.dictation_path.is_socket():
            return False
        stream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stream.settimeout(0.15)
        try:
            stream.connect(str(self.dictation_path))
        except OSError:
            stream.close()
            return False
        self.dictation = stream
        return True

    def cancel_dictation(self):
        self.holding = False
        if self.dictation:
            self.dictation.close()
            self.dictation = None

    def start_query(self, phone, now):
        if not self.recorder:
            phone.say_progress()
            return
        if not self.stop_audio():
            return
        directory = TemporaryDirectory(prefix="codex-bench-voice-")
        audio = Path(directory.name) / "voice.wav"
        try:
            process = subprocess.Popen([str(self.recorder), str(audio)])
        except OSError:
            directory.cleanup()
            self.speak("麦克风程序无法启动。")
            return
        self.query = VoiceQuery(directory, process, now + 45)
        self.report("已请求麦克风，听到 Mac 提示音后开始说话。")

    def poll_query(self, phone, now):
        query = self.query
        if not query:
            return
        result = query.process.poll()
        if result is None and now < query.deadline:
            return
        if result != 0:
            self.cancel_query()
            self.speak("语音查询未成功。请查看电脑的麦克风设置。")
            return
        folder = Path(query.directory.name)
        if query.recording:
            try:
                with (folder / "transcript").open("wb") as output:
                    query.process = subprocess.Popen([str(self.transcriber), str(folder / "voice.wav")],
                                                     stdout=output)
            except OSError:
                self.cancel_query()
                self.speak("本地语音识别无法启动。")
                return
            query.recording = False
            query.deadline = now + 12
            return
        with (folder / "transcript").open(encoding="utf-8", errors="replace") as transcript:
            action = voice_action(transcript.read(200))
        self.cancel_query()
        if action == "status":
            phone.say_progress()
        elif action == "repeat":
            phone.say_status()
        elif action == "hangup":
            phone.hang_up()
        else:
            self.speak("请说进度、重播或结束。")

    def cancel_query(self):
        if not self.query:
            return
        query, self.query = self.query, None
        if query.process.poll() is None:
            query.process.terminate()
            try:
                query.process.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                query.process.kill()
                query.process.wait()
        query.directory.cleanup()
