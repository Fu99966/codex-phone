"""Local binding for the B1 launcher. No transcripts or credentials in the binding."""
from dataclasses import dataclass
import json
from pathlib import Path
from uuid import UUID

from .events import DEFAULT_SOCKET

BINDING = DEFAULT_SOCKET.parent / "b1-thread.json"


@dataclass(frozen=True)
class VoiceThread:
    id: str
    cwd: Path
    automatic: bool = False


def binding():
    try:
        data = json.loads(BINDING.read_text(encoding="utf-8"))
        ident = str(UUID(data["threadId"]))
        cwd = Path(data["cwd"])
        if ident != data["threadId"] or not cwd.is_absolute():
            raise ValueError
        return VoiceThread(ident, cwd, data.get("automatic") is True)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("B1 语音绑定无效，已停止提交，请检查本机对话配置。") from exc

