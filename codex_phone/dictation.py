"""Foreground voice tasks, each started by one physical pickup."""
from array import array
import fcntl
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
from tempfile import TemporaryDirectory
import time
import wave

from . import app_server
from .events import DEFAULT_SOCKET, spoken_text
from .voice_thread import binding
from .status import read_status
from .screen import show, control


ROOT = Path(__file__).resolve().parent.parent
MICROPHONE = ROOT / "build/bench-microphone"


def device_status(path, handset):
    state = read_status(path.with_suffix(".status.json"))
    if not state or state.get("connection") != "ready" or not path.is_socket():
        raise OSError("请先启动原装座机服务。" if handset else "请先连接双板并启动台架服务。")
    if handset and state.get("registration") != "online":
        raise OSError("请先将话机注册到分机 601。")
    return state


def idle(state):
    return (state["call"] == "idle" and state["voice"] == "idle" and not state["pending"]
            and not state.get("callbacks") and not state.get("ending")
            and not state.get("completionPending") and state.get("playback") not in ("ring_wait", "ringing", "speech_wait", "playing"))


def release_status_only(state, path, handset):
    """Yield a standalone status pickup without touching a call or a recording."""
    if (not handset and state.get("statusOnly") and state["call"] == "off_hook"
            and state["voice"] == "idle" and not state["pending"] and not state.get("callbacks")):
        control("release", path)
        return True
    return False


def meter(path, output, stop):
    # Read only recent PCM, never start a second microphone.
    levels = []
    last = 0
    while not stop.wait(.15):
        try:
            with output.open("rb") as wav:
                size = wav.seek(0, 2)
                if size == last or size < 4096:
                    continue
                last = size
                wav.seek(-2048, 2)
                samples = array("h", wav.read(2048))
            peak = max(map(abs, samples), default=0)
            levels = (levels + [min(100, int((peak / 32768)**.5 * 120))])[-48:]
            show(path, "levels", " ".join(map(str, levels)))
        except OSError:
            continue


def capture_bench(output, path, recorder, *, repeat=False, allow_selection=False):
    # Each pickup owns a new stream. Only explicit submission writes "submit".
    # EOF alone cancels the recording.
    address = path.with_suffix(".dictate.sock")
    with address.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise OSError("另一个终端正在等待 B1。") from exc
        if address.is_socket():
            address.unlink()
        pick = path.with_suffix(".pick.sock")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener, \
                socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as choices:
            listener.bind(str(address))
            try:
                pick.unlink(missing_ok=True)
                if allow_selection:
                    choices.bind(str(pick))
                    pick.chmod(0o600)
                    choices.setblocking(False)
                address.chmod(0o600)
                listener.listen(1)
                show(path, "ready")
                listener.settimeout(1 if repeat else 90)
                if device_status(path, False).get("hold"):
                    print("按住蓝色 B1，听到提示音后对着 Mac 说话，松开提交。", flush=True)
                else:
                    print("轻点 B1，听到提示音后对着 Mac 说话。再次轻点提交，长按取消。", flush=True)
                while True:
                    try:
                        stream, _ = listener.accept()
                        break
                    except socket.timeout as exc:
                        if not repeat:
                            raise TimeoutError("等待 B1 超时。") from exc
                        device_status(path, False)
                with stream:
                    # This pickup owns the only capture. A third press while the
                    # recorder is finalizing must not connect to a stale listener.
                    address.unlink(missing_ok=True)
                    # Seal the target at pickup. No transcript or choice survives
                    # a cancellation or the next recording socket.
                    selected = None
                    if allow_selection:
                        pick.unlink(missing_ok=True)
                        while True:
                            try:
                                key = choices.recv(128).decode("ascii")
                                selected = None if key == "-" else key
                            except BlockingIOError:
                                break
                    print("请在一分钟内说完。", flush=True)
                    show(path, "record")
                    stop = threading.Event()
                    watcher = threading.Thread(target=meter, args=(path, output, stop), daemon=True)
                    watcher.start()
                    try:
                        result = subprocess.run([str(recorder), str(output), "--until-stop"],
                                                stdin=stream, stderr=subprocess.PIPE, timeout=65)
                    finally:
                        stop.set()
                        watcher.join(.3)
                    if result.returncode:
                        if "麦克风权限未开启".encode() in (result.stderr or b""):
                            raise OSError("请在 Mac 系统设置的「隐私与安全性 → 麦克风」允许录音，再开启连续模式。")
                        raise ValueError("录音已取消或未采集到声音。请确认 Mac 输入设备，听到提示音后再说话。")
                    return selected
            finally:
                pick.unlink(missing_ok=True)
                address.unlink(missing_ok=True)


def has_audio(path):
    """Ignore silent pickups before running speech recognition."""
    with wave.open(str(path), "rb") as source:
        rate = source.getframerate()
        if source.getnchannels() != 1 or source.getsampwidth() != 2 or rate not in (8000, 16000):
            raise ValueError("录音需要 8 或 16 kHz 的单声道 PCM。")
        # Require ten 20 ms frames above the noise floor, excluding brief clicks.
        active = 0
        while True:
            samples = array("h", source.readframes(rate // 50))
            if not samples:
                return False
            if sum(sample * sample for sample in samples) > len(samples) * 160 ** 2:
                active += 1
                if active == 10:
                    return True


def check_binding(expected):
    if expected and binding() != expected:
        raise ValueError("「B1 语音」绑定已改变，本轮未发送。请检查本机设置。")


def dictate_once(path, cwd, handset, *, repeat=False, expected=None):
    try:
        target = binding() if not handset and path == DEFAULT_SOCKET and cwd.resolve() == ROOT else None
    except ValueError as exc:
        raise OSError(str(exc)) from exc
    if expected and target != expected:
        raise OSError("「B1 语音」绑定已改变，已停止录音入口。请检查本机设置。")
    if target:
        cwd = target.cwd
    if not cwd.is_dir() or not shutil.which("codex"):
        raise OSError("请检查工作目录和 Codex CLI。")
    state = device_status(path, handset)
    while not idle(state):
        if not release_status_only(state, path, handset) and not repeat:
            raise OSError("有待审批的请求，请在电脑处理。" if state["pending"] else "设备正在通话，请先挂机。")
        show(path, "waiting")
        time.sleep(.25)
        state = device_status(path, handset)
    transcriber = ROOT / "codex_phone" / ("sip-transcriber" if handset else "local-transcriber")
    recorder = MICROPHONE / "dictation-recorder"
    if not os.access(transcriber, os.X_OK) or (not handset and not os.access(recorder, os.X_OK)):
        raise OSError("缺少本地转写或录音程序。")
    if target:
        print("已连接桌面「B1 语音」，使用该对话的权限。", flush=True)
    else:
        print(f"本次语音会在本机转为文字，挂机后交给 Codex 处理。只读工作目录为 {cwd}", flush=True)
    try:
        with TemporaryDirectory(prefix="codex-dictation-") as folder:
            audio = Path(folder) / "task.wav"
            if handset:
                from .handset import capture_handset
                capture_handset(audio, path.parent / "asterisk", 90, wait_for_pickup=repeat)
            else:
                selected = capture_bench(audio, path, recorder, repeat=repeat, allow_selection=bool(target))
            if not has_audio(audio):
                raise ValueError("录音太短或声音太小，已取消提交。")
            show(path, "recognize")
            print("正在本机转写。", flush=True)
            result = subprocess.run([str(transcriber), str(audio)], text=True, check=True,
                                    capture_output=True, timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise OSError("录音或转写超时，已取消提交。") from exc
    except (subprocess.CalledProcessError, wave.Error, EOFError) as exc:
        raise OSError("录音或转写失败，已取消提交。") from exc
    prompt = spoken_text(result.stdout, limit=2000)
    if not any(char.isalnum() for char in prompt):
        raise ValueError("没有识别到任务，已取消提交。")
    print(f"本次口述任务为「{prompt}」", flush=True)
    if handset:
        return submit_prompt(prompt, cwd, path, handset=True)
    return route_prompt(prompt, cwd, path, target, selected=selected)


def route_prompt(prompt, cwd, path, target, *, required_destination=None, selected=None):
    check_binding(target)
    if target:
        from . import desktop
        from .addressing import resolve
        def match_target():
            choices = desktop.titles(target)
            if not selected:
                return resolve(prompt, choices)
            # A manual choice outranks any title-like words inside the task.
            # Always show the whole transcript for review, never silently reroute.
            chosen = [item for item in choices if item.key == selected and item.selectable()]
            if len(chosen) != 1:
                raise ValueError("手选对话已变更或不可用，本轮未发送。请重新选择。")
            return chosen[0], prompt

        show(path, "matching")
        try:
            choice, message = match_target()
        except ValueError:
            show(path, "prompt", prompt)
            raise
        if required_destination and choice != required_destination:
            raise ValueError("本次复核的目标已改变，本轮未发送。")
        if choice:
            from .screen import review_prompt
            show(path, "prompt", message)
            print("在网页确认本轮的目标对话和正文后发送。", flush=True)
            if not choice.target.cwd.is_dir():
                raise ValueError("目标对话的本地项目目录不存在，本轮未发送。")
            confirmed = review_prompt(path, choice, message)
            check_binding(target)
            if match_target() != (choice, message):
                raise ValueError("对话标题或目录已改变，本轮未发送。请重新点名。")
            check_binding(target)
            show(path, "sending")
            return desktop.run(confirmed, choice.target, path)
    if required_destination or selected:
        raise ValueError("没有匹配到原目标，本轮未发送。")
    show(path, "prompt", prompt)
    check_binding(target)
    return submit_prompt(prompt, cwd, path, target)


def submit_prompt(prompt, cwd, path, target=None, *, handset=False):
    if target:
        from . import desktop
        if not target.automatic:
            from .screen import review_prompt
            print("请在 http://127.0.0.1:8093/ 核对转写，再点击发送。", flush=True)
            review_prompt(path)
        show(path, "sending")
        return desktop.run(prompt, target, path)
    try:
        return app_server.run(prompt, cwd, path, sandbox="read-only", label="语音任务", callback=handset, b1_notice=not handset,
                              on_accepted=lambda: show(path, "accepted"),
                              on_error=lambda text: show(path, "error", text),
                              on_answer=lambda text: show(path, "answer", text))
    except (OSError, subprocess.TimeoutExpired) as exc:
        show(path, "error", "Codex 连接中断，请检查对话记录，避免重复提交。")
        print(f"Codex 连接中断 ({type(exc).__name__})", flush=True)
        return 1


def dictate_session(path, cwd, handset, repeat=False):
    device_status(path, handset)
    expected = binding() if not handset and path == DEFAULT_SOCKET and cwd.resolve() == ROOT else None
    # Keep both launchers exclusive through transcription, processing and callback.
    with path.with_suffix(".voice.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise OSError("本设备已经有一个语音任务窗口。") from exc
        if repeat:
            print("连续模式已打开。每次按键或摘机才会录音，按 Ctrl+C 退出。", flush=True)
        while True:
            try:
                result = dictate_once(path, cwd, handset, repeat=repeat, expected=expected)
            except ValueError as exc:
                if handset or not repeat:
                    raise
                show(path, "error", str(exc))
                print(str(exc), flush=True)
                continue
            if not repeat or (result and handset):
                return result
            message = "请等回拨，接听后挂断。" if handset else "等待 J402 短铃和完成提示，无需接听。"
            print("本轮中断，正在恢复待机。" if result else message, flush=True)
            # A snapshot from before Codex submitted the callback can still say idle.
            after = time.time()
            while True:
                state = device_status(path, handset)
                if state["updated"] > after:
                    if idle(state):
                        break
                    # A tap after speech can beat creation of the next recording socket.
                    release_status_only(state, path, handset)
                time.sleep(0.15)
            print("可以开始下一条任务了。", flush=True)
