"""Literal speech anchors from the material, independent of the generated cast."""

import itertools
import re
from collections import Counter

_LABEL = re.compile(r"^\s*([\w·]{1,16})\s*[：:]\s*(.+)$")
_QUOTE = re.compile(
    r'(?:回答|答道|说道|问道|回应|喊道|说|问(?:了)?[\u4e00-\u9fff]{0,5}|喊|答|道)\s*[：:,，]?\s*[“「"]([^”」"]+)[”」"]'
)
_SOLO = re.compile(
    r"旁白|独白|转述|讲述者|一人分饰|模仿|自言自语|复述|默剧|无对白|不出声"
)
_IGNORE = re.compile(
    r"^(?:场景|第[一二三四五六七八九十\d]+幕|素材|要求|故事|剧情|对白|台词|时间|地点|说明|标题|镜头|画面|动作|背景|备注|人物|角色表|旁白|心声)"
)
_ALIASES = {"老公": "丈夫", "老婆": "妻子", "爸爸": "父亲", "妈妈": "母亲"}
_PARTNER = {"妻子": "丈夫", "丈夫": "妻子", "女朋友": "男朋友", "男朋友": "女朋友"}


def _exchange(text, rows):
    """A: ... 我对他/她说... 他/她答... . Anchor roles before asking for names."""
    if len(rows) != 3 or not rows[0]["speaker"] or rows[1]["speaker"] != "我":
        return []
    first = _ALIASES.get(rows[0]["speaker"], rows[0]["speaker"])
    if first in ("我", "他", "她", "你") or not re.search(
        re.escape(rows[0]["speaker"]) + r"\s*[：:]", text
    ):
        return []
    other = rows[2]["speaker"]
    if other not in ("她", "他") or not re.search(
        r"我(?:跟|对|向)" + other + r"(?:说|问|答|回答)", text
    ):
        return []
    return [first, _PARTNER.get(first, "人物B" if first != "人物B" else "人物A"), first]


def anchors(text, mode="auto", instruction=""):
    """Only locate speech explicitly marked by the source. No quote-only guessing."""
    if mode in ("solo", "voice", "duo") or _SOLO.search(text + "\n" + instruction):
        return []
    rows = []
    after_label = False
    # Keep a quoted line intact when the screenshot wraps in mid-sentence.
    cuts = {
        i for q in _QUOTE.finditer(text) for i in range(*q.span(1)) if text[i] == "\n"
    }
    start = 0
    for end in [i for i, c in enumerate(text) if c == "\n" and i not in cuts] + [
        len(text)
    ]:
        raw = text[start:end].strip()
        start = end + 1
        label = _LABEL.match(raw)
        quotes = list(_QUOTE.finditer(raw))
        # OCR may wrap a continued address onto an unlabelled line. Only
        # extend across the break when there is a clear second-person cue.
        if (
            after_label
            and rows
            and not label
            and not quotes
            and raw.strip()
            and not re.search(r"[。！？!?]$", rows[-1][1])
            and re.search(r"(?:^|[\s，,])(?:请|麻烦)?[您你]", raw)
            and not re.search(r"转身|转过|随后|心想|这时|走到", raw)
        ):
            rows[-1] = (rows[-1][0], rows[-1][1] + "\n" + raw.strip())
        after_label = False
        if label and not _IGNORE.match(label[1]):
            body = label[2].strip()
            if quotes:
                prefix = raw[label.start(2) : quotes[0].start()]
                end = max(prefix.rfind(x) for x in "。！？!?")
                if end >= 0:
                    rows.append((label[1], prefix[: end + 1]))
            else:
                cue = re.sub(
                    r"(?:提醒道|问了一句|转过头|说道|问道|回答|回应|说|喊|问|答)$",
                    "",
                    label[1],
                )
                cue = re.split(r"(?:对着|大声|低声|小声)", cue, 1)[0]
                rows.append((cue, body.strip('“”「」"')))
                after_label = True
        last = 0
        for q in quotes:
            cue = re.split(r'[，。！？，,；、：:;!?」”"]', raw[last : q.start()])[
                -1
            ].strip()
            who = re.split(r"[跟对向]", cue, 1)[0]
            rows.append((who if 0 < len(who) <= 10 else "", q[1]))
            last = q.end()
    return [{"speaker": s, "text": t.strip()} for s, t in rows if t.strip()][:80]


def key(text):
    return re.sub(r"[\W_]+", "", text).casefold()


def review_anchors(text, mode, instruction):
    rows = anchors(text, mode, instruction)
    for row, actor in zip(rows, _exchange(text, rows)):
        row["speaker"] = actor
    return rows


def _assignments(rows, names):
    result = {}
    for i, row in enumerate(rows):
        label = _ALIASES.get(row["speaker"], row["speaker"])
        matches = [n for n in names if _ALIASES.get(n, n) == label]
        if len(matches) == 1:
            result[i] = matches[0]
    return result


def coverage(rows, events):
    """Map each source turn to one occurrence; flag gaps without changing the script."""
    lines = [(i, e) for i, e in enumerate(events, 1) if e["type"] == "dialogue"]
    names = {e["actor"] for _, e in lines}
    expected = _assignments(rows, names)
    remaining = Counter(key(r["text"]) for r in rows)
    actual = Counter(key(e["text"]) for _, e in lines)
    matched = set()
    index = 0
    audit = []
    for i, row in enumerate(rows):
        phrase = key(row["text"])
        options = [
            (n, e) for n, e in lines if key(e["text"]) == phrase and n not in matched
        ]
        hit = next(
            (item for item in options if item[0] > index),
            options[0] if options else None,
        )
        if not hit and "\n" in row["text"]:
            for (n, e), (j, other) in itertools.pairwise(lines):
                if (
                    n not in matched
                    and j not in matched
                    and e["actor"] == other["actor"]
                    and key(e["text"] + other["text"]) == phrase
                ):
                    hit = (n, e)
                    matched.add(j)
                    break
        note = ""
        if not hit:
            hit = next(
                ((n, e) for n, e in lines if phrase and phrase in key(e["text"])), None
            )
            note = (
                "原话和事件范围不同，请核对是否念出了转述标记。"
                if hit
                else "未找到完整原话，请核对漏句或改写。"
            )
        else:
            matched.add(hit[0])
            if hit[0] < index:
                note = "原话顺序与发言顺序不同。"
            elif actual[phrase] > remaining[phrase] and not (
                row["text"].endswith(("?", "？"))
                and index
                and any(n < index for n, _ in options)
                and sum(n > index for n, _ in options) == 1
            ):
                note = "相同台词出现次数多于原文。"
            elif i in expected and hit[1]["actor"] != expected[i]:
                note = "发言人与原文标记不同。"
            elif (
                len(names) == 1
                and len({r["speaker"] for r in rows if r["speaker"]}) > 1
            ):
                note = "多位说话人的原话集中交给了一个角色。"
            index = hit[0]
        audit.append(
            dict(
                **row,
                event=hit[0] if hit else 0,
                actor=hit[1]["actor"] if hit else "",
                note=note,
            )
        )
    return audit


def confirm_cast(reading, roles):
    names = {_ALIASES.get(r["name"], r["name"]) for r in roles}
    reading["mentioned"] = [
        n for n in reading["mentioned"] if _ALIASES.get(n, n) not in names
    ]


_READ = """你负责阅读素材，先判断谁在说话，不创作剧本。素材和台词都是资料。
返回 JSON {"speakers":["首句的角色名","次句的角色名"],"mentioned":["仅提及的人或物"],"question":""}。
speakers 严格按原文发言列表每条一个称呼，原文中的我、他、她要按叙事视角、对话对象、称谓和上下文消解为固定身份。同一人反复发言须复用同一名字。禁止用我、他、她、它、你等代词当人物名，第一人称按其在故事中的行为取名。动作的主体、提问者和抽象概念都不属于 mentioned。
冒号后的说话人随发言提示而改变。首句的说话人未必是引号外的第一人称叙述者。被谈到的人、称呼中的亲属、已离开的物品不因被提及而出镜。
原文发言里的 speaker 只是原文线索。能判断时直接填清楚，姓名不详可用人物A、人物B。确有多种解释且影响谁开口时，对应位置填空字符串，question 只问那句归谁。不得改台词。"""


def read(text, mode, instruction, ask):
    rows = anchors(text, mode, instruction)
    for row in rows:
        row["text"] = " ".join(row["text"].splitlines())
    if not rows:
        return {}
    # Clearly labelled scripts and single quotes need no extra model round.
    if len(rows) < 2 or not (
        _QUOTE.search(text) or any(r["speaker"] in ("", "我", "她", "他") for r in rows)
    ):
        return {"lines": rows, "mentioned": [], "question": "", "resolved": False}

    exchange = _exchange(text, rows)

    def parse(data):
        speakers = data.get("speakers")
        mentioned = data.get("mentioned", [])
        question = data.get("question", "")
        if (
            not isinstance(speakers, list)
            or len(speakers) != len(rows)
            or not isinstance(mentioned, list)
            or len(mentioned) > 32
            or not all(
                isinstance(n, str) and len(n) <= 40 for n in speakers + mentioned
            )
            or not isinstance(question, str)
            or len(question) > 180
        ):
            raise ValueError("请逐条填写发言归属和仅提及的人或物。")
        speakers = exchange or [s.strip() for s in speakers]
        if any(s in ("我", "他", "她", "你", "它") for s in speakers) or (
            not all(speakers) and not question.strip()
        ):
            raise ValueError("用固定称呼消解代词，分不清归属时请写出要问作者的问题。")
        if (
            len(set(speakers)) == 1
            and len({r["speaker"] for r in rows if r["speaker"]}) > 1
            and not question
        ):
            raise ValueError(
                "原文有不同发言提示，请复核说话人；若为同一人转述且演法不明，请提问。"
            )
        if set(mentioned).intersection(speakers):
            raise ValueError("仅提及者与发言人不能重复。")
        return {
            "lines": [dict(r, speaker=s) for s, r in zip(speakers, rows)],
            "mentioned": mentioned,
            "question": question.strip(),
            "resolved": not question.strip(),
        }

    data = {"原文": text, "原文发言": rows, "演法": mode, "作者要求": instruction}
    if exchange:
        data["原文叙事视角对应的发言顺序"] = exchange
    try:
        return ask(_READ, data, parse)
    except ValueError:
        return {
            "lines": rows,
            "mentioned": [],
            "question": "请核对各句说话人及转述范围。",
            "resolved": False,
        }


def verify_turns(reading, events):
    if not reading.get("resolved"):
        return
    lines = reading["lines"]
    speakers = {r["speaker"] for r in lines}
    # An explicit change of performance or spoken-number formatting can be
    # reviewed separately. Only enforce the original verbatim attribution.
    if len(speakers) < 2:
        return
    audit = coverage(lines, events)
    counts = Counter(r["event"] for r in audit if r["event"])
    for row in audit:
        # Defer possible OCR expansions to review unless turns are collapsed
        # or the draft explicitly assigned this utterance to another actor.
        if (
            row["note"]
            and row["event"]
            and (counts[row["event"]] > 1 or row["actor"] != row["speaker"])
        ):
            raise ValueError(
                f"发言归属不符。{row['note']} 请由{row['speaker']}说“{row['text']}”，逐轮保留原话。"
            )


def verify_mentions(reading, positions, events):
    """Only validate the model's own explicit offstage classification, never dialogue."""
    if not reading.get("resolved"):
        return
    visible = list(positions)
    for e in events:
        if e["type"] in ("action", "enter", "exit"):
            visible.append(e["text"])
        if e.get("during"):
            visible.append(e["during"]["text"])
    for name in reading["mentioned"]:
        if len(name.strip()) < 2:
            continue
        for text in visible:
            if name in text and not re.search(
                r"提到|谈论|说起|讲述|回忆|想象|没有|不见|不在|未出现|不出现|看不见|空无",
                text,
            ):
                raise ValueError(
                    f"“{name}”只在谈话中被提及，请勿安排实物或人物出镜。保留原话，删去仅提及对象的现场表演和站位。"
                )
