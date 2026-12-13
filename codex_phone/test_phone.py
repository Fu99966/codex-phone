from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from .app_server import SessionEvents
from .controller import Telephone
from .events import Event, spoken_text
from .hook import convert


class TelephoneTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.endpoint = Mock(ready=True)
        self.phone = Telephone(self.endpoint, lambda: self.now)

    def event(self, kind, ident="1", turn="test"):
        summary = f"请求 {ident} 等待确认" if kind == "request" else ""
        self.phone.event(Event(kind, "source", turn, ident, summary))

    def test_answer_and_hangup_do_not_resolve_requests(self):
        self.event("request")
        self.event("request")
        self.phone.press()
        self.endpoint.speak.assert_called_once_with("请求 1 等待确认")
        self.event("request", "2")
        self.phone.press()
        self.assertFalse(self.phone.off_hook)
        self.assertEqual(self.endpoint.ring.call_count, 2)
        self.assertEqual(len(self.phone.alerts), 2)
        self.phone.press()
        self.endpoint.speak.assert_called_with("请求 2 等待确认")

    def test_resolved_while_ringing_and_reordered(self):
        self.event("resolved")
        self.event("request")
        self.endpoint.ring.assert_not_called()
        self.event("request", "2")
        self.event("resolved", "2")
        self.endpoint.stop.assert_called_once()
        self.event("request", "2")
        self.endpoint.ring.assert_called_once()
        self.assertFalse(self.phone.alerts)

    def test_closed_turn_and_timeout(self):
        self.event("request")
        self.now = 301
        self.phone.tick()
        self.endpoint.stop.assert_called_once()
        self.event("failed")
        self.event("request", "late")
        self.endpoint.ring.assert_called_once()
        self.phone.press()
        self.endpoint.speak.assert_called_once_with("Codex 这一轮遇到错误。")

    def test_pending_request_expires_on_active_link(self):
        self.event("request")
        self.phone.press()
        self.now = 301
        self.phone.tick()
        self.endpoint.speak.assert_called_with("这项提醒已过期。请在电脑上查看。")

    def test_quiet_reminder_recovers_and_excludes_approvals(self):
        self.phone = Telephone(self.endpoint, lambda: self.now, stall_seconds=10)
        self.event("started")
        self.now = 10
        self.phone.tick()
        self.assertIn("没有新进展", self.phone.progress())
        self.endpoint.ring.assert_not_called()
        self.event("activity")
        self.assertNotIn("没有新进展", self.phone.progress())
        self.event("request")
        self.now = 25
        self.assertFalse(self.phone.stalled_turns)
        self.event("resolved")
        self.assertFalse(self.phone.stalled_turns)
        self.now = 35
        self.assertEqual(self.phone.stalled_turns, {("source", "test")})
        self.event("interrupted")
        self.assertFalse(self.phone.stalled_turns)
        self.assertIn("中断", self.phone.progress())

    def test_hooks_match_same_tool_without_permission_tool_use_id(self):
        fields = {"session_id": "s1", "turn_id": "test", "tool_name": "Bash"}
        event, = convert(dict(fields, hook_event_name="PermissionRequest",
                              tool_input={"command": "pwd", "description": "Print working directory"}))
        resolved, activity = convert(dict(fields, hook_event_name="PostToolUse",
                                           tool_input={"command": "pwd"}, tool_use_id="call_1"))
        self.phone.event(event)
        self.phone.event(resolved)
        self.phone.event(activity)
        self.endpoint.ring.assert_called_once()
        self.endpoint.stop.assert_called_once()

    def test_native_rpc_request_resolved_and_completed(self):
        relay = SessionEvents(self.phone.event, "app", "演示")
        relay.handle({"method": "turn/started", "params": {"turn": {"id": "t"}}})
        relay.handle({"method": "item/commandExecution/requestApproval", "id": 4,
                      "params": {"turnId": "t", "command": "pwd"}})
        self.phone.press()
        self.endpoint.speak.assert_called_once_with("Codex 的「演示」有一项终端命令等你确认,请查看电脑。")
        relay.handle({"method": "serverRequest/resolved", "params": {"requestId": 4}})
        relay.handle({"method": "turn/completed", "params": {"turn": {"id": "t", "status": "completed"}}})
        relay.close()
        self.phone.say_status()
        self.endpoint.speak.assert_called_with("Codex 这轮工作完成了。")

    def test_spoken_text_stays_in_ucs2(self):
        line = spoken_text("测试🌺\u200d\n" + "你" * 80)
        self.assertEqual(len(line.encode("utf-16-be")), 120)
        self.assertTrue(line.startswith("测试 "))

    def test_completion_calls_once_without_creating_an_approval(self):
        from .status import publish, read_status

        relay = SessionEvents(self.phone.event, "app", "语音任务", callback=True)
        relay.handle({"method": "turn/started", "params": {"turn": {"id": "t"}}})
        finished = {"method": "turn/completed", "params": {"turn": {"id": "t", "status": "completed"}}}
        relay.handle(finished)
        relay.handle(finished)
        self.endpoint.ring.assert_called_once()
        with TemporaryDirectory() as folder:
            status = Path(folder) / "events.status.json"
            publish(status, self.phone, "bench")
            self.assertEqual(read_status(status)["pending"], 0)
        self.phone.press()
        self.endpoint.speak.assert_called_once_with("「语音任务」已完成。请在电脑上查看结果。")
        self.phone.press()
        self.assertFalse(self.phone.alerts)

    def test_callback_speaks_the_answer_from_its_own_turn(self):
        relay = SessionEvents(self.phone.event, "app", "语音任务", callback=True)
        for turn, reply in [("t", "8"), ("other", "12")]:
            relay.handle({"method": "turn/started", "params": {"turn": {"id": turn}}})
            item = {"type": "agentMessage", "text": reply, "phase": "final_answer"}
            relay.handle({"method": "item/completed", "params": {"turnId": turn, "item": item}})
        relay.handle({"method": "turn/completed", "params": {"turn": {"id": "t", "status": "completed"}}})
        self.phone.press()
        self.endpoint.speak.assert_called_once_with("「语音任务」已完成。8")

    def test_armed_b1_submits_only_on_second_short_press(self):
        import socket
        from .bench import BenchEndpoint

        with TemporaryDirectory(dir="/tmp") as folder, socket.socket(socket.AF_UNIX) as listener:
            path = Path(folder) / "armed.sock"
            listener.bind(str(path))
            listener.listen(1)
            listener.settimeout(1)
            endpoint = BenchEndpoint("fake", report=Mock(), dictation_path=path)
            endpoint.ready = True
            phone = Telephone(endpoint)
            for start, finish in (("P BUTTON", "P QUERY"), ("P BUTTON", "P WAIT"),
                                  ("P BUTTON", "P BUTTON"), ("P QUERY", "P BUTTON"),
                                  ("P QUERY", "P QUERY")):
                endpoint.handle("P READY", 0, phone)
                endpoint.handle(start, 0, phone)
                self.assertIsNotNone(endpoint.dictation)
                with listener.accept()[0] as recorder:
                    recorder.settimeout(1)
                    self.assertTrue(phone.off_hook)
                    endpoint.handle(finish, 1, phone)
                    self.assertEqual(recorder.recv(32), b"submit" if finish == "P BUTTON" else b"")
                    self.assertFalse(phone.off_hook)
            endpoint.ring = Mock(return_value=True)
            endpoint.speak = Mock()
            phone.event(Event("request", "a", "t", "b", "先接听"))
            endpoint.handle("P BUTTON", 2, phone)
            endpoint.speak.assert_called_once_with("先接听")
            self.assertIsNone(endpoint.dictation)


class SipTest(unittest.TestCase):
    def test_ari_originate_answer_playback_and_hangup(self):
        from .sip import SipEndpoint

        client = Mock()
        def events(sink, on_connect, done):
            on_connect()
            done.wait()
        client.events.side_effect = events
        with TemporaryDirectory() as folder:
            endpoint = SipEndpoint("http://localhost:8088", "PJSIP/601", Path(folder), "Tingting", client=client)
            phone = Telephone(endpoint)
            endpoint.speak = Mock()
            try:
                endpoint.poll(phone)
                phone.event(Event("request", "a", "b", "c", "台架测试"))
                channel = endpoint.channel
                self.assertTrue(channel)
                self.assertEqual(client.request.call_args.kwargs["endpoint"], "PJSIP/601")
                endpoint.handle({"type": "StasisStart", "channel": {"id": channel, "state": "Up"}}, phone)
                endpoint.speak.assert_called_once_with("台架测试")
                endpoint.handle({"type": "StasisEnd", "channel": {"id": channel}}, phone)
                self.assertFalse(phone.off_hook)
                self.assertIsNone(endpoint.channel)
            finally:
                endpoint.stop()
                endpoint.close()

    def test_voice_recognizer_cleans_recording(self):
        from .sip import SipEndpoint

        client = Mock()
        client.exchange.return_value = b"mock wave bytes"
        with TemporaryDirectory() as folder:
            endpoint = SipEndpoint("http://localhost:8088", "PJSIP/601", Path(folder), "Tingting", client=client,
                                   transcriber=Path("/bin/echo"))
            try:
                with patch("codex_phone.sip.subprocess.run", return_value=Mock(stdout="進度怎麼樣。\n")) as command:
                    self.assertEqual(endpoint.recognize("rec1"), "status")
                    self.assertFalse(Path(command.call_args.args[0][1]).exists())
                client.request.assert_called_once_with("DELETE", "/recordings/stored/rec1")
            finally:
                endpoint.close()


class ReconnectionTest(unittest.TestCase):
    def sip_phone(self):
        from .sip import SipEndpoint

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        client = Mock()
        client.events.side_effect = lambda sink, connect, done: done.wait()
        endpoint = SipEndpoint("http://localhost:8088", "PJSIP/601", Path(folder.name), "Tingting",
                               client=client, report=Mock())
        self.addCleanup(endpoint.close)
        endpoint.speak = Mock()
        phone = Telephone(endpoint)
        endpoint.handle({"type": "online"}, phone)
        return phone

    def test_sip_reconnect_after_failed_hangup_ignores_late_events(self):
        phone = self.sip_phone()
        endpoint = phone.endpoint
        request = endpoint.client.request
        phone.event(Event("request", "codex", "t", "1", "第一项"))
        old_call = {"id": endpoint.channel, "state": "Up"}
        endpoint.handle({"type": "StasisStart", "channel": old_call}, phone)
        self.assertTrue(phone.off_hook)
        request.side_effect = OSError("offline")
        endpoint.handle({"type": "offline"}, phone)
        self.assertIsNone(endpoint.channel)
        self.assertFalse(endpoint.answered)
        self.assertFalse(phone.off_hook)
        phone.event(Event("request", "codex", "t", "2", "第二项"))
        request.side_effect = None
        endpoint.handle({"type": "online"}, phone)
        request.assert_called_with("DELETE", "/channels/" + old_call["id"])
        endpoint.next_origin = 0
        phone.tick()
        new_call = {"id": endpoint.channel, "state": "Up"}
        self.assertTrue(endpoint.channel)
        self.assertNotEqual(old_call, new_call)
        endpoint.handle({"type": "StasisStart", "channel": old_call}, phone)
        self.assertFalse(phone.off_hook)
        endpoint.handle({"type": "StasisStart", "channel": new_call}, phone)
        endpoint.handle({"type": "ChannelDestroyed", "channel": old_call}, phone)
        self.assertTrue(phone.off_hook)
        endpoint.speak.assert_called_with("第二项")

    def test_sip_waits_for_registration_and_rings_once(self):
        phone = self.sip_phone()
        endpoint = phone.endpoint
        extension = {"technology": "PJSIP", "resource": "601", "state": "offline"}
        state = {"type": "EndpointStateChange", "endpoint": extension}
        endpoint.handle(state, phone)
        phone.event(Event("request", "codex", "t", "1", "第一项"))
        endpoint.client.request.assert_not_called()
        extension["state"] = "online"
        endpoint.handle(state, phone)
        phone.tick()
        self.assertTrue(endpoint.channel)
        endpoint.handle({"type": "offline"}, phone)
        endpoint.handle({"type": "online"}, phone)
        endpoint.handle(state, phone)
        endpoint.next_origin = 0
        phone.tick()
        self.assertIsNone(endpoint.channel)

    @patch("codex_phone.bench.serial.Serial")
    @patch("codex_phone.bench.time.monotonic")
    def test_serial_link_with_no_replies_stops_before_reconnecting(self, clock, serial):
        from .bench import BenchEndpoint

        endpoint = BenchEndpoint("fake")
        phone = Telephone(endpoint)
        connection = serial.return_value
        connection.in_waiting = 8
        connection.read.side_effect = [b"P READY\n", b"", b"P READY\n"]
        connection.write.side_effect = len
        clock.return_value = 1
        endpoint.poll(phone)
        phone.event(Event("request", "codex", "t", "1", "第一项"))
        connection.write.assert_called_with(b"P RING\n")
        clock.return_value = 4.1
        endpoint.poll(phone)
        connection.write.assert_called_with(b"P STOP\n")
        connection.close.assert_called_once()
        self.assertFalse(endpoint.ready)
        self.assertIsNone(phone.ringing)
        phone.event(Event("request", "codex", "t", "2", "第二项"))
        clock.return_value = 8
        endpoint.poll(phone)
        serial.assert_called_once()
        clock.return_value = 10
        endpoint.poll(phone)
        phone.tick()
        self.assertEqual(phone.ringing, ("codex", "t", "2"))
