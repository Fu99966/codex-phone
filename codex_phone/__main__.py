import argparse
import json
import os
from pathlib import Path
import signal

from .controller import DEFAULT_STALL_SECONDS
from .events import DEFAULT_SOCKET, Event


def main():
    parser = argparse.ArgumentParser(description="Codex red phone")
    parser.add_argument("--socket", type=Path, default=DEFAULT_SOCKET)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the desk phone service")
    serve.add_argument("--serial", help="serial device path or stlink for one ST-LINK/V2-1")
    serve.add_argument("--ari-url")
    serve.add_argument("--ari-endpoint", default="PJSIP/601")
    serve.add_argument("--sounds-dir", type=Path)
    serve.add_argument("--voice", default="Tingting")
    serve.add_argument("--stall-seconds", type=int, default=DEFAULT_STALL_SECONDS,
                       help="show a quiet progress reminder after %(default)s by default, 0 disables it")
    serve.add_argument("--recorder", type=Path, help="optional bench microphone executable")
    serve.add_argument("--transcriber", type=Path, help="optional local WAV-to-text executable")
    app = commands.add_parser("run", help="run an interactive Codex App Server turn")
    app.add_argument("prompt")
    app.add_argument("--cwd", type=Path, default=Path.cwd())
    app.add_argument("--sandbox", choices=["read-only","workspace-write"], default="workspace-write")
    app.add_argument("--label", default="", help="short task name to speak")
    app.add_argument("--model", help="optional Codex model for this turn")
    app.add_argument("--callback", action="store_true", help="ring once when the task completes")
    app.add_argument("--auto-decline", action="store_true", help="deny all approval prompts during a controlled test")
    dictate = commands.add_parser("dictate", help="dictate one read-only task and ring back on completion")
    dictate.add_argument("--handset", action="store_true", help="use the analog handset on extension 601")
    dictate.add_argument("--repeat", action="store_true", help="wait for another pickup after each callback")
    dictate.add_argument("--cwd", type=Path, default=Path.cwd())
    demo = commands.add_parser("demo", help="send a simulated local event")
    demo.add_argument("kind", choices=["request", "resolved", "completed", "notice", "callback"])
    demo.add_argument("--id", default="demo-1")
    demo.add_argument("--text", default="")
    commands.add_parser("hooks", help="print a project-specific Codex hooks.json")
    args = parser.parse_args()
    if args.command == "serve":
        from .daemon import run
        if args.stall_seconds < 0:
            parser.error("--stall-seconds must be zero or greater")
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        if args.serial and not args.ari_url:
            from .bench import BenchEndpoint
            if bool(args.recorder) != bool(args.transcriber):
                parser.error("bench voice queries require --recorder and --transcriber together")
            if any(not (path.is_file() and os.access(path, os.X_OK))
                   for path in (args.recorder, args.transcriber) if path):
                parser.error("the recorder and transcriber must be executable files")
            endpoint = BenchEndpoint(args.serial, lambda s: print(s, flush=True),
                                     dictation_path=args.socket.with_suffix(".dictate.sock"),
                                     recorder=args.recorder.resolve() if args.recorder else None,
                                     transcriber=args.transcriber.resolve() if args.transcriber else None)
        elif args.ari_url and args.sounds_dir and not args.serial:
            if args.recorder:
                parser.error("--recorder is only used with --serial")
            from .sip import SipEndpoint
            endpoint = SipEndpoint(args.ari_url, args.ari_endpoint, args.sounds_dir, args.voice,
                                   transcriber=args.transcriber.resolve() if args.transcriber else None)
        else:
            parser.error("choose --serial or --ari-url with --sounds-dir")
        run(endpoint, args.socket, mode="bench" if args.serial else "sip", stall_seconds=args.stall_seconds)
    elif args.command == "run":
        from .app_server import run
        return run(args.prompt, args.cwd.resolve(), args.socket, sandbox=args.sandbox,
                   auto_decline=args.auto_decline, label=args.label, model=args.model,
                   callback=args.callback)
    elif args.command == "dictate":
        from .dictation import dictate_session
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        signal.signal(signal.SIGHUP, signal.default_int_handler)
        path = args.socket
        if args.handset and path == DEFAULT_SOCKET:
            path = path.with_name("analog.sock")
        if path == DEFAULT_SOCKET and path.is_socket():
            from .screen import locked
            if locked():
                print("已有语音任务窗口运行，请直接打开 http://127.0.0.1:8093/ 查看状态。")
                return 0
        try:
            return dictate_session(path, args.cwd.resolve(), args.handset, args.repeat)
        except KeyboardInterrupt:
            print("已停止语音任务。")
            return 130
        except (OSError, ValueError) as exc:
            from .screen import show
            show(path, "error", str(exc))
            print(str(exc))
            return 1
    elif args.command == "hooks":
        from .hook import config
        print(json.dumps(config(args.socket), ensure_ascii=False, indent=2))
    else:
        defaults = {"request": "这是一通台架测试。Codex 有一项操作等待确认。",
                    "callback": "这是一通演示来电。再按一次蓝色按钮就能挂机。"}
        summary = args.text or defaults.get(args.kind, "")
        Event(args.kind, "demo", args.id, args.id, summary).send(args.socket)


if __name__ == "__main__":
    raise SystemExit(main())
