"""Offline checks for the one desktop conversation. Never sends a real prompt."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import json
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from . import desktop, screen, dictation
from .voice_thread import VoiceThread


def sample(ident, prompt, answer, status="completed"):
    return {"id":ident, "status":status, "completedAt":123 if status != "inProgress" else None, "items":[
        {"type":"userMessage", "content":[{"type":"text", "text":prompt}]},
        {"type":"agentMessage", "phase":"commentary", "text":"处理中"},
        {"type":"agentMessage", "phase":"final_answer", "text":answer}]}


class DesktopTest(unittest.TestCase):
    def setUp(self):
        self.target = VoiceThread(str(uuid4()), Path("/tmp"))
        self.path = Path("/tmp/isolated-test.sock")

    def test_review_requires_unique_current_prompt(self):
        with TemporaryDirectory(dir="/tmp") as directory, \
                patch.object(screen, "DEFAULT_SOCKET", Path(directory)/"events.sock"), \
                patch.object(screen, "UI_SOCKET", Path(directory)/"text.sock"), \
                patch.object(screen, "console_status", return_value={"bench":None}), \
                patch.object(screen, "binding", return_value=self.target), \
                patch.object(desktop, "run", return_value=0) as run, ThreadPoolExecutor(1) as pool:
            desk = screen.Desk()
            try:
                for decision in ("discard", "send"):
                    screen.show(screen.DEFAULT_SOCKET, "record")
                    screen.show(screen.DEFAULT_SOCKET, "prompt", "测试")
                    job = pool.submit(dictation.submit_prompt, "测试", self.target.cwd,
                                      screen.DEFAULT_SOCKET, self.target)
                    for _ in range(100):
                        token = desk.snapshot()["desk"].get("reviewId")
                        if token:
                            break
                        time.sleep(.01)
                    self.assertTrue(token)
                    with self.assertRaises(ValueError):
                        desk.act("send", "stale")
                    run.assert_not_called()
                    desk.act(decision, token)
                    with self.assertRaises(ValueError):
                        desk.act("send", token)
                    if decision == "send":
                        self.assertEqual(job.result(timeout=1), 0)
                    else:
                        with self.assertRaisesRegex(ValueError, "取消"):
                            job.result(timeout=1)
                run.assert_called_once_with("测试", self.target, screen.DEFAULT_SOCKET)
            finally:
                desk.close()

    def test_desktop_answer_tracks_new_matching_turn_only(self):
        old = sample("previous", "问题", "旧回答")
        parallel = sample("other", "另一个问题", "其他回答")
        current = sample("new", "问题", "22")
        read = Mock(side_effect=[[old], [parallel, old],
                    [dict(current, status="inProgress"), parallel, old],
                    [sample("later","问题","迟来的其他回答"),current,parallel,old]])
        published = []
        with patch.object(desktop, "history", return_value=nullcontext(read)), \
                patch.object(desktop, "enqueue") as send, patch.object(desktop, "show") as show, \
                patch("codex_phone.events.Event.send", lambda event, path: published.append(event)), \
                patch("codex_phone.desktop.time.sleep"):
            self.assertEqual(desktop.run("问题", self.target, self.path), 0)
        send.assert_called_once_with(self.target, "问题")
        self.assertEqual([c.args[1] for c in show.call_args_list], ["queued","accepted","answer"])
        self.assertEqual(show.call_args.args[-1], "22")
        self.assertEqual([(e.kind, e.turn, e.summary) for e in published],
                         [("b1_done", "new", "")])

    def delegation(self):
        from .addressing import Destination
        other = Destination("红色座机", VoiceThread(str(uuid4()), Path("/tmp")))
        parent = dict(sample("parent", "任务", "已通知"), itemsView="full", rootTurnId="parent")
        parent["items"].insert(1, dict(type="mcpToolCall", server="codex_app",
            tool="send_message_to_thread", status="completed", arguments={"threadId":other.target.id},
            result={"content":[{"type":"text","text":json.dumps({"threadId":other.target.id})}]}))
        child = dict(sample("child", "", "真正的结果"), rootTurnId="parent")
        return parent, other, child

    def test_delegation_waits_for_exact_root_then_announces_child_once(self):
        parent, other, child = self.delegation()
        unrelated = dict(sample("other", "", "无关"), rootTurnId="unrelated")
        pending = dict(child, status="interrupted", completedAt=None)
        sent = []
        def notify(event, path):
            self.assertEqual(poll.call_count, 3)
            sent.append((event.kind, event.source, event.turn))
        poll = Mock(side_effect=[[unrelated], [unrelated, pending], [unrelated, child]])
        with patch.object(desktop, "history", return_value=nullcontext(poll)), \
             patch.object(desktop, "titles", return_value=[other]), patch.object(desktop, "show") as show, \
             patch.object(desktop, "enqueue") as send, patch("codex_phone.desktop.time.sleep"), \
             patch("codex_phone.events.Event.send", notify):
            desktop.deliver(parent, self.target, self.path)
        send.assert_not_called()
        self.assertEqual(sent, [("b1_done",other.target.id,"child")])
        self.assertEqual([c.args[1] for c in show.call_args_list], ["delegated","answer"])
        self.assertEqual(show.call_args.args[2], "真正的结果")

    def test_delegation_never_claims_failure_ambiguity_or_unverified_target(self):
        parent, other, child = self.delegation()
        for outcome in [[dict(child, status="failed")], [child,dict(child,id="second")],
                        [dict(child, status="interrupted")], [sample("child","","")]]:
            with patch.object(desktop,"history",return_value=nullcontext(lambda:outcome)), \
                 patch.object(desktop,"titles",return_value=[other]), patch.object(desktop,"show"), \
                 patch("codex_phone.events.Event.send") as announce, patch("codex_phone.desktop.time.sleep",side_effect=desktop.DeliveryError("timeout")):
                with self.assertRaises(desktop.DeliveryError):
                    desktop.deliver(parent,self.target,self.path)
                announce.assert_not_called()
        with patch("codex_phone.events.Event.send") as announce, patch.object(desktop,"titles",return_value=[]):
            for change in (dict(status="failed"), dict(error={"message":"failed"}),dict(result={}),dict()):
                broken=dict(parent,items=[dict(parent["items"][1],**change),parent["items"][-1]])
                with self.assertRaises(desktop.DeliveryError):
                    desktop.deliver(broken,self.target,self.path)
            announce.assert_not_called()

    def test_summary_omits_transfer_so_read_exact_full_turn(self):
        parent, other, child = self.delegation()
        summary = dict(parent, itemsView="summary", items=[parent["items"][-1]])
        unrelated = dict(parent,id="other")
        api = Mock(side_effect=[dict(data=[unrelated], nextCursor="next"), dict(data=[parent])])
        with patch.object(desktop,"app_connection",return_value=nullcontext(api)):
            turn = desktop.completed_details(summary,self.target)
        self.assertEqual(turn, parent)
        self.assertEqual(desktop.forwarded_to(turn), other.target.id)
        self.assertEqual(api.call_args.args[2]["itemsView"],"full")
        self.assertEqual(api.call_args.args[2]["cursor"],"next")
        with patch.object(desktop,"app_connection",return_value=nullcontext(lambda *_:dict(data=[unrelated]))), \
             patch("codex_phone.events.Event.send") as announce:
            with self.assertRaises(desktop.DeliveryError):
                desktop.deliver(summary,self.target,self.path)
            announce.assert_not_called()

    def test_delegation_deadline_and_cycle_do_not_signal_success(self):
        parent, other, child = self.delegation()
        with patch.object(desktop,"history",return_value=nullcontext(lambda:[])), \
             patch("codex_phone.events.Event.send") as announce:
            with self.assertRaisesRegex(desktop.DeliveryError,"还没有确认"):
                desktop.await_delegated(other.target, "parent", 0)
            with self.assertRaisesRegex(desktop.DeliveryError,"循环转交"):
                desktop.deliver(parent,other.target,self.path)
            with self.assertRaises(desktop.DeliveryError):
                desktop.deliver(dict(child,completedAt=None),other.target,self.path)
            announce.assert_not_called()

    def test_transfer_status_preserves_target_on_clear(self):
        parent, other, child = self.delegation()
        with TemporaryDirectory(dir="/tmp") as tmp, \
             patch.object(screen,"UI_SOCKET",Path(tmp)/"test.sock"),patch.object(screen,"DEFAULT_SOCKET",Path(tmp)/"events.sock"):
            desk = screen.Desk()
            try:
                desk.update("delegated",json.dumps([other.target.id, other.title, "tmp"]))
                self.assertEqual(desk.info["phase"], "delegated")
                desk.act("clear")
                self.assertEqual(desk.info["destinationId"],other.target.id)
                self.assertNotIn("answer",desk.info)
            finally:
                desk.close()

    def test_no_completion_speech_for_failed_interrupted_or_empty_answer(self):
        with patch("codex_phone.events.Event.send") as send:
            for status, text in [("failed", "失败"), ("interrupted", "中断"), ("completed", "")]:
                with self.assertRaises(desktop.DeliveryError):
                    desktop.deliver(sample("new", "问题", text, status), self.target, self.path)
            send.assert_not_called()

    def test_interrupted_turn_and_connection_loss_never_requeue(self):
        for value in ([sample("new", "问题", "", "interrupted")], OSError()):
            read = Mock(side_effect=[[],value])
            with patch.object(desktop,"history",return_value=nullcontext(read)), \
                    patch.object(desktop,"enqueue") as send, patch.object(desktop,"show") as show, \
                    patch("codex_phone.events.Event.send") as relay:
                self.assertEqual(desktop.run("问题",self.target,self.path),1)
                self.assertEqual(show.call_args.args[1],"error")
                send.assert_called_once()
                relay.assert_not_called()

    def test_unfinished_history_snapshot_waits_for_desktop_answer(self):
        pending = dict(sample("turn", "测试", "", "interrupted"), completedAt=None)
        final = sample("turn", "测试", "19")
        read = Mock(side_effect=[[], [pending], [pending], [final]])
        with patch.object(desktop, "history", return_value=nullcontext(read)), \
                patch.object(desktop, "enqueue") as send, patch.object(desktop, "show"), \
                patch.object(desktop, "deliver") as deliver, patch("codex_phone.desktop.time.sleep"):
            self.assertEqual(desktop.run("测试", self.target, self.path), 0)
        send.assert_called_once()
        deliver.assert_called_once_with(final, self.target, self.path)

    def test_queue_is_addressed_and_does_not_use_a_shell(self):
        with patch("subprocess.run", return_value=Mock(returncode=0)) as invoke:
            desktop.enqueue(self.target, "测试")
        self.assertEqual(invoke.call_args_list[0].args[0],
                         ["codex","queue","--thread",self.target.id,"--message","测试"])
        self.assertEqual(invoke.call_args_list[1].args[0][-1],"codex://threads/"+self.target.id)

    def test_explicit_automatic_mode_uses_bound_thread(self):
        target = VoiceThread(self.target.id, self.target.cwd, True)
        with patch.object(desktop,"run",return_value=0) as run, patch.object(screen,"review_prompt") as preview:
            self.assertEqual(dictation.submit_prompt("问题",target.cwd,self.path,target),0)
            preview.assert_not_called()
            run.assert_called_once_with("问题",target,self.path)

    def test_lost_or_replaced_binding_stops_dispatch(self):
        target = VoiceThread(self.target.id, self.target.cwd, True)
        for changed in (None, self.target, VoiceThread(str(uuid4()), target.cwd, True)):
            with patch.object(dictation, "binding", return_value=changed):
                with self.assertRaisesRegex(ValueError, "未发送"):
                    dictation.check_binding(target)

    def test_auto_mode_only_accepts_boolean_true(self):
        import json
        from . import voice_thread
        with TemporaryDirectory() as folder, patch.object(voice_thread, "BINDING", Path(folder)/"target"):
            for flag in (False, "true", 1, True):
                voice_thread.BINDING.write_text(json.dumps(dict(threadId=self.target.id, cwd=folder, automatic=flag)))
                self.assertIs(voice_thread.binding().automatic, flag is True)

