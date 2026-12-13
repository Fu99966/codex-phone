"""No real prompt is queued. Exercise the private web review socket and title selection."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
import socket
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from . import desktop, dictation, screen
from .addressing import Destination, destination, resolve
from .voice_thread import VoiceThread


class AddressTest(unittest.TestCase):
    def setUp(self):
        self.default = VoiceThread(str(uuid4()), Path("/tmp"), True)
        self.other = Destination("小鸟项目", VoiceThread(str(uuid4()), Path("/tmp")))

    def test_title_with_or_without_whisper_punctuation(self):
        for prompt in ("发给小鸟项目，整理进度。", "发送到「小鸟项目」整理进度。",
                       "小鸟项目 整理进度。", "發給小鳥項目整理进度。", "请帮我发 给小鸟项目，整理进度。"):
            self.assertEqual(resolve(prompt, [self.other]), (self.other, "整理进度。"))
        self.assertEqual(resolve("发给B一语音七加五", [Destination("B1 语音", self.default)])[1], "七加五")
        self.assertEqual(resolve("今天小鸟项目怎么样", [self.other]), (None, "今天小鸟项目怎么样"))

    def test_decorated_title_does_not_leak_into_body(self):
        for title in ("项目（测试）", "测试…", "进度🐟"):
            choice = Destination(title, self.other.target)
            self.assertEqual(resolve("发给" + title + "，-5加三", [choice]), (choice, "-5加三"))

    def test_no_automatic_fallback_for_address_errors(self):
        duplicate = Destination("小鸟 项目", self.default)
        for prompt, titles in [("发给不存在的标题，继续", [self.other]), ("发给小鸟项目。", [self.other]),
                               ("小鸟项目，继续", [self.other, duplicate])]:
            with self.assertRaises(ValueError):
                resolve(prompt, titles)
        short = Destination("小鸟", self.default)
        self.assertEqual(resolve("小鸟项目继续", [short, self.other]), (self.other, "继续"))

    def test_explicit_boundary_keeps_first_word_of_task(self):
        short = Destination("小鸟", self.default)
        for prompt in ("发给小鸟，项目怎么运行？", "发给「小鸟」项目怎么运行？",
                       "小鸟：项目怎么运行？", '发送给“小鸟”，项目怎么运行？'):
            with self.subTest(prompt=prompt):
                self.assertEqual(resolve(prompt, [short, self.other]), (short, "项目怎么运行？"))
        self.assertEqual(resolve("发给小鸟项目，项目怎么运行？", [short, self.other]),
                         (self.other, "项目怎么运行？"))

    def test_address_after_pause_always_needs_web_review(self):
        for prefix in ("嗯，发给", "请，发给", "呃，帮我发给", "嗯...发 给", "請幫我發給"):
            prompt = prefix + "小鸟项目，帮我写个总结"
            with self.subTest(prefix=prefix), patch.object(dictation, "binding", return_value=self.default), \
                    patch.object(desktop, "titles", return_value=[self.other]), \
                    patch.object(screen, "review_prompt", side_effect=ValueError("取消")) as review, \
                    patch.object(desktop, "run") as send:
                with self.assertRaisesRegex(ValueError, "取消"):
                    dictation.route_prompt(prompt, self.default.cwd, Path("/tmp/test.sock"), self.default)
                review.assert_called_once_with(Path("/tmp/test.sock"), self.other, "帮我写个总结")
                send.assert_not_called()
        self.assertEqual(resolve("嗯，今天吃什么", [self.other]), (None, "嗯，今天吃什么"))

    def test_unknown_address_cannot_be_a_shorter_title(self):
        short = Destination("小鸟", self.default)
        for prompt in ("发给「小鸟音乐」，请整理", "发给小鸟音乐，继续", "嗯，发给未知对话，继续"):
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):
                resolve(prompt, [short, self.other])

    def test_clear_while_queued_preserves_destination_until_reply(self):
        with TemporaryDirectory(dir="/tmp") as folder, \
                patch.object(screen, "DEFAULT_SOCKET", Path(folder)/"events.sock"), \
                patch.object(screen, "UI_SOCKET", Path(folder)/"screen.sock"), \
                patch.object(screen, "console_status", return_value={"bench":None}), \
                patch.object(screen, "binding", return_value=self.default):
            desk = screen.Desk()
            try:
                desk.info.update(phase="queued", prompt="正文", destinationTitle=self.other.title,
                                 destinationId=self.other.target.id, destinationProject="tmp")
                desk.act("clear")
                self.assertNotIn("prompt", desk.snapshot()["desk"])
                desk.update("answer", "回答")
                self.assertEqual(desk.snapshot()["desk"]["threadId"], self.other.target.id)
                desk.act("clear")
                self.assertEqual(desk.snapshot()["desk"]["threadId"], self.default.id)
            finally:
                desk.close()

    def test_dialog_dictation_keeps_the_spoken_task(self):
        phone = Destination("红色座机", self.other.target)
        for phrase, expected in (
            ("在这个红色做机这个对号框里面你说继续用物然后完成之后告诉我", "继续用物然后完成之后告诉我"),
            ("在红色座机的对话框里说：继续任务，完成后告诉我。", "继续任务，完成后告诉我。"),
            ("请帮我在「红色座机」这个对话里发一句，七加五是多少", "七加五是多少"),
            ("在這個紅色座機的對話框裡面，你說繼續任務", "繼續任務"),
            ("在红色坐机里面说继续", "继续"),
            ("给红色座机这个聊天窗口发消息，先别改文件", "先别改文件"),
            ("发给红色做机，继续任务", "继续任务"),
            ("指定聊天框为红色座机，继续任务", "继续任务"),
            ("我指定红色座机，继续任务", "继续任务"),
            ("嗯，我指定聊天框是红色座机，继续任务", "继续任务"),
            ("我要指定对话框，红色座机，继续任务", "继续任务"),
            ("发送到聊天框红色座机，继续任务", "继续任务"),
            ("聊天框是红色座机，继续任务", "继续任务"),
            ("请指定红色座机这个聊天框，说继续任务", "继续任务"),
            ("红色做机，帮我看看", "帮我看看"),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(resolve(phrase, [phone]), (phone, expected))

    def test_spoken_continuation_before_default(self):
        phone = Destination("红色座机", self.other.target)
        second = Destination("蓝色座机", self.default)
        for prompt, expected in [("让红色座机继续工作","继续工作"),
                                 ("请帮我让红色座机，继续处理上次的任务。","继续处理上次的任务。"),
                                 ("剩的做機繼續工作","繼續工作")]:
            self.assertEqual(resolve(prompt, [phone]), (phone, expected))
        with self.assertRaises(ValueError):
            resolve("剩的做機繼續工作", [phone, second])
        with self.assertRaises(ValueError):
            resolve("让不存在的对话继续工作", [phone])
        for phrase in ("继续工作", "请继续处理", "明天继续工作吗", "我想继续做饭"):
            self.assertEqual(resolve(phrase, [phone]), (None, phrase))

    def test_project_address_asr_requires_web_confirmation(self):
        target = Destination("红色座机", self.other.target)
        phrase = "我在红素做的这个项目上让他继续工作"
        for prompt, body in [
                (phrase, "继续工作"),
                ("我在红素做的，这个项目上，让他继续工作。", "继续工作。"),
                ("我在红色座机这个对话框里说，继续", "继续"),
                ("在红色座机这个项目里，帮我整理文档", "帮我整理文档"),
                ("帮我让红色座机这个项目继续工作", "继续工作"),
                ("我在红色座机项目里让它保留 -5 和 A/B。", "保留 -5 和 A/B。")]:
            self.assertEqual(resolve(prompt, [target]), (target, body))
        self.assertEqual(resolve("在小鸟项目里让他继续", [self.other]), (self.other, "继续"))
        path = Path("/tmp/isolated-project.sock")
        with patch.object(dictation, "binding", return_value=self.default), \
             patch.object(desktop, "titles", return_value=[target]) as titles, \
             patch.object(screen, "review_prompt", side_effect=ValueError("取消")) as review, \
             patch.object(desktop, "run") as send:
            with self.assertRaisesRegex(ValueError, "取消"):
                dictation.route_prompt(phrase, self.default.cwd, path, self.default)
            review.assert_called_once_with(path, target, "继续工作")
            review.side_effect = None
            review.return_value = "继续"
            titles.side_effect = [[target], [Destination(target.title, self.default)]]
            with self.assertRaises(ValueError):
                dictation.route_prompt(phrase, self.default.cwd, path, self.default)
            send.assert_not_called()

    def test_unknown_or_ambiguous_project_never_defaults(self):
        a = Destination("红色座机", self.other.target)
        b = Destination("红色座椅", self.default)
        for speech in ("我在红素做的这个项目上让他继续工作", "在红色这个项目里让他继续",
                       "我在未知标题这个项目上让他继续", "在红色座机这个项目上让他",
                       "我在红绿做这个项目里让他继续"):
            with self.subTest(speech=speech), self.assertRaises(ValueError):
                resolve(speech, [a,b])
        for speech in ("帮我写一份项目介绍", "我在这个项目里遇到问题", "明天深圳下雨吗",
                       "红素做的天气预报", "帮我看看这个项目上的进度"):
            self.assertEqual(resolve(speech, [a]), (None, speech))

    def test_uncertain_dialog_does_not_auto_send(self):
        phone = Destination("红色座机", self.other.target)
        similar = Destination("红色坐机", self.default)
        with patch.object(dictation, "binding", return_value=self.default), \
             patch.object(desktop, "titles", return_value=[phone, similar]), \
             patch.object(desktop, "run") as send, patch.object(screen, "review_prompt") as review:
            for phrase in ("在这个红色做机这个对号框里面你说继续", "在未知标题对话框里说继续",
                           "在这个对话框里面你说继续", "在红色座机这个对话框里说",
                           "请把这句话发到不存在的对话框里面"):
                with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                    dictation.route_prompt(phrase, self.default.cwd, Path("/tmp/test.sock"), self.default)
            send.assert_not_called()
            review.assert_not_called()
        for phrase in ("在深圳明天会下雨吗", "计算一加十五", "帮我设计一个登录对话框"):
            self.assertEqual(resolve(phrase, [phone]), (None, phrase))

    def test_review_of_previous_utterance_cannot_fallback(self):
        with patch.object(dictation, "binding", return_value=self.default), \
                patch.object(desktop, "titles", return_value=[]), \
                patch.object(desktop, "run") as send:
            with self.assertRaises(ValueError):
                dictation.route_prompt("普通消息", self.default.cwd, Path("/tmp/test.sock"),
                                      self.default, required_destination=self.other)
            send.assert_not_called()

    def test_manual_pickup_single_use_and_clear(self):
        with TemporaryDirectory(dir="/tmp") as tmp, ThreadPoolExecutor(1) as pool:
            path = Path(tmp)/"events.sock"
            pick = path.with_suffix(".pick.sock")
            with patch.object(screen, "DEFAULT_SOCKET", path), patch.object(screen, "UI_SOCKET", Path(tmp)/"ui.sock"), \
                 patch.object(screen, "binding", return_value=self.default), patch.object(screen, "locked", return_value=True), \
                 patch.object(desktop, "titles", return_value=[self.other]), patch.object(screen, "console_status", return_value={"bench": None}), \
                 patch.object(dictation, "device_status", return_value={"hold":True}), \
                 patch.object(dictation.subprocess, "run", return_value=Mock(returncode=0)):
                desk = screen.Desk()
                try:
                    for mode in ("chosen", "clear", "automatic"):
                        job = pool.submit(dictation.capture_bench, Path(tmp)/"dummy", path, "fake", allow_selection=True)
                        for _ in range(100):
                            if desk.pickup() and desk.info.get("phase") == "ready":
                                break
                            time.sleep(.01)
                        self.assertTrue(pick.is_socket())
                        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as button:
                            if mode != "chosen":
                                with self.assertRaises(ValueError):
                                    desk.choose(token)
                            if mode != "automatic":
                                token = desk.list_targets()[0]["token"]
                                with self.assertRaises(ValueError):
                                    desk.choose(self.other.target.id)
                                desk.choose(token)
                                self.assertEqual(desk.snapshot()["desk"]["nextTitle"], self.other.title)
                            if mode == "clear":
                                desk.choose("")
                                self.assertNotIn("nextTitle", desk.snapshot()["desk"])
                            button.connect(str(path.with_suffix(".dictate.sock")))
                            self.assertEqual(job.result(timeout=2), self.other.key if mode=="chosen" else None)
                        self.assertFalse(pick.exists())
                finally:
                    desk.close()

    def test_manual_choice_takes_priority_and_rechecks_id_title_and_cwd(self):
        raw = "红色座机，继续"
        other = Destination("红色座机", self.default)
        path = Path("/tmp/test.sock")
        with patch.object(dictation, "binding", return_value=self.default), \
             patch.object(screen, "review_prompt", return_value="改过的正文") as review, \
             patch.object(desktop, "run", return_value=0) as send, patch.object(desktop, "titles") as titles:
            titles.return_value = [self.other, other]
            dictation.route_prompt(raw, Path("/tmp"), path, self.default, selected=self.other.key)
            review.assert_called_once_with(path, self.other, raw)
            send.assert_called_once_with("改过的正文", self.other.target, path)
            send.reset_mock()
            for changed in [[], [Destination(self.other.title, self.default)], [Destination("改名", self.other.target)],
                            [Destination(self.other.title, VoiceThread(self.other.target.id, Path("/")))]]:
                titles.side_effect = [[self.other], changed]
                with self.assertRaises(ValueError):
                    dictation.route_prompt(raw, Path("/tmp"), path, self.default, selected=self.other.key)
                send.assert_not_called()
            titles.side_effect = [[]]
            with self.assertRaises(ValueError):
                dictation.route_prompt(raw, Path("/tmp"), path, self.default, selected=self.other.key)
            send.assert_not_called()

    def test_only_visible_titled_conversations(self):
        row = dict(name=self.other.title, id=self.other.target.id, cwd="/tmp", source="vscode")
        for fields in (dict(ephemeral=True), dict(archived=True), dict(name=None, preview="小鸟项目"),
                       dict(canAcceptDirectInput=False), dict(source="subAgent"), dict(parentThreadId="other")):
            self.assertIsNone(destination(dict(row, **fields)))
        api = Mock(side_effect=[dict(data=[], nextCursor="second"),dict(data=[row], nextCursor=None)])
        with patch.object(desktop, "app_connection", return_value=nullcontext(api)):
            self.assertEqual(desktop.titles(self.default), [self.other])
        self.assertTrue(api.call_args.args[2]["currentAccountOnly"])
        self.assertFalse(api.call_args.args[2]["archived"])
        self.assertEqual(api.call_args.args[2]["cursor"], "second")

    def test_web_confirmation_binds_this_turn_only(self):
        with TemporaryDirectory(dir="/tmp") as folder, \
                patch.object(screen, "DEFAULT_SOCKET", Path(folder)/"events.sock"), \
                patch.object(screen, "UI_SOCKET", Path(folder)/"screen.sock"), \
                patch.object(screen, "console_status", return_value={"bench": None}), \
                patch.object(screen, "binding", return_value=self.default), \
                patch.object(dictation, "binding", return_value=self.default), \
                patch.object(desktop, "titles", return_value=[self.other]) as catalog, \
                patch.object(desktop, "run", return_value=0) as send, ThreadPoolExecutor(1) as pool:
            desk = screen.Desk()
            path = screen.DEFAULT_SOCKET
            try:
                for case in ("discard", "renamed", "send"):
                    catalog.return_value = [self.other]
                    screen.show(path, "record")
                    job = pool.submit(dictation.route_prompt, "发给小鸟项目，整理进度", Path("/tmp"), path, self.default)
                    for _ in range(100):
                        state = desk.snapshot()["desk"]
                        if state.get("reviewId"):
                            break
                        time.sleep(.01)
                    token = state["reviewId"]
                    self.assertEqual(state["threadId"], self.other.target.id)
                    self.assertEqual(state["destinationTitle"], self.other.title)
                    self.assertEqual(state["prompt"], "整理进度")
                    send.assert_not_called()
                    with self.assertRaises(ValueError):
                        desk.act("send", "stale")
                    if case == "renamed":
                        catalog.return_value = [Destination("同名替代", self.other.target)]
                    if case == "send":
                        for draft in ("", "   ", "\x00", "字" * 2001):
                            with self.assertRaises(ValueError):
                                desk.act("send", token, draft)
                        self.assertEqual(desk.snapshot()["desk"]["reviewId"], token)
                        # Even an edited sentence starting with a new title stays
                        # in the originally reviewed thread. Exercise > 2 KiB too.
                        edited = "发给其他对话，" + "检查" * 450
                        desk.act("send", token, edited)
                    else:
                        desk.act("discard" if case == "discard" else "send", token)
                    with self.assertRaises(ValueError):
                        desk.act("send", token)
                    if case == "send":
                        self.assertEqual(job.result(timeout=2), 0)
                    else:
                        with self.assertRaises(ValueError):
                            job.result(timeout=2)
                send.assert_called_once_with(edited, self.other.target, path)
                screen.show(path, "record")
                dictation.route_prompt("七加五", Path("/tmp"), path, self.default)
                send.assert_called_with("七加五", self.default, path)
                for _ in range(50):
                    if desk.snapshot()["desk"]["threadId"] == self.default.id:
                        break
                    time.sleep(.01)
                self.assertNotIn("destinationId", desk.snapshot()["desk"])
            finally:
                desk.close()
