"""Deliver a B1 utterance once via Codex's queue and read only its own answer."""
from contextlib import contextmanager
import json
from queue import Empty, Queue
import subprocess
import threading
import time

from .addressing import destination
from .events import Event
from .screen import show


class DeliveryError(Exception):
    pass


@contextmanager
def app_connection(cwd):
    """Observe the persisted desktop thread, never compete with its active writer."""
    proc = subprocess.Popen(["codex", "app-server", "--listen", "stdio://"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, cwd=cwd)
    replies = Queue()

    def read():
        try:
            for line in proc.stdout:
                message = json.loads(line)
                if "id" in message and "method" not in message:
                    replies.put(message)
        finally:
            replies.put(None)

    def send(value):
        proc.stdin.write(json.dumps(value) + "\n")
        proc.stdin.flush()

    def request(ident, method, params):
        send({"id":ident, "method":method, "params":params})
        response = replies.get(timeout=8)
        if not response or response.get("id") != ident or "error" in response:
            raise DeliveryError("暂时无法读取本轮目标对话。请先核对桌面对话，避免重复提交。")
        return response["result"]

    worker = threading.Thread(target=read, daemon=True)
    worker.start()
    try:
        request(0, "initialize", {"clientInfo":{"name":"codex-red-phone","version":"0.2.0"}})
        send({"method":"initialized", "params":{}})
        yield request
    finally:
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        worker.join(timeout=1)
        proc.stdout.close()


def titles(default):
    """Only collect identifiers, display names and working directories in memory."""
    try:
        with app_connection(default.cwd) as request:
            results = []
            cursor = None
            for page in range(40):
                result = request(page + 1, "thread/list", {
                    "currentAccountOnly": True, "archived": False, "limit": 100,
                    "cursor": cursor,
                })
                for row in result["data"]:
                    candidate = destination(row)
                    if candidate:
                        results.append(candidate)
                cursor = result.get("nextCursor")
                if not cursor:
                    return results
    except (DeliveryError, OSError, Empty, KeyError, ValueError, TypeError, subprocess.TimeoutExpired) as exc:
        raise ValueError("未能读取本机对话标题，本轮未发送。请检查 Codex 登录状态。") from exc
    raise ValueError("对话列表不完整，本轮未发送。")


@contextmanager
def history(target):
    with app_connection(target.cwd) as request:
        info = request(1, "thread/read", {"threadId":target.id})["thread"]
        if info["id"] != target.id or info.get("cwd") != str(target.cwd):
            raise DeliveryError("目标对话或目录不匹配，本次没有提交。")
        if info.get("canAcceptDirectInput") is False:
            raise DeliveryError("目标对话目前不能接收消息，本次没有发送。")
        def recent():
            return request(2, "thread/turns/list", {"threadId":target.id,
                           "itemsView":"summary", "sortDirection":"desc", "limit":6})["data"]
        yield recent


def enqueue(target, prompt):
    result = subprocess.run(["codex", "queue", "--thread", target.id, "--message", prompt],
                            cwd=target.cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
    if result.returncode:
        raise DeliveryError("Codex 未确认入队。请先检查本轮目标对话，本机不会重发。")
    # Wakes a dormant desktop thread. Never pass the utterance in a URL.
    try:
        subprocess.run(["/usr/bin/open", "-g", "codex://threads/" + target.id],
                       timeout=4, capture_output=True)
    except (OSError, subprocess.TimeoutExpired):
        pass  # The app may already have consumed the queued message.


def match(turns, previous, prompt):
    for turn in turns:
        if turn["id"] in previous:
            break
        for item in turn.get("items", []):
            if item.get("type") == "userMessage":
                text = "".join(c.get("text", "") for c in item["content"] if c.get("type") == "text")
                if text.strip() == prompt.strip():
                    return turn
    return None


def completed_details(turn, target):
    """Summary views omit all tool calls. Read the completed turn once by ID."""
    if turn["status"] != "completed" or turn.get("completedAt") is None:
        raise DeliveryError("任务尚未成功结束，请打开本轮目标对话查看。")
    if turn.get("itemsView") != "summary":
        return turn
    cursor = None
    with app_connection(target.cwd) as request:
        for page in range(6):
            result = request(page+1, "thread/turns/list", {
                "threadId":target.id, "sortDirection":"desc", "itemsView":"full",
                "cursor":cursor, "limit":1})
            for item in result["data"]:
                if item["id"] == turn["id"]:
                    if (item.get("itemsView") != "full" or item.get("status") != "completed"
                            or item.get("completedAt") is None
                            or item.get("rootTurnId") != turn.get("rootTurnId")):
                        raise DeliveryError("尚未核实本轮的完整结果，请在目标对话查看。")
                    return item
            cursor = result.get("nextCursor")
            if not cursor:
                break
    raise DeliveryError("未能核实本轮的转交记录，请在对话中查看结果。")


def forwarded_to(turn):
    # Never infer a transfer from “已通知” or other free-form assistant text.
    calls = [i for i in turn["items"] if i.get("type") == "mcpToolCall"
             and i.get("tool") == "send_message_to_thread"]
    if not calls:
        return None
    if len(calls) != 1:
        raise DeliveryError("本轮有多次转交，无法唯一确认结果。请在 Codex 中查看。")
    call = calls[0]
    args = call.get("arguments") or {}
    result = call.get("result") or {}
    if (call.get("server") != "codex_app" or call.get("status") != "completed"
            or call.get("error") or args.get("hostId") not in (None, "local")
            or result.get("isError") or not args.get("threadId")):
        raise DeliveryError("本轮转交未确认成功，请在 Codex 中查看。")
    ack = result.get("structuredContent")
    if not ack:
        for part in result.get("content", []):
            if part.get("type") == "text":
                try:
                    ack = json.loads(part.get("text", ""))
                except ValueError:
                    continue
                if isinstance(ack, dict) and "threadId" in ack:
                    break
    if not isinstance(ack, dict) or ack.get("threadId") != args["threadId"]:
        raise DeliveryError("转交回执与目标不一致，未确认完成。")
    return args["threadId"]


def await_delegated(target, root, deadline):
    # Delegated inputs can be absent from userMessage. The root turn is the
    # causal link, even when the target has simultaneous unrelated replies.
    matched_id = None
    with history(target) as recent:
        while time.monotonic() < deadline:
            matches = [t for t in recent() if t.get("rootTurnId") == root and t["id"] != root]
            if len(matches) > 1 or (matched_id and matches and matches[0]["id"] != matched_id):
                raise DeliveryError("目标对话里有多个关联轮次，请打开目标对话核对。")
            if matches:
                current = matches[0]
                matched_id = current["id"]
                # Active desktop turns may appear interrupted until persisted.
                if current.get("completedAt") is not None and current["status"] in {
                        "failed", "interrupted", "completed"}:
                    return current
            time.sleep(2)
    raise DeliveryError("已转交，但还没有确认目标任务完成。请查看目标对话，勿重复提交。")


def deliver(turn, target, path):
    root = turn.get("rootTurnId") or turn["id"]
    visited = {target.id}
    deadline = time.monotonic() + 900
    while True:
        turn = completed_details(turn, target)
        forwarded = forwarded_to(turn)
        if not forwarded:
            break
        if forwarded in visited:
            raise DeliveryError("检测到对话循环转交，未确认完成。")
        offered = [d for d in titles(target) if d.target.id == forwarded and d.selectable()]
        if len(offered) != 1:
            raise DeliveryError("无法核实转交目标，请在 Codex 中查看进度。")
        choice = offered[0]
        target = choice.target
        visited.add(target.id)
        show(path, "delegated", json.dumps([target.id, choice.title, target.cwd.name[:32]],
                                            ensure_ascii=False, separators=(",", ":")))
        turn = await_delegated(target, root, deadline)
    answer = next((item.get("text", "").strip() for item in reversed(turn["items"])
                   if item["type"] == "agentMessage" and item.get("phase") in (None, "final_answer")), "")
    if not answer:
        raise DeliveryError("本轮没有可读的最终回复，请打开本轮目标对话查看。")
    show(path, "answer", answer)
    # Keep the actual answer on screen, never put it on the hands-free speaker.
    Event("b1_done", target.id, turn["id"], "", "").send(path)


def run(prompt, target, path):
    try:
        with history(target) as recent:
            previous = {turn["id"] for turn in recent()}
            enqueue(target, prompt)
            show(path, "queued")
            started = time.monotonic()
            turn_id = None
            while time.monotonic() - started < 900:
                turns = recent()
                if turn_id:
                    turn = next((t for t in turns if t["id"] == turn_id), None)
                else:
                    turn = match(turns, previous, prompt)
                    if turn:
                        turn_id = turn["id"]
                        show(path, "accepted")
                # The read-only history server can show the desktop writer's active
                # turn as interrupted until the writer persists its completion.
                if turn and turn.get("completedAt") is not None and turn["status"] in {
                        "completed", "interrupted", "failed"}:
                    deliver(turn, target, path)
                    return 0
                if not turn_id and time.monotonic() - started > 60:
                    break
                time.sleep(.75 if time.monotonic() - started < 20 else 2)
            raise DeliveryError("仍未收到本轮结果，任务可能还在排队或执行。请打开本轮目标对话查看，先别重复提交。")
    except DeliveryError as exc:
        show(path, "error", str(exc))
    except (OSError, Empty, KeyError, TypeError, ValueError, subprocess.TimeoutExpired):
        show(path, "error", "与桌面 Codex 的连接异常。请先检查本轮目标对话，本机不会重发。")
    return 1

