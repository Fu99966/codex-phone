"""Exercise foreground sessions with real private sockets and simulated audio."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch
import wave

from .app_server import SessionEvents
from .bench import BenchEndpoint
from .controller import Telephone
from .dictation import dictate_session
from .handset import _capture
from .status import publish


def write_phrase(output, rate):
    with wave.open(str(output), "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", ""))
        audio.writeframes(b"\x00\x02" * (rate // 2))


class ForegroundSessionTest(unittest.TestCase):
    def test_panel_receives_ephemeral_text_and_clears_it(self):
        from . import screen
        with TemporaryDirectory(dir="/tmp") as folder, \
                patch.object(screen, "DEFAULT_SOCKET", Path(folder)/"events.sock"), \
                patch.object(screen, "UI_SOCKET", Path(folder)/"screen.sock"), \
                patch.object(screen, "console_status", return_value={"bench": None}):
            desk = screen.Desk()
            try:
                screen.show(screen.DEFAULT_SOCKET, "record")
                screen.show(screen.DEFAULT_SOCKET, "prompt", "六加七")
                screen.show(screen.DEFAULT_SOCKET, "answer", "答" * 301)
                for _ in range(60):
                    state = desk.snapshot()["desk"]
                    if len(state.get("answer", "")) == 301:
                        break
                    time.sleep(.01)
                self.assertEqual(state["prompt"], "六加七")
                self.assertEqual(state["answer"], "答" * 301)
                desk.act("clear")
                self.assertNotIn("prompt", desk.snapshot()["desk"])
                self.assertNotIn("answer", desk.snapshot()["desk"])
                with self.assertRaises(ValueError):
                    desk.act("approve")
                desk.update("answer", "临时消息")
                desk.info["time"] -= 601
                self.assertNotIn("answer", desk.snapshot()["desk"])
            finally:
                desk.close()

    def test_ten_bench_pickups_submit_and_notify_without_hangup(self):
        with TemporaryDirectory(dir="/tmp") as folder, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as bus:
            root = Path(folder)
            path = root / "events.sock"
            bus.bind(str(path))
            status = path.with_suffix(".status.json")
            arm = path.with_suffix(".dictate.sock")
            endpoint = BenchEndpoint("fake", report=Mock(), dictation_path=arm)
            endpoint.connection = Mock()
            endpoint.connection.write.side_effect = len
            endpoint.ready = True
            phone = Telephone(endpoint)
            endpoint.handle("P CAPS SEQ HOLD", 0, phone)
            publish(status, phone, "bench")
            (root / "dictation-recorder").touch(mode=0o700)
            accept = socket.socket.accept
            recordings = []
            answers = []

            def button():
                endpoint.handle("P BUTTON", time.monotonic(), phone)

            def pickup(listener):
                self.assertFalse(phone.off_hook or phone.alerts)
                if len(answers) == 10:
                    raise KeyboardInterrupt
                if len(answers) % 3 == 0:
                    endpoint.handle("P QUERY", 1, phone)
                    self.assertTrue(endpoint.holding)
                elif len(answers) % 3 == 1:
                    endpoint.control("record", phone)
                else:
                    button()
                listener.settimeout(1)
                return accept(listener)

            def audio_process(command, **options):
                if "--until-stop" in command:
                    self.assertFalse(arm.exists())
                    self.assertIsNotNone(endpoint.dictation)
                    if endpoint.holding:
                        endpoint.handle("P RELEASE", 2, phone)
                        endpoint.handle("P RELEASE", 3, phone)
                    elif len(answers) % 3 == 1:
                        endpoint.control("submit", phone)
                    else:
                        button()
                    self.assertFalse(endpoint.holding or phone.off_hook)
                    self.assertEqual(options["stdin"].recv(32), b"submit")
                    write_phrase(command[1], 16000)
                    recordings.append(Path(command[1]))
                    return Mock(returncode=0)
                return Mock(stdout=str(len(recordings)))

            def process(prompt, cwd, target, **options):
                self.assertEqual(options["sandbox"], "read-only")
                self.assertFalse(options["callback"])
                self.assertTrue(options["b1_notice"])
                self.assertEqual(target, path)
                self.assertFalse(recordings[-1].exists())
                with self.assertRaisesRegex(OSError, "已经有一个"):
                    dictate_session(path, root, False)
                def send(event):
                    if event.kind == "b1_done":
                        endpoint.queue_completion(event, phone)
                    else:
                        phone.event(event)
                relay = SessionEvents(send, "voice-" + prompt, "口述", b1_notice=True)
                relay.handle({"method": "turn/started", "params": {"turn": {"id": prompt}}})
                relay.handle({"method": "item/completed", "params": {"turnId": prompt,
                              "item": {"type": "agentMessage", "text": prompt}}})
                relay.handle({"method": "turn/completed",
                              "params": {"turn": {"id": prompt, "status": "completed"}}})
                self.assertTrue(endpoint.completion_until)
                return 0

            def advance(_):
                self.assertFalse(arm.exists() or phone.ringing or phone.off_hook)
                if endpoint.completion_until:
                    endpoint.poll_completion(phone, time.monotonic())
                    endpoint.handle("P RINGING #"+format(endpoint.sequence, "08X"), endpoint.audio_started+.01, phone)
                    self.assertEqual(endpoint.playback, "ringing")
                elif endpoint.playback == "ringing":
                    endpoint.poll_completion(phone, endpoint.audio_started+1.68)
                    frame = endpoint.connection.write.call_args.args[0]
                    answers.append(bytes.fromhex(frame[6:].split()[0].decode()).decode("utf-16-be"))
                else:
                    self.assertEqual(endpoint.playback, "speech_wait")
                    endpoint.handle("P SPOKEN"+endpoint.speech_id, time.monotonic(), phone)
                publish(status, phone, "bench")

            with patch("codex_phone.dictation.MICROPHONE", root), patch("shutil.which", return_value="codex"), \
                 patch.object(socket.socket, "accept", pickup), patch("subprocess.run", side_effect=audio_process), \
                 patch("codex_phone.dictation.app_server.run", side_effect=process), \
                 patch("codex_phone.dictation.time", Mock(time=time.time, sleep=advance)), redirect_stdout(io.StringIO()):
                with self.assertRaises(KeyboardInterrupt):
                    dictate_session(path, root, False, repeat=True)
            self.assertEqual(answers, ["工作已完成，请查收。"] * 10)
            self.assertEqual(len(set(recordings)), 10)
            self.assertFalse(arm.exists() or phone.alerts or phone.off_hook)

    def test_bench_notices_only_for_confirmed_final_answers(self):
        for status, phase, text, count in [
            ("completed", "final_answer", "长" * 200, 1),
            ("completed", "final_answer", "", 0),
            ("completed", "commentary", "处理中", 0),
            ("interrupted", "final_answer", "结果", 0),
            ("failed", "final_answer", "结果", 0),
        ]:
            events = []
            relay = SessionEvents(events.append, "bench", b1_notice=True)
            relay.handle({"method":"turn/started", "params":{"turn":{"id":"x"}}})
            relay.handle({"method":"item/completed", "params":{"turnId":"x",
                          "item":{"type":"agentMessage", "phase":phase, "text":text}}})
            for _ in range(2):
                relay.handle({"method":"turn/completed", "params":{"turn":{"id":"x", "status":status}}})
            self.assertEqual([e.summary for e in events if e.kind=="b1_done"], [""] * count)
            self.assertNotIn("callback", [e.kind for e in events])

    def test_status_release_leaves_active_calls_and_audio_alone(self):
        from .dictation import release_status_only
        state = dict(statusOnly=True, call="off_hook", voice="idle", pending=0, callbacks=0)
        with patch("codex_phone.dictation.control") as control:
            for change in (dict(statusOnly=False), dict(call="ringing"), dict(pending=1),
                           dict(callbacks=1), dict(voice="recording"), dict(voice="recognizing")):
                self.assertFalse(release_status_only(dict(state, **change), None, False))
            self.assertFalse(release_status_only(state, None, True))
            control.assert_not_called()

    def test_bound_b1_next_turn_after_status_pickup_at_end_of_speech(self):
        from . import desktop, dictation
        from .events import Event
        from .voice_thread import VoiceThread
        with TemporaryDirectory(dir="/tmp") as folder, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as bus:
            root = Path(folder)
            path = root / "events.sock"
            status = path.with_suffix(".status.json")
            bus.bind(str(path))
            bus.settimeout(.02)
            target = VoiceThread("one-thread", root, automatic=True)
            endpoint = BenchEndpoint("fake", report=Mock())
            endpoint.connection = Mock()
            endpoint.connection.write.side_effect = len
            endpoint.ready = True
            phone = Telephone(endpoint)
            publish(status, phone, "bench")
            rounds, playback = [], []
            (root / "dictation-recorder").touch(mode=0o700)

            def capture(audio, *args, **kwargs):
                self.assertFalse(phone.off_hook or endpoint.announcing or phone.alerts)
                if len(rounds) == 2:
                    raise KeyboardInterrupt
                write_phrase(audio, 16000)

            def answer(prompt, binding, address):
                self.assertEqual((binding, address), (target, path))
                rounds.append(prompt)
                turn = dict(status="completed", completedAt=123, id=str(len(rounds)),
                            items=[dict(type="agentMessage", phase="final_answer", text="答复")])
                desktop.deliver(turn, binding, address)
                event = Event.from_wire(bus.recv(4096))
                self.assertEqual((event.kind, event.source), ("b1_done", target.id))
                endpoint.queue_completion(event, phone)
                return 0

            def advance(_):
                if endpoint.completion_until:
                    endpoint.poll_completion(phone, time.monotonic())
                    self.assertTrue(endpoint.announcing)
                    endpoint.handle("P RINGING", endpoint.audio_started + .02, phone)
                elif endpoint.playback == "ringing":
                    endpoint.poll_completion(phone, endpoint.audio_started + 1.7)
                    frame = endpoint.connection.write.call_args.args[0]
                    playback.append(bytes.fromhex(frame[6:].decode()).decode("utf-16-be"))
                    endpoint.handle("P SPEAKING", time.monotonic(), phone)
                elif endpoint.announcing:
                    endpoint.handle("P SPOKEN", time.monotonic(), phone)
                    if len(rounds) == 1:
                        # An early tap precedes the next recording socket.
                        endpoint.handle("P BUTTON", time.monotonic(), phone)
                        self.assertTrue(endpoint.status_only)
                elif endpoint.status_only:
                    try:
                        event = Event.from_wire(bus.recv(4096))
                    except socket.timeout:
                        self.fail("Status-only pickup blocked the next B1 turn")
                    self.assertEqual((event.kind, event.request), ("control", "release"))
                    endpoint.control(event.request, phone)
                else:
                    self.fail("Unexpected wait")
                publish(status, phone, "bench")

            with patch.object(dictation, "DEFAULT_SOCKET", path), patch.object(dictation, "MICROPHONE", root), \
                 patch.object(dictation, "binding", return_value=target), patch("shutil.which", return_value="codex"), \
                 patch.object(dictation, "capture_bench", side_effect=capture), \
                 patch("subprocess.run", side_effect=[Mock(stdout="第一轮"), Mock(stdout="第二轮")]), \
                 patch.object(desktop, "titles", return_value=[]), patch.object(desktop, "run", side_effect=answer), \
                 patch.object(dictation, "time", Mock(time=time.time, sleep=advance)), redirect_stdout(io.StringIO()):
                with self.assertRaises(KeyboardInterrupt):
                    dictate_session(path, dictation.ROOT, False, repeat=True)
            self.assertEqual(rounds, ["第一轮", "第二轮"])
            self.assertEqual(playback, ["工作已完成，请查收。"] * 2)
            self.assertEqual(sum(c.args[0].startswith(b"P RING") for c in endpoint.connection.write.call_args_list), 2)

    def test_handset_standby_does_not_consume_recording_time(self):
        with TemporaryDirectory(dir="/tmp") as folder, redirect_stdout(io.StringIO()):
            root = Path(folder)
            spool = root / "spool/recording"
            spool.mkdir(parents=True)
            client = Mock()
            channel = {"id": "test", "name": "PJSIP/601-aabb",
                       "dialplan": {"context": "codex-phone-private", "exten": "700"}}

            def events(handle, connected, done, *, app, deadline):
                self.assertIsNone(deadline())
                handle({"type": "StasisStart", "channel": channel})
                self.assertGreater(deadline() - time.monotonic(), 88)
                name = client.request.call_args.kwargs["name"]
                write_phrase(spool / (name + ".wav"), 8000)
                handle({"type": "RecordingFinished", "recording": {"name": name}})
                self.assertFalse(done.is_set())
                handle({"type": "ChannelHangupRequest", "channel": channel, "cause": 16})
                handle({"type": "StasisEnd", "channel": channel})
                self.assertTrue(done.is_set())

            client.events.side_effect = events
            _capture(client, root, None, root / "received.wav", 90)
            self.assertTrue((root / "received.wav").exists())
            self.assertFalse(list(spool.iterdir()))
