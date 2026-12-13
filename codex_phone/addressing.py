"""Resolve one local voice address. Never pick the most recent of several matches."""
from dataclasses import dataclass
from pathlib import Path
import hashlib
import re
import unicodedata
from uuid import UUID

from pypinyin import Style, lazy_pinyin

from .voice_thread import VoiceThread


@dataclass(frozen=True)
class Destination:
    title: str
    target: VoiceThread

    @property
    def key(self):
        # The page can select an offered row, never supply an arbitrary ID or path.
        data = "\0".join((self.target.id, self.title, str(self.target.cwd)))
        return hashlib.sha256(data.encode()).hexdigest()

    def selectable(self):
        return (self.target.cwd.is_absolute() and self.target.cwd.is_dir()
                and len(self.title) <= 100 and self.title.isprintable())


# A routing prefix is optional for an exact leading title. An explicit address
# must fail closed, even if Whisper omitted all the punctuation.
PREFIX = re.compile(
    r"^[\s，,。.…]*"
    r"(?:(?:嗯+|呃+|啊+|那个|請|请|帮我|幫我|我想|我要|我|麻烦你|把这条消息)[\s，,。.…]*){0,4}"
    r"(?:[发發]\s*(?:送\s*)?[给給到]|[转轉][给給]|指定(?:[对對][话話])?|切[换換]到)\s*"
)
SEPARATORS = " \t，,。.:：、！!？?；;"
QUOTES = {"「":"」", "【":"】", "《":"》", "“":"”", "‘":"’", '"':'"'}
PAUSE = re.compile("[，,：:；;]")
SPOKEN_B1 = re.compile(r"^[bB]\s*[一衣幺](?=\s*[语語])")
TRANSLATE = str.maketrans("語對話項發給鳥遊戲開進劃計", "语对话项发给鸟游戏开进划计")


def normalized(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold().translate(TRANSLATE)
                   if c.isalnum())


def destination(row):
    # Use the actual title, never the first message preview.
    title = row.get("name")
    if not isinstance(title, str) or not title.strip() or row.get("ephemeral") or row.get("archived"):
        return None
    if row.get("canAcceptDirectInput") is False or row.get("parentThreadId"):
        return None
    if row.get("source") not in ("cli", "vscode", "appServer"):
        return None
    return Destination(title.strip(), VoiceThread(str(UUID(row["id"])), Path(row["cwd"])))


# These substitutions are for reading the address only. Slice the task out of
# the unmodified transcript; pronunciation is never used to rewrite task text.
ADDRESS_CHARS = str.maketrans("這個裡裏說號會機紅幫請發對話給訊", "这个里里说号会机红帮请发对话给讯")
LEAD = re.compile(
    r"^[\s,，。.…]*(?:(?:嗯|呃|啊|那个|请|帮我|麻烦|我想|我要|我|你)[\s,，。.…]*){0,5}"
    r"(?:在|到|往|向|给|进入|切换到|打开|发送给|发送到|发给|发到|指定)\s*"
)
DIALOG = re.compile(
    r"(?:对[话号画化华]框|对话窗口|聊天窗口|聊天框|会话窗口|"
    r"(?:对话|聊天|会话)(?=\s*(?:里|内|中|发|说)))\s*(?:里面|里边|里|内|中)?"
)
LOCATION = re.compile(r"(?:里面|里边|里|中)(?=[，,：:\s]*(?:你|请|帮我)?(?:说|发消息|发一句|发送))")
ACTION = re.compile(r"^(?:(?:请|你|帮我|给我)\s*){0,3}(?:发一条消息|发个消息|发消息|发一句话|发一句|发送|说一句话|说一句|说|写入|输入)")


def dialog_parts(text):
    """Extract a spoken destination from a locative phrase, if present."""
    scan = text.translate(ADDRESS_CHARS)
    lead = LEAD.match(scan)
    marker = DIALOG.search(scan) or (LOCATION.search(scan) if lead else None)
    if not marker:
        return None
    before = scan[:marker.start()]
    # A task about building a dialog box is an ordinary task. A location
    # referring to an unknown conversation must never fall through to B1.
    if not lead and not (re.search(r"这个|那个|发到|发给|发送到|发送给", before)
                         or marker.group().endswith(("里面", "里边", "里", "中", "内"))):
        return None
    name = before[lead.end():] if lead else before
    name = re.sub(r"^(?:这个|那个)\s*", "", name.strip(SEPARATORS))
    name = re.sub(r"(?:的|这个|那个|这条|那条)$", "", name.strip(SEPARATORS))
    task = text[marker.end():].lstrip(SEPARATORS)
    verb = ACTION.match(task.translate(ADDRESS_CHARS))
    if verb:
        task = task[verb.end():].lstrip(SEPARATORS)
    return name.strip(SEPARATORS), task


def same_sound(first, second):
    if first == second:
        return True
    if len(first) != len(second) or len(first) < 2:
        return False
    # Tone-sensitive and syllable-by-syllable. No edit-distance guessing.
    def sounds(word):
        return lazy_pinyin(word, style=Style.TONE3, errors=lambda chars: list(chars))
    return sounds(first) == sounds(second)


# "指定聊天框为红色座机，…" names the destination before the task.
NAMED = re.compile(
    r"^(?:(?:我想|我要|我|请|帮我|麻烦你|把|这次|这条消息|嗯|呃)[\s,，。.…]*){0,5}"
    r"(?:(?:指定|选择|切换到|发给|发送给|发到|发送到|转到|在)\s*"
    r"(?:这个|那个)?(?:聊天框|对[话号画]框|聊天窗口|会话窗口|对话|会话)(?:为|是|叫|到)?"
    r"|(?:目标|指定的)?(?:聊天框|对[话号画]框|聊天窗口|目标对话)(?:为|是|叫))"
    r"[\s,，:：]*"
)


PROJECT = re.compile(
    r"^(?:(?:我想|我要|我|帮我|请|麻烦你|嗯|呃)[\s,，。.…]*){0,4}"
    r"(?P<verb>在|到|去|切换到|让|叫|发给|发到|发送到)\s*"
    r"(?P<title>[^，,。！？:：]{1,100}?)(?:的)?[\s,，]*(?P<explicit>这个|那个)?项目"
    r"(?:上面|里面|里边|上|里|中|内)?[\s,，:：]*"
    r"(?P<delegate>(?:让|叫)[它他她])?[\s,，:：]*"
)


def project_candidate(name, heard):
    """Only for a marked project, always subject to a separate user review."""
    if not (3 <= len(heard) <= len(name) <= len(heard) + 1):
        return False
    if not re.fullmatch(r"[\u4e00-\u9fff]+", name + heard):
        return False
    a = lazy_pinyin(name, style=Style.TONE3, neutral_tone_with_five=True)
    b = lazy_pinyin(heard, style=Style.TONE3, neutral_tone_with_five=True)
    if a[0] != b[0]:
        return False
    differences = [(x, y) for x, y in zip(a, b) if x != y]
    if not differences:
        return True
    if len(differences) != 1:
        return False
    x, y = differences[0]
    onset = r"^(?:zh|ch|sh|[bpmfdtnlgkhjqxrzcsyw])"
    left, right = re.match(onset, x), re.match(onset, y)
    return bool(left and right and left[0] == right[0] and x[-1] == y[-1])


def project_address(raw, choices):
    scan = raw.translate(ADDRESS_CHARS).translate(str.maketrans("項讓裡", "项让里"))
    match = PROJECT.match(scan)
    if not match:
        return None
    title = normalized(match["title"])
    if title in {"这个", "那个", "当前", "本"} and not match["delegate"]:
        return None
    # Leave ordinary “发给「标题」项目怎么运行” and literal 项目 titles
    # to the standard title parser. Its explicit quote boundary must win.
    if not match["explicit"] and not match["delegate"] and match["verb"] not in ("让", "叫"):
        return None
    task = raw[match.end():].lstrip(SEPARATORS)
    if not any(c.isalnum() for c in task):
        raise ValueError("请在项目名称后说出任务，本轮未发送。")
    # A literal title can itself end in 项目. Exact identities beat any suggestion.
    names = [title, title + "项目"]
    if not match["explicit"]:
        names.reverse()
    for name in names:
        found = [d for d in choices if same_sound(normalized(d.title), name)]
        if found:
            break
    if not found and match["explicit"]:
        found = [d for d in choices if project_candidate(normalized(d.title), title)]
    if len(found) != 1 or not found[0].selectable():
        raise ValueError("未能唯一确定项目对话，本轮未发送。请点「指定对话」手选。")
    return found[0], task


CONTINUE = re.compile(
    r"^(?:(?:麻烦你|帮我|请你|请|我要|我想)[\s,，]*){0,3}"
    r"(?P<ask>让|叫|通知)?(?P<title>[^，,。！？:：]{2,32}?)[\s,，:：]*"
    r"(?P<task>(?:继续|接着)(?:工作|任务|处理|推进|开发|优化|做|写|完成|修改|测试|[，。！？]|$))"
)


def continuation(raw, choices):
    scan = raw.translate(ADDRESS_CHARS).translate(str.maketrans("讓繼續接著務處進開發優測試", "让继续接着务处进开发优测试"))
    match = CONTINUE.match(scan)
    if not match:
        return None
    spoken = normalized(match["title"])
    exact = [d for d in choices if same_sound(normalized(d.title), spoken)]
    # Only suggest a damaged address with an explicit continuation command.
    # The trailing syllables must match with tones; this never auto-sends.
    if not exact and re.fullmatch(r"[\u4e00-\u9fff]{4,12}", spoken):
        for item in choices:
            name = normalized(item.title)
            if (len(name) == len(spoken) and re.fullmatch(r"[\u4e00-\u9fff]+", name)
                    and same_sound(name[2:], spoken[2:])):
                exact.append(item)
    if not exact and not match["ask"]:
        return None
    if len(exact) != 1 or not exact[0].selectable():
        raise ValueError("无法唯一确认要继续的对话，本轮未发送。请在网页手选。")
    return exact[0], raw[match.start("task"):]


def resolve(utterance, choices):
    raw = utterance.strip()
    project = project_address(raw, choices)
    if project:
        return project
    named = NAMED.match(raw.translate(ADDRESS_CHARS))
    dialog = None if named else dialog_parts(raw)
    prefix = named or PREFIX.match(raw)
    body = raw[prefix.end():].lstrip(SEPARATORS) if prefix else raw
    body = SPOKEN_B1.sub("B1", body)
    # A closing quote or an explicit pause separates the title from the task.
    # Do not let a longer title consume words on the other side of that boundary.
    close = QUOTES.get(body[:1])
    quoted, marker, rest = body[1:].partition(close) if close else ("", "", "")
    if dialog:
        body, rest = dialog
        marker = True
        body = SPOKEN_B1.sub("B1", body.strip("「」【】《》‘’“”\""))
    elif marker:
        body = SPOKEN_B1.sub("B1", quoted.strip())
    pause = None if marker else PAUSE.search(body)
    left = normalized(body[:pause.start()]) if pause else None
    # Keep an offset into the original string, including punctuation in the task.
    chars, ends = [], []
    for i, char in enumerate(body):
        part = normalized(char)
        chars.extend(part)
        ends.extend([i + 1] * len(part))
    spoken = "".join(chars)
    candidates = {}
    crossed_boundary = False
    for choice in choices:
        name = normalized(choice.title)
        if not name or not same_sound(name, spoken[:len(name)]):
            continue
        if marker and len(name) != len(spoken):
            crossed_boundary = True
            continue
        if pause and len(name) != len(left):
            # Commas inside a real title are allowed at the same position.
            title_head = PAUSE.split(choice.title, maxsplit=1)[0]
            if normalized(title_head) != left:
                crossed_boundary = True
                continue
        tail = body[ends[len(name)-1]:]
        # Skip a literal title suffix such as a closing bracket. Preserve
        # punctuation that belongs to the task, e.g. a leading minus sign.
        suffix = re.search(r"[^\w]*$", choice.title).group()
        if suffix and tail.startswith(suffix):
            tail = tail[len(suffix):]
        if marker:
            tail = rest
        if not marker and not prefix and len(name) == 1 and tail and tail[0] not in SEPARATORS:
            continue
        candidates.setdefault(len(name), {})[choice.target.id] = (choice, tail)
    if not candidates:
        if not (dialog or prefix or crossed_boundary):
            continued = continuation(raw, choices)
            if continued:
                return continued
        if dialog or prefix or crossed_boundary:
            raise ValueError("没有匹配到现有对话，本轮未发送。请说「发给」加完整标题，再说任务。")
        return None, raw
    matches = candidates[max(candidates)]
    if len(matches) != 1:
        raise ValueError("有多个对话标题读法相同，本轮未发送。请在网页点「指定对话」手选后再说任务。")
    choice, tail = next(iter(matches.values()))
    if not choice.target.cwd.is_absolute() or len(choice.title) > 100 or not choice.title.isprintable():
        raise ValueError("目标标题或目录无法安全显示，本轮未发送。请在 Codex 中检查。")
    message = tail.lstrip(SEPARATORS)
    if not any(c.isalnum() for c in message):
        raise ValueError("只听到了对话标题。请在标题后接着说任务，本轮未发送。")
    return choice, message
