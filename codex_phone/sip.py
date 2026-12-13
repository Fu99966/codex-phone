"""Asterisk ARI adapter for an analog telephone behind a SIP FXS ATA."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
import uuid
import wave

import websocket

from .voice import voice_action

APP = "codex-phone"


class AriClient:
    def __init__(self, url, username, password):
        parsed = urlsplit(url.rstrip("/"))
        if parsed.scheme not in {"http","https"} or parsed.username or not parsed.hostname:
            raise ValueError("ARI URL must be an HTTP(S) origin")
        if parsed.scheme == "http" and parsed.hostname not in {"localhost","127.0.0.1","::1"}:
            raise ValueError("Use HTTPS when ARI is off this Mac")
        if parsed.path not in {"", "/ari"} or parsed.query or parsed.fragment:
            raise ValueError("ARI URL must end at /ari")
        self.url = urlunsplit((parsed.scheme,parsed.netloc,"/ari","",""))
        self.ws_url = self.url.replace("https://","wss://",1).replace("http://","ws://",1)
        basic = base64.b64encode(f"{username}:{password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {basic}"}

    def request(self, method, path, **params):
        data = self.exchange(method, path, params=params)
        return json.loads(data) if data else {}

    def exchange(self, method, path, params=None, limit=256_000):
        query = "?" + urlencode(params) if params else ""
        request = Request(self.url + path + query, headers=self.headers, method=method)
        try:
            with urlopen(request, timeout=1.5) as response:
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise OSError("ARI response exceeds configured limit")
                return data
        except HTTPError as exc:
            if method == "DELETE" and exc.code == 404:
                return b""
            raise

    def events(self, sink, on_connect, done, *, app=APP, deadline=None):
        conn = websocket.create_connection(
            self.ws_url + "/events?" + urlencode({"app": app}), timeout=3,
            header=[f"{key}: {value}" for key,value in self.headers.items()])
        try:
            on_connect()
            conn.settimeout(1)
            while not done.is_set():
                expires = deadline() if callable(deadline) else deadline
                if expires is not None:
                    remaining = expires - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("等待语音任务超时。")
                    conn.settimeout(min(1, remaining))
                try:
                    frame = conn.recv()
                except websocket.WebSocketTimeoutException:
                    continue
                if not frame:
                    break
                event = json.loads(frame)
                if isinstance(event, dict):
                    sink(event)
        finally:
            conn.close()


class SipEndpoint:
    def __init__(self, url, endpoint, sounds_dir, voice, report=print, client=None, transcriber=None):
        if not re.fullmatch(r"PJSIP/[A-Za-z0-9_-]{1,32}", endpoint):
            raise ValueError("Specify one local PJSIP extension, e.g. PJSIP/601")
        username = os.getenv("CODEX_PHONE_ARI_USER")
        password = os.getenv("CODEX_PHONE_ARI_PASSWORD")
        if client is None and not (username and password):
            raise ValueError("Set CODEX_PHONE_ARI_USER and CODEX_PHONE_ARI_PASSWORD")
        if not sounds_dir.is_dir():
            raise ValueError("The Asterisk audio directory must already exist")
        if transcriber is not None and not (transcriber.is_file() and os.access(transcriber, os.X_OK)):
            raise ValueError("--transcriber must point to an executable")
        self.client = client or AriClient(url, username, password)
        self.endpoint = endpoint
        self.sounds_dir = sounds_dir
        self.voice = voice
        self.transcriber = transcriber
        self.transcript_worker = ThreadPoolExecutor(max_workers=1) if transcriber else None
        self.transcript = None
        self.recording = None
        self.next_origin = 0
        self.report = report
        self.ready = False
        self.registration = "unknown"
        self.channel = None
        self.pending_hangup = None
        self.retry_hangup_at = 0
        self.answered = False
        self.playbacks = {}
        self.inbound = Queue(maxsize=128)
        self.done = threading.Event()
        self.worker = threading.Thread(target=self.listen, daemon=True)
        self.worker.start()

    def listen(self):
        connection_error = False

        def connected():
            nonlocal connection_error
            connection_error = False
            # Older Asterisk configurations may only expose the call APIs.
            try:
                self.client.request("POST", f"/applications/{APP}/subscription",
                                    eventSource=f"endpoint:{self.endpoint}")
                snapshot = self.client.request("GET", f"/endpoints/{self.endpoint}")
            except (OSError, ValueError):
                snapshot = None
            # Expose readiness and registration together, before the first dial.
            self.inbound.put({"type": "online", "endpoint": snapshot}, timeout=1)

        while not self.done.is_set():
            try:
                self.client.events(
                    lambda event: self.inbound.put(event, timeout=1), connected, self.done)
            except (OSError, websocket.WebSocketException, ValueError, Full) as exc:
                if not connection_error and not self.done.is_set():
                    self.report(f"ARI event connection unavailable: {type(exc).__name__}")
                    connection_error = True
            try:
                self.inbound.put({"type":"offline"}, timeout=1)
            except Full:
                pass
            self.done.wait(1)

    def ring(self):
        now = time.monotonic()
        if not self.ready or self.registration == "offline":
            return False
        if self.channel or self.pending_hangup or now < self.next_origin:
            return False
        self.next_origin = now + 2
        channel = "codex-" + uuid.uuid4().hex
        try:
            self.client.request("POST","/channels", endpoint=self.endpoint, app=APP,
                                channelId=channel, callerId="Codex", timeout=20)
        except OSError as exc:
            self.report(f"ARI could not originate: {exc}")
            self.delete_channel(channel)
            return False
        self.channel = channel
        return True

    def speak(self, text):
        if not self.channel or not self.answered or not text:
            return False
        playback = uuid.uuid4().hex
        stem = f"codex_{playback}"
        path = self.sounds_dir / (stem + ".wav")
        try:
            subprocess.run(["say","-v",self.voice,"--file-format=WAVE","--data-format=LEI16@8000",
                            "-o",str(path),"--",text], check=True, capture_output=True, timeout=12)
            with wave.open(str(path)) as audio:
                if (audio.getnchannels(), audio.getframerate(), audio.getsampwidth()) != (1,8000,2):
                    raise ValueError("Expected mono PCM WAV, 8 kHz")
            self.client.request("POST",f"/channels/{self.channel}/play/{playback}",media="sound:"+stem)
        except (ValueError, OSError, subprocess.SubprocessError, wave.Error) as exc:
            path.unlink(missing_ok=True)
            self.report(f"ARI playback unavailable: {exc}")
            return False
        self.playbacks[playback] = path
        return True

    def stop_audio(self):
        for playback, path in list(self.playbacks.items()):
            try:
                self.client.request("DELETE","/playbacks/"+playback)
            except OSError as exc:
                self.report(f"ARI stop playback failed: {exc}")
            finally:
                path.unlink(missing_ok=True)
                self.playbacks.pop(playback, None)

    def delete_channel(self, channel):
        try:
            self.client.request("DELETE", "/channels/" + channel)
            self.pending_hangup = None
        except OSError as exc:
            self.pending_hangup = channel
            self.retry_hangup_at = time.monotonic() + 2
            self.report(f"ARI hangup failed: {exc}")

    def stop(self):
        channel, self.channel = self.channel, None
        self.answered = False
        if self.recording:
            recording, self.recording = self.recording, None
            self.remove_recording(recording)
        if self.transcript:
            self.transcript[1].cancel()
            self.transcript = None
        self.stop_audio()
        if channel:
            self.delete_channel(channel)

    def close(self):
        self.done.set()
        if self.transcript_worker:
            self.transcript_worker.shutdown(wait=False, cancel_futures=True)
        self.worker.join(timeout=4)

    def poll(self, phone):
        if self.ready and self.pending_hangup and time.monotonic() >= self.retry_hangup_at:
            self.delete_channel(self.pending_hangup)
        if self.transcript and self.transcript[1].done():
            channel, future = self.transcript
            self.transcript = None
            if self.answered and self.channel == channel and not future.cancelled():
                action = future.result()
                if action == "hangup":
                    phone.hang_up()
                elif action == "repeat":
                    phone.say_status()
                elif action == "status":
                    phone.say_progress()
                else:
                    self.speak("请按二，再说进度、重播或结束。")
        for _ in range(32):
            try:
                event = self.inbound.get_nowait()
            except Empty:
                return
            self.handle(event, phone)

    def handle(self, event, phone):
        kind = event.get("type")
        if kind == "online":
            self.ready = True
            if self.pending_hangup:
                self.delete_channel(self.pending_hangup)
            self.report("ARI event connection ready")
        if kind == "offline":
            self.ready = False
            self.registration = "unknown"
            self.stop()
            phone.disconnected()
            return
        if kind in {"online", "EndpointStateChange"}:
            endpoint = event.get("endpoint")
            if isinstance(endpoint, dict):
                extension = self.endpoint.split("/", 1)[1]
                if endpoint.get("technology") == "PJSIP" and endpoint.get("resource") == extension:
                    state = endpoint.get("state")
                    self.registration = state if state in ("online", "offline") else "unknown"
                    if self.registration == "offline" and self.channel and not self.answered:
                        self.stop()
                        phone.disconnected()
            return
        if kind == "PlaybackFinished":
            playback = (event.get("playback") or {}).get("id")
            path = self.playbacks.pop(playback, None)
            if path:
                path.unlink(missing_ok=True)
            return
        if kind in {"RecordingFinished", "RecordingFailed"} and self.recording:
            name = (event.get("recording") or {}).get("name")
            if name == self.recording:
                self.recording = None
                if kind == "RecordingFinished" and self.answered:
                    future = self.transcript_worker.submit(self.recognize, name)
                    self.transcript = self.channel, future
                else:
                    self.remove_recording(name)
            return
        channel = event.get("channel") or {}
        if kind in {"StasisEnd", "ChannelDestroyed"} and channel.get("id") == self.pending_hangup:
            self.pending_hangup = None
            return
        if not self.channel or channel.get("id") != self.channel:
            return
        if kind in {"StasisStart", "ChannelStateChange"} and channel.get("state") == "Up":
            if not self.answered:
                self.answered = True
                phone.pick_up()
        elif kind in {"StasisEnd","ChannelDestroyed"}:
            self.channel = None
            self.answered = False
            phone.hang_up()
        elif kind == "ChannelDtmfReceived" and self.answered:
            if event.get("digit") == "1":
                self.stop_audio()
                phone.say_status()
            elif event.get("digit") == "0":
                phone.hang_up()
            elif event.get("digit") == "2":
                self.start_recording()

    def start_recording(self):
        if not self.transcriber or self.recording or self.transcript:
            return
        self.stop_audio()
        name = "codex_" + uuid.uuid4().hex
        try:
            self.client.request("POST", f"/channels/{self.channel}/record", name=name,
                                format="wav", maxDurationSeconds=6, maxSilenceSeconds=2,
                                ifExists="fail", beep="true", terminateOn="#")
        except OSError as exc:
            self.report(f"ARI recording unavailable: {exc}")
            self.remove_recording(name)
            return
        self.recording = name

    def remove_recording(self, name, live=True):
        paths = ["stored", "live"] if live else ["stored"]
        for location in reversed(paths):
            try:
                self.client.request("DELETE", f"/recordings/{location}/{name}")
            except OSError as exc:
                self.report(f"ARI recording cleanup failed: {exc}")

    def recognize(self, name):
        try:
            data = self.client.exchange("GET", f"/recordings/stored/{name}/file", limit=150_000)
            with TemporaryDirectory(prefix="codex-voice-") as directory:
                audio = Path(directory) / "input.wav"
                audio.write_bytes(data)
                result = subprocess.run([str(self.transcriber), str(audio)], check=True,
                                        capture_output=True, text=True, timeout=12,
                                        env=dict(os.environ, TMPDIR=directory))
            return voice_action(result.stdout)
        except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
            self.report(f"Local voice recognition failed: {type(exc).__name__}")
            return None
        finally:
            self.remove_recording(name, live=False)
