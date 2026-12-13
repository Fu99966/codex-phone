"""Serial compatibility and protection against late modem results."""
import unittest
from unittest.mock import Mock, call, patch

from .bench import BenchEndpoint


class SerialResultsTest(unittest.TestCase):
    def test_b1_completion_rings_then_speaks_once_without_pickup(self):
        from .controller import Telephone
        from .events import Event
        from .dictation import idle
        endpoint = BenchEndpoint("fake", report=Mock())
        endpoint.ready = True
        endpoint.connection = Mock()
        endpoint.connection.write.side_effect = len
        phone = Telephone(endpoint)
        event = Event.from_wire('{"kind":"b1_done","source":"desktop","turn":"one"}')
        phone.off_hook = True
        endpoint.queue_completion(event, phone)
        endpoint.poll_completion(phone, 0)
        endpoint.connection.write.assert_not_called()
        phone.off_hook = False
        endpoint.poll_completion(phone, 0)
        state = dict(call="idle", voice="idle", pending=0)
        self.assertFalse(idle(dict(state, playback=endpoint.playback)))
        endpoint.connection.write.assert_called_once_with(b"P RING\n")
        endpoint.handle("P RINGING", endpoint.audio_started + .03, phone)
        endpoint.poll_completion(phone, endpoint.audio_started + 1.48)
        self.assertEqual(endpoint.playback, "ringing")
        endpoint.poll_completion(phone, endpoint.audio_started + 1.67)
        self.assertEqual(endpoint.playback, "speech_wait")
        endpoint.handle("P SPEAKING", endpoint.audio_started + .1, phone)
        self.assertFalse(idle(dict(state, playback=endpoint.playback)))
        endpoint.handle("P SPOKEN", endpoint.audio_started + 2, phone)
        self.assertTrue(idle(dict(state, playback=endpoint.playback)))
        endpoint.queue_completion(event, phone)
        endpoint.poll_completion(phone, 3)
        phone.tick()
        phrase = "工作已完成，请查收。".encode("utf-16-be").hex().upper()
        self.assertEqual(endpoint.connection.write.call_args_list, [call(b"P RING\n"), call(f"P SAY {phrase}\n".encode())])
        self.assertFalse(phone.alerts or phone.ringing or phone.off_hook)
        endpoint.queue_completion(Event("b1_done", "desktop", "two", "", ""), phone)
        endpoint.poll_completion(phone, 4)
        endpoint.poll_completion(phone, endpoint.audio_started + 1.8)
        self.assertEqual(endpoint.playback, "speech_wait")
        endpoint.poll_completion(phone, endpoint.audio_started + 15)
        self.assertEqual(endpoint.playback, "error")
        self.assertTrue(idle(dict(state, playback=endpoint.playback)))


    def test_notification_errors_and_pending_approval(self):
        from .controller import Telephone
        from .events import Event
        endpoint = BenchEndpoint("fake", report=Mock())
        endpoint.ready = endpoint.sequenced = True
        endpoint.sequence = 0
        endpoint.connection = Mock()
        endpoint.connection.write.side_effect = len
        phone = Telephone(endpoint)
        endpoint.queue_completion(Event("b1_done", "desktop", "a", "", ""), phone)
        endpoint.poll_completion(phone, 0)
        endpoint.handle("P ERROR TONE #000000FF", 0, phone)
        self.assertEqual(endpoint.playback, "ring_wait")
        phone.event(Event("request", "other", "b", "call", "审批"))
        self.assertFalse(phone.ringing)
        endpoint.handle("P ERROR TONE #00000001", 1, phone)
        self.assertEqual(endpoint.playback, "speech_wait")
        endpoint.handle("P RING_TIMEOUT #00000001", 2, phone)
        self.assertTrue(endpoint.announcing)
        endpoint.handle("P SPOKEN #00000002", 3, phone)
        phone.tick()
        self.assertTrue(phone.ringing)
        self.assertEqual(endpoint.ring_id, " #00000003")

    @patch("codex_phone.bench.time.monotonic", return_value=10)
    def test_audio_ack_is_bound_to_command_and_first_response(self, clock):
        from .status import publish, read_status
        from .controller import Telephone
        from pathlib import Path
        from tempfile import TemporaryDirectory
        endpoint = BenchEndpoint("fake", report=Mock())
        endpoint.connection = Mock()
        endpoint.connection.write.side_effect = len
        phone = Telephone(endpoint)
        endpoint.handle("P READY", 9, phone)
        endpoint.handle("P CAPS SEQ HOLD", 9, phone)
        endpoint.sequence = 0
        endpoint.ring()
        endpoint.handle("P RINGING #000000FF", 10.01, phone)
        self.assertEqual(endpoint.playback, "ring_wait")
        endpoint.handle("P RINGING #00000001", 10.02, phone)
        endpoint.handle("P RINGING #00000001", 12.7, phone)
        self.assertEqual((endpoint.playback, endpoint.ack_ms), ("ringing", 20))
        endpoint.stop_audio()
        clock.return_value = 13
        endpoint.speak("测试")
        self.assertEqual(endpoint.playback, "speech_wait")
        with TemporaryDirectory() as d:
            output = Path(d) / "status.json"
            clock.return_value = 15
            publish(output, phone, "bench")
            self.assertTrue(read_status(output)["ackLate"])
            endpoint.handle("P SPEAKING #00000003", 15.1, phone)
            for line in ("P ERROR TONE #00000001", "P SPOKEN #000000FF", "P ERROR AUDIO", "P RINGING #00000003"):
                endpoint.handle(line, 16, phone)
            publish(output, phone, "bench")
            state = read_status(output)
            self.assertEqual((state["playback"], state["ackMs"], state["ackLate"]), ("playing", 2100, False))
        endpoint.handle("P SPOKEN #00000003", 17, phone)
        endpoint.handle("P SPEAKING #00000003", 18, phone)
        self.assertEqual(endpoint.playback, "done")
        endpoint.close()
        self.assertEqual((endpoint.playback, endpoint.ack_ms), ("idle", None))

    def test_legacy_speech_and_hangup_drop_late_audio(self):
        endpoint = BenchEndpoint("fake", report=Mock())
        endpoint.connection = Mock()
        endpoint.connection.write.side_effect = len
        phone = Mock()
        endpoint.speak("测试")
        endpoint.handle("P SPEAKING", endpoint.audio_started + .25, phone)
        self.assertEqual((endpoint.playback, endpoint.ack_ms), ("playing", 250))
        endpoint.stop()
        endpoint.handle("P SPOKEN", 4, phone)
        self.assertEqual(endpoint.playback, "idle")
        endpoint.ring()
        endpoint.handle("P ERROR TONE", 5, phone)
        phone.ring_timeout.assert_called_once()
        self.assertEqual(endpoint.playback, "error")

    def test_release_only_clears_an_independent_status_query(self):
        from .controller import Telephone
        from .events import Event
        endpoint = BenchEndpoint("fake", report=Mock())
        endpoint.connection = Mock()
        endpoint.connection.write.side_effect = len
        phone = Telephone(endpoint)
        endpoint.handle("P READY", 0, phone)
        endpoint.handle("P QUERY", 1, phone)
        self.assertTrue(endpoint.status_only and phone.off_hook)
        endpoint.control("release", phone)
        self.assertFalse(phone.off_hook or endpoint.status_only)
        phone.event(Event("request", "source", "turn", "approve", "审批"))
        endpoint.control("release", phone)
        self.assertTrue(phone.ringing)
        endpoint.control("answer", phone)
        endpoint.control("release", phone)
        self.assertTrue(phone.off_hook and phone.current)
        endpoint.control("hangup", phone)
        self.assertFalse(phone.off_hook)
        self.assertTrue(phone.alerts)

    def test_cancel_during_hold_never_sends_a_submit(self):
        import socket
        from .controller import Telephone
        endpoint = BenchEndpoint("fake", report=Mock())
        phone = Telephone(endpoint)
        endpoint.ready = True
        endpoint.holding = True
        endpoint.dictation, reader = socket.socketpair()
        with reader:
            reader.settimeout(1)
            phone.pick_up(dictate=True)
            endpoint.control("cancel", phone)
            endpoint.handle("P RELEASE", 1, phone)
            endpoint.control("submit", phone)
            self.assertEqual(reader.recv(32), b"")
            self.assertFalse(phone.off_hook or endpoint.holding)

    @patch("codex_phone.bench.serial.Serial")
    def test_status_pickup_before_callback_does_not_block_the_return_call(self, serial):
        from .controller import Telephone
        from .events import Event
        connection = serial.return_value
        connection.write.side_effect = len
        connection.in_waiting = 48
        connection.read.side_effect = [b"P READY\nP BUTTON\n", b"", b"", b""]
        endpoint = BenchEndpoint("fake", report=Mock())
        phone = Telephone(endpoint)
        endpoint.poll(phone)
        self.assertTrue(phone.off_hook)
        phone.event(Event("callback", "voice", "first", "done", "答案是八"))
        endpoint.poll(phone)
        self.assertEqual(phone.ringing, ("voice", "first", "done"))
        self.assertEqual(connection.write.call_args_list[-2:], [call(b"P STOP\n"), call(b"P RING\n")])
        endpoint.handle("P BUTTON", 1, phone)
        phone.event(Event("callback", "voice", "next", "done", "第二项"))
        endpoint.poll(phone)
        self.assertTrue(phone.off_hook)
        self.assertEqual(phone.current, ("voice", "first", "done"))
        phone.hang_up()
        self.assertEqual(phone.ringing, ("voice", "next", "done"))

    @patch("codex_phone.bench.serial.Serial")
    @patch("codex_phone.bench.time.monotonic")
    def test_lost_first_caps_reply(self, clock, serial):
        connection = serial.return_value
        connection.write.side_effect = len
        connection.in_waiting = 32
        connection.read.side_effect = [b"P READY\n", b"P READY\n", b"P CAPS SEQ\nP READY\n"]
        endpoint = BenchEndpoint("fake", report=Mock())
        phone = Mock()
        for t in (2, 3, 4):
            clock.return_value = t
            endpoint.poll(phone)
        self.assertEqual(connection.write.call_args_list.count(call(b"P CAPS\n")), 2)
        self.assertTrue(endpoint.sequenced)

    @patch("codex_phone.bench.serial.Serial")
    def test_late_tone_results_do_not_cancel_the_next_ring(self, serial):
        connection = serial.return_value
        connection.write.side_effect = len
        connection.in_waiting = 64
        connection.read.return_value = b"P CAPS SEQ\r\nP READY\r\n"
        endpoint = BenchEndpoint("fake", report=Mock())
        endpoint.sequence = 0xFFFFFFFD
        phone = Mock()
        endpoint.poll(phone)
        endpoint.ring()
        endpoint.stop_audio()
        endpoint.ring()
        self.assertEqual(connection.write.call_args_list, [
            call(b"P CAPS\n"), call(b"P PING\n"), call(b"P RING #FFFFFFFE\n"),
            call(b"P STOP #FFFFFFFF\n"), call(b"P RING #00000001\n"),
        ])
        for line in ("P RING_TIMEOUT #FFFFFFFE", "P ERROR TONE #FFFFFFFF", "P RING_TIMEOUT"):
            endpoint.handle(line, 1, phone)
        phone.ring_timeout.assert_not_called()
        endpoint.handle("P RING_TIMEOUT #00000001", 2, phone)
        endpoint.handle("P RING_TIMEOUT #00000001", 2, phone)
        phone.ring_timeout.assert_called_once()

    def test_maximum_speech_and_legacy_fallback_after_reconnect(self):
        endpoint = BenchEndpoint("fake", report=Mock())
        endpoint.connection = Mock()
        endpoint.connection.write.side_effect = len
        endpoint.handle("P CAPS SEQ", 0, Mock())
        endpoint.sequence = 2
        endpoint.speak("中" * 60)
        endpoint.connection.write.assert_called_once_with(b"P SAY " + b"4E2D" * 60 + b" #00000003\n")
        endpoint.close()
        endpoint.connection = Mock()
        endpoint.connection.write.side_effect = len
        phone = Mock()
        endpoint.handle("P READY", 1, phone)
        endpoint.ring()
        endpoint.connection.write.assert_called_once_with(b"P RING\n")
        endpoint.handle("P RING_TIMEOUT", 2, phone)
        phone.ring_timeout.assert_called_once()
