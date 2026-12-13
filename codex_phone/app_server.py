"""Interactive, locally authorized Codex App Server client."""
import json
import subprocess
import sys
import uuid

from .events import Event, spoken_text

APPROVALS = {
    "item/commandExecution/requestApproval": "终端命令",
    "item/fileChange/requestApproval": "文件修改",
}
ACTIVITY = {"item/started", "item/completed", "item/agentMessage/delta"}


class SessionEvents:
    def __init__(self, publish, source, label="", callback=False, *, b1_notice=False):
        self.publish = publish
        self.source = source
        self.label = spoken_text(label, limit=18)
        self.callback = callback
        self.b1_notice = b1_notice
        self.requests = {}
        self.turns = set()
        self.replies = {}

    def handle(self, message):
        method = message.get("method")
        params = message.get("params") or {}
        turn = str(params.get("turnId") or (params.get("turn") or {}).get("id") or "")
        if method in APPROVALS and "id" in message:
            request = str(message["id"])
            self.requests[request] = turn
            task = f"「{self.label}」" if self.label else "当前任务"
            self.publish(Event("request", self.source, turn, request,
                               f"Codex 的{task}有一项{APPROVALS[method]}等你确认，请查看电脑。"))
        elif method == "serverRequest/resolved":
            request = str(params.get("requestId"))
            if request in self.requests:
                self.publish(Event("resolved", self.source, self.requests.pop(request), request, ""))
        elif method == "turn/started":
            self.turns.add(turn)
            self.publish(Event("started", self.source, turn, "", ""))
        elif method == "turn/completed":
            status = (params.get("turn") or {}).get("status")
            if status in {"completed", "failed", "interrupted"}:
                summary = ""
                reply = self.replies.pop(turn, "")
                if self.callback and turn in self.turns and status == "completed":
                    task = self.label or "任务"
                    prefix = f"「{task}」已完成。"
                    summary = prefix + (reply or "请在电脑上查看结果。")
                self.publish(Event(status, self.source, turn, "", summary))
                if self.b1_notice and reply and status == "completed" and turn in self.turns:
                    self.publish(Event("b1_done", self.source, turn, "", ""))
                elif summary:
                    self.publish(Event("callback", self.source, turn, "done", summary))
                self.turns.discard(turn)
                self.requests = {key: value for key, value in self.requests.items() if value != turn}
        elif method in ACTIVITY and turn:
            if (self.callback or self.b1_notice) and method == "item/completed" and turn in self.turns:
                item = params.get("item") or {}
                if item.get("type") == "agentMessage" and item.get("phase") in (None, "final_answer"):
                    reply = spoken_text(item.get("text") or "", limit=35)
                    # Speak complete short answers, keeping code and long replies at the terminal.
                    if self.b1_notice:
                        reply = bool((item.get("text") or "").strip())
                    elif len(reply) > 34 or any(mark in reply for mark in ("`", "://", "](")):
                        reply = ""
                    self.replies[turn] = reply
            self.publish(Event("activity", self.source, turn, "", ""))

    def close(self):
        if self.turns or self.requests:
            self.publish(Event("reset", self.source, "", "", ""))


def run(prompt, cwd, path, executable="codex", sandbox="workspace-write", auto_decline=False,
        label="", model=None, callback=False, on_answer=None,
        on_accepted=None, on_error=None, b1_notice=False):
    """Clear events when the process exits, and always keep authorization at the terminal."""
    def publish(event):
        try:
            event.send(path)
        except OSError:
            # The native terminal remains available if the hardware service stops.
            pass

    events = SessionEvents(publish, uuid.uuid4().hex, label, callback, b1_notice=b1_notice)
    proc = subprocess.Popen([executable, "app-server", "--listen", "stdio://"], cwd=cwd,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)

    def send(message):
        proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def rpc(ident, method, params):
        send(dict(id=ident, method=method, params=params))

    def decide(method, params):
        raw = params.get("command") or params.get("reason") or "请查看变更请求"
        print(f"\nCodex 请求批准 {APPROVALS[method]}\n{raw}", file=sys.stderr)
        offered = params.get("availableDecisions")
        answer = ""
        if not auto_decline:
            try:
                with open("/dev/tty") as tty:
                    print("输入 yes 批准本次操作，或按回车拒绝。", file=sys.stderr, flush=True)
                    answer = tty.readline().strip()
            except OSError:
                pass
        decision = "accept" if answer == "yes" and (offered is None or "accept" in offered) else "decline"
        return decision if offered is None or decision in offered else "cancel"

    output_status = 1
    thread = turn = None
    accepted = False
    failure = "Codex 连接中断。请先检查对话记录，避免重复提交。"
    try:
        rpc(0, "initialize", {"clientInfo":{"name":"codex-red-phone", "version":"0.1.0"}})
        for raw in proc.stdout:
            message = json.loads(raw)
            if "method" not in message and message.get("error"):
                if message.get("id") == 2:
                    failure = "Codex 未接收这轮输入，请检查对话状态。"
                print(message["error"].get("message", "App Server error"), file=sys.stderr)
                break
            if "method" not in message and message.get("id") == 0:
                send({"method": "initialized", "params": {}})
                thread_params = {"cwd": str(cwd), "sandbox": sandbox, "approvalPolicy": "on-request"}
                if model:
                    thread_params["model"] = model
                rpc(1, "thread/start", thread_params)
                continue
            if "method" not in message and message.get("id") == 1:
                if thread is not None:
                    continue
                thread = message["result"]["thread"]["id"]
                rpc(2,"turn/start",{"threadId":thread,"input":[{"type":"text","text":prompt}]})
                continue
            if "method" not in message and message.get("id") == 2:
                turn = message["result"]["turn"]["id"]
                if not accepted and on_accepted:
                    on_accepted()
                accepted = True
                continue
            method = message.get("method")
            params = message.get("params") or {}
            if params.get("threadId") and params["threadId"] != thread:
                continue
            item_turn = params.get("turnId") or (params.get("turn") or {}).get("id")
            if item_turn and turn and item_turn != turn:
                continue
            if method == "turn/started" and thread and item_turn:
                turn = item_turn
                if not accepted and on_accepted:
                    on_accepted()
                accepted = True
            if method == "turn/completed" and (not turn or item_turn != turn):
                continue
            events.handle(message)
            if on_answer and method == "item/completed":
                item = params.get("item") or {}
                if item.get("type") == "agentMessage" and item.get("phase") in (None, "final_answer"):
                    on_answer(item.get("text") or "")
            if method in APPROVALS and "id" in message:
                send({"id":message["id"], "result":{"decision":decide(method,params)}})
            elif method and "id" in message:
                send({"id":message["id"], "error":{"code":-32601,"message":"请使用 Codex 原生客户端处理该请求"}})
            elif method == "item/agentMessage/delta":
                print(params.get("delta",""), end="", flush=True)
            elif method == "turn/completed":
                print()
                status = params["turn"]["status"]
                output_status = 0 if status == "completed" else 1
                if status == "interrupted":
                    failure = "这轮 Codex 任务已中断，未生成完整回复。可打开对话查看。"
                elif status == "failed":
                    failure = "Codex 处理失败，请打开对话查看详情。"
                break
    finally:
        events.close()
        proc.stdin.close()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    if output_status and on_error:
        on_error(failure)
    return output_status
