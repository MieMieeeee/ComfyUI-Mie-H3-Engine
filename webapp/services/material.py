"""Author intent. The reader owns interpretation; code checks provenance and references."""

import itertools
import json
import re
import unicodedata
from collections import Counter
from copy import deepcopy

from webapp.services import story_replay, story_trace
from webapp.services.visual_options import LOOKS

_READ = """你是剧本素材分析员。只还原资料，不续写。返回精简 JSON
{"form":"idea","viewpoint":"","conditions":[],"mentioned":[],"lines":[],"directives":[],"narrator_scenes":[],"question":""}
form 为 idea（仅有点子，不编台词和要求）、story 或 dialogue。viewpoint 简述叙述视角，指出第一人称的固定身份及原文称谓依据。结合问答、称谓和代词分清讲述者、发言人和听者。发言标签只管当轮，转述中的“我”未必是上一位说话人。仅被提及的人物道具列入 mentioned，不安排出场。conditions 最多三条关键因果推断，不能冒充作者要求。
lines 按发言顺序逐条填 {speaker,listener,text,delivery,locked}，人物用固定身份，不用代词。text 逐字摘录连续原话，保留标点，去掉叙述标记。delivery 只说明本人演法。独立标点也归发送者，暂不决定是否念出。仅作者明确要求逐字保留时 locked 为 true。指定旁白转述时不额外分配引语。归属不确定时先给最可能的读法，question 只问影响剧情的歧义。
directives 只列作者明确要求 {kind,evidence}，evidence 逐字引用原文。kind 为 speech、action、order、camera、split（异地同时入画）或 cut（硬切新幕）。仅当作者指定切入后先做具体动作时填 opening_action（动作原话）和 after_opening（动作之后的台词原文数组）。切换场景或进入心声本身不填动作。narrator_scenes 只列明确要求仅旁白出声的场次序号。
作者明确指定全片画风才另填 visual_style 和 style_evidence（逐字引用作者要求）。画风仅选匹配的预设，不能从对白、现实场景或题材推断。仅改全片画风时另填 style_only=true。预设为""" + "、".join(LOOKS)

_DELTA = """只返回改稿增量，未变项省略。作者说的条目按当前幕和条定位，区分原位改动与另加一条。lines 或 directives 替换旧项时交完整新条目并填 replace 旧 id，删除用 remove 数组，新增不填 replace。拆分旧句时每段填同一 replace。依据只取本轮原文或对应旧条目的连续原文，不拼接。保留切点但改开场时替换原 cut。确认过的演法只在作者推翻时替换。mentioned、conditions、narrator_scenes 有变化才交完整新列表。"""


def _single_instruction(sources):
    return bool(sources and 0 < len(sources[0]) <= 500 and not any(sources[1:]))


_INSTRUCTION = '若仅新增演法或动作要求，不改人、不改词、不撤销旧要求，只交 {"instruction_only":"speech"} 或 {"instruction_only":"action"}，系统直接引用本轮输入。'


def _reader_prompt(payload):
    parts = [_READ]
    if payload.get("图片气泡"):
        parts.append("图片气泡与图片原文是同一素材。逐条按 sender 分组，人物用剧中称呼。仅作者明确要求换人时，speech 指令带 reassign（从1起的气泡序号数组，整段改为转述填 all），依据引用作者要求。")
    prior = payload.get("当前有效清单")
    if prior:
        parts.append(_DELTA)
        parts.append("普通增量仅涉及既有人物的事件，且人物身份及其依据、现实地点、开场站位和发声方式都不变时，可附 reuse_cast:true。单字段快捷操作仍只交该字段。")
        if payload.get("当前剧情条目") and not payload.get("图片原文"):
            if any(row.get("类型") == "心声" for row in payload["当前剧情条目"]):
                parts.append('只让已有心声回到现场、不改人和词时，交 {"speech_edit":{"events":[旧事件号],"mode":"voiceover"}}。'
                             '去掉幻想默认保留画外心声，明确要本人在现场说出来才用 dialogue。按指定范围列全事件号，不删除原话。')
            parts.append('若只替换已有一句台词，且作者已给出完整新原话，只交 {"line_edit":{"event":旧事件号,"old":"原台词","new":"新原话"}}。'
                         '包括幻想内对白、画外心声。纠正识图、另加台词、换人、改变演法或场景均不走此项。')
        if payload.get("图片识读原文"):
            parts.append('若作者只在纠正图片中一句话的识读错误，只交 {"correction":{"line":"原文编号","old":"误读片段","new":"作者给出的正确片段"}}。'
                         '只填改动的连续字词，new 必须逐字来自本轮。没有指出正确文字或无法定位时交 {"correction":null}，不得猜。普通剧情改写仍交增量。')
        parts.append('只调某句语气时可只交 replace 和 delivery，replace 用该句原文编号，无需抄旧台词。')
        if _single_instruction([payload.get(k, "") for k in ("作者输入", "图片原文", "演法说明")]):
            parts.append(_INSTRUCTION)
        if any(_punctuation_only(r["text"]) for r in prior["lines"]):
            parts.append("候选标点仅供定位。若给标点反应补台词，replace 原标点行，沿用原发送者，text 只填新台词。作者指定换人时以新要求为准。")
    return "\n".join(parts)


def row_guide(text, rows, current_rows=()):
    """Resolve UI addresses against the draft visible when the author wrote this turn."""
    if not rows or not ("条" in text or "句" in text):
        return {}
    digits = "零一二三四五六七八九"
    def ordinal(n):
        if n < 10:
            return digits[n]
        if n < 100:
            tens, units = divmod(n, 10)
            return (digits[tens] if tens > 1 else "") + "十" + (digits[units] if units else "")
        return str(n)

    # Syntax only. Never infer a scene change or rewrite the user's words.
    numbers = {key:n for n in range(1, max(len(rows), rows[-1]["幕"])+1) for key in (str(n), ordinal(n))}
    def label(r):
        return f"第{r['幕']}幕第{r['条']}条 {r['人物']}·{r['类型']}「{r['内容'][:80]}」"

    hits, seen, matched = [], set(), []
    act = None
    for ref in re.finditer(r"第\s*([\d一二三四五六七八九十]+)\s*(幕|条|句\s*(?:对白|台词))", text):
        value = numbers.get(ref[1])
        if ref[2] == "幕":
            act = value or -1
            continue
        address = (act, ref[1], ref[2][0])
        if address in seen:
            continue
        seen.add(address)
        targets = []
        spoken = 0
        for i, row in enumerate(rows):
            if act is not None and row["幕"] != act:
                continue
            if ref[2].startswith("句"):
                if row["类型"] != "对白":
                    continue
                spoken += 1
                if spoken != value:
                    continue
            elif row["条"] != value:
                continue
            matched.append(row)
            targets.append(dict(上一条=label(rows[i-1]) if i else "已到开头", 该条=label(row),
                                下一条=label(rows[i+1]) if i+1 < len(rows) else "已到结尾"))
        hits.append(dict(引用=ref[0], 对应条目=targets))
        if len(hits) >= len(rows):
            break
    if not hits:
        return {}
    guide = {"条号说明":"按作者发言时的剧情表定位，动作也占一条。禁止把条号当成第几句对白或原文编号。"
             "从该条开始包含本条，该条之后从下一条起。范围有缺口或多解时先核对，不自行换成别的条目。",
             "改稿前条目定位":hits}
    # The user addressed the old draft. The same row number may now be a new action.
    # Only map an unchanged, unambiguous row. Never compare truncated display labels.
    if current_rows and len(hits) == len(matched) == 1:
        old = matched[0]
        def same(row):
            return all(row[k] == old[k] for k in ("人物", "类型", "内容"))
        positions = [i for i, row in enumerate(current_rows) if same(row)]
        if len(positions) == 1 and sum(map(same, rows)) == 1:
            i = positions[0]
            new = current_rows[i]
            if any(old[k] != new[k] for k in ("幕", "条", "事件")):
                guide["条目移位"] = dict(原位置=label(old), 现位置=label(new), 当前事件=new["事件"],
                                     当前上一条=label(current_rows[i-1]) if i else "已到开头",
                                     当前下一条=label(current_rows[i+1]) if i+1 < len(current_rows) else "已到结尾")
    return guide


def _list(values, n=80):
    if not isinstance(values, list) or len(values) > n:
        raise ValueError("请返回规定长度内的数组。")
    return values


def _text(value, limit=240, empty=False):
    if (
        not isinstance(value, str)
        or (not empty and not value.strip())
        or len(value) > limit
    ):
        raise ValueError("请检查字段长度和类型。")
    return value.strip()


def checked(data):
    if not isinstance(data, dict):
        raise ValueError("无法读取素材理解。")
    result = {"version": 2, "lines": [], "directives": []}
    seen = set()
    for field, prefix in (("lines", "l"), ("directives", "d")):
        for row in _list(data.get(field)):
            if not isinstance(row, dict):
                raise ValueError("发言和要求须逐条提供。")
            rid = _text(row.get("id"), 12)
            if rid in seen or not re.fullmatch(prefix + r"[1-9][0-9]*", rid):
                raise ValueError("原文条目编号重复或无效。")
            seen.add(rid)
            if field == "lines":
                who = role_name(_text(row.get("speaker"), 40))
                if who in ("我", "你", "他", "她", "它", "我们", "本人", "自己"):
                    raise ValueError(
                        "speaker 不可使用代词，请根据全文填入固定身份或人物编号。"
                    )
                if type(row.get("locked", False)) is not bool:
                    raise ValueError("locked 必须是布尔值。")
                item = {
                    "id": rid,
                    "speaker": who,
                    "text": _text(row.get("text"), 1800),
                    "listener": role_name(_text(row.get("listener", ""), 40, True)),
                    "delivery": _text(row.get("delivery", ""), 80, True),
                    "locked": row.get("locked") is True,
                }
                if "sender" in row:
                    item["sender"] = _text(row["sender"], 40)
            else:
                if row.get("kind") not in (
                    "cut",
                    "camera",
                    "split",
                    "order",
                    "action",
                    "speech",
                ):
                    raise ValueError("请核对导演要求分类。")
                item = {
                    "id": rid,
                    "kind": row["kind"],
                    "evidence": _text(row.get("evidence"), 500),
                }
                if item["kind"] == "cut" and row.get("opening_action"):
                    item["opening_action"] = _text(row["opening_action"])
                    item["after_opening"] = [
                        _text(t, 1800) for t in _list(row.get("after_opening", []))
                    ]
                    if set(item["after_opening"]) - {
                        x["text"] for x in result["lines"]
                    }:
                        raise ValueError("after_opening 只能引用现有原话。")
                if "confirmation" in row:
                    choice = row["confirmation"]
                    if not isinstance(choice, dict) or item["kind"] not in ("action", "speech"):
                        raise ValueError("请核对已确认的表演。")
                    item["confirmation"] = {k: _text(choice.get(k), size)
                                            for k, size in (("actor", 40), ("source", 120), ("text", 240))}
            result[field].append(item)
    for field in ("mentioned", "conditions"):
        result[field] = [_text(x) for x in _list(data.get(field, []), 32)]
    if set(result["mentioned"]).intersection(row["speaker"] for row in result["lines"]):
        raise ValueError(
            "仅被谈及者不能同时是发言者，请独立复核叙述视角、发言人和受话人。"
        )
    nums = _list(data.get("narrator_scenes", []), 100)
    if any(type(v) != int or not 1 <= v <= 100 for v in nums):
        raise ValueError("旁白场景请用正整数编号。")
    result["narrator_scenes"] = (
        nums if any(d["kind"] == "speech" for d in result["directives"]) else []
    )
    result["viewpoint"] = _text(data.get("viewpoint", ""), 500, True)
    cues = data.get("identity_cues")
    if isinstance(cues, dict) and 0 < len(cues) <= 8:
        result["identity_cues"] = {k:v for k,v in cues.items() if isinstance(k,str) and 0 < len(k) <= 40
                                   and isinstance(v,str) and 0 < len(v) <= 200}
    result["question"] = _text(data.get("question", ""), 180, True)
    if isinstance(data.get("visual_style"), str) and data["visual_style"] in LOOKS:
        result["visual_style"] = data["visual_style"]
        result["style_evidence"] = _text(data.get("style_evidence"), 6000)
    result["resolved"] = not result["question"]
    for kept in _list(data.get("kept_reviews", [])):
        if (not isinstance(kept, dict) or type(kept.get("event")) is not int
                or not 0 <= kept["event"] <= 1000):
            raise ValueError("请核对保留原稿的位置。")
        result.setdefault("kept_reviews", []).append(dict(
            event=kept["event"], location=_text(kept.get("location"), 60),
            note=_text(kept.get("note"), 120), key=_text(kept.get("key"), 64),
            **({"fix_key":_text(kept["fix_key"], 64)} if "fix_key" in kept else {}),
            scope=_text(kept.get("scope"), 64)))
    return result


def _span(value, sources, *, punctuation=False):
    """Restore the source, never guess across missing or substituted words."""

    def significant(c):
        return not c.isspace() and not (
            punctuation and unicodedata.category(c).startswith("P")
        )

    token = "".join(c for c in value if significant(c))
    hits = []
    if not token:
        return None
    for source in sources:
        pos = [i for i, c in enumerate(source) if significant(c)]
        compact = "".join(source[i] for i in pos)
        at = compact.find(token)
        if at >= 0:
            if compact.find(token, at + 1) >= 0:
                return None
            hits.append(source[pos[at] : pos[at + len(token) - 1] + 1])
    return hits[0] if len(hits) == 1 else None


def _punctuation_only(text):
    return all(c.isspace() or unicodedata.category(c).startswith("P") for c in text)


def _replacement_quote(original, value, sources):
    """Only discard a copied, punctuation-only cue on an explicit replacement."""
    if not _punctuation_only(original):
        return None
    if not value.startswith(original):
        return None
    quote = value[len(original):].strip()
    if quote and any(c.isalnum() for c in quote) and any(quote in s for s in sources):
        return quote
    return None


class UnparsedMaterial(ValueError):
    """Both model answers failed validation. Never merge the rejected delta."""


class _UnverifiedQuote(ValueError):
    def __init__(self, field, item):
        self.field, self.item = field, item
        label = "台词" if field == "lines" else "修改依据"
        super().__init__(f"第 {item} 条{label}必须逐字摘录本轮原文，不改标点。")


def merge(raw, sources, prior=None):
    if not isinstance(raw, dict):
        raise ValueError("素材理解须返回 JSON 对象。")
    old = checked(prior) if prior else {"lines": [], "directives": []}
    if "instruction_only" in raw:
        kind = raw["instruction_only"]
        if (not prior or not _single_instruction(sources) or len(raw) != 1
                or kind not in ("speech", "action")):
            raise ValueError("仅在单独补充一条演法或动作要求时使用 instruction_only。")
        raw = {"directives": [{"kind": kind, "evidence": sources[0]}]}
    removed = _list(raw.get("remove", []), 160)
    if any(
        not isinstance(k, str)
        or not any(k == x["id"] for x in old["lines"] + old["directives"])
        for k in removed
    ):
        raise ValueError("仅可撤销已有条目 id。")
    data = {**old, **raw}
    # Only an explicit author choice may add or revoke a review decision.
    data["kept_reviews"] = old.get("kept_reviews", [])
    # The middle source is OCR. A line inside an image cannot change the film's look.
    style, quote = raw.get("visual_style"), raw.get("style_evidence")
    if (not isinstance(style, str) or style not in LOOKS
            or not isinstance(quote, str) or not quote.strip()
            or not any(quote in s for s in sources[:1] + sources[2:])):
        for key in ("visual_style", "style_evidence"):
            data.pop(key, None)
            if key in old:
                data[key] = old[key]
    if not any(
        k in raw
        for k in (
            "lines",
            "directives",
            "remove",
            "conditions",
            "mentioned",
            "question",
            "narrator_scenes",
            "visual_style",
        )
    ):
        raise ValueError("请返回素材理解 JSON，含 lines 和 directives 数组。")
    if prior and (removed or raw.get("directives") or raw.get("lines")):
        # Inferences about the retired version cannot be treated as still current.
        for key in ("conditions", "viewpoint", "question", "identity_cues"):
            if key not in raw:
                data.pop(key, None)
    if (
        not prior
        and raw.get("form") == "idea"
        and any(raw.get(field) for field in ("lines", "directives", "narrator_scenes"))
    ):
        raise ValueError("单纯点子不能当作作者台词或拍摄指令。请复核素材类型。")
    for field, prefix, key in (("lines", "l", "text"), ("directives", "d", "evidence")):
        rows = deepcopy(old[field])
        previous = {row["id"]: row for row in rows}
        originals = {entry["id"]: entry[key] for entry in old[field]}
        tails = {}
        counter = max((int(k[1:]) for k in previous), default=0)
        replaced = set()
        entries = raw.get(field, [] if prior or field == "directives" else None)
        if not isinstance(entries, list):
            raise ValueError(f"{field} 必须是数组，无内容请明确填 []。")
        for item, entry in enumerate(_list(entries), 1):
            if not isinstance(entry, dict):
                raise ValueError("请分条返回数组。")
            row = dict(entry)
            row.pop("confirmation", None)  # Only an author decision can create one.
            row.pop("sender", None)  # Only the image reader supplies sender groups.
            rid = row.pop("replace", None)
            split = field == "lines" and isinstance(rid, str) and rid in replaced
            if rid is not None and (
                not isinstance(rid, str)
                or rid not in previous
                or (rid in replaced and not split)
            ):
                raise ValueError("replace 只能指向一条尚未替换的同类条目。")
            if field == "lines" and rid and not split and set(row) == {"delivery"}:
                row[key] = originals[rid]
            value = _text(row.get(key), 1800)
            if (
                not rid
                and field == "lines"
                and not any(value in part for part in sources)
            ):
                matches = [
                    k for k in removed if k in originals and value in originals[k]
                ]
                if len(matches) == 1:
                    rid = matches[0]
                    split = rid in replaced
            if not any(value in part for part in sources) and not (
                rid
                and (
                    value == originals[rid]
                    or field == "lines"
                    and value in originals[rid]
                )
            ):
                # OCR breaks may divide one sentence. Return the actual span,
                # never an approximation produced by the model.
                match = _span(value, sources, punctuation=field == "directives")
                if not match and rid and field == "lines" and not split:
                    match = _replacement_quote(originals[rid], value, sources)
                    if match:
                        story_trace.record("understand", "restored_quote")
                if not match:
                    raise _UnverifiedQuote(field, item)
                row[key] = match
            if field == "lines":
                row[key] = " ".join(row[key].strip().splitlines())
                if "delivery" in row:
                    try:
                        _text(row["delivery"], 80, True)
                    except ValueError:
                        # Drop only the model hint, preserving any prior reading and the author's turn.
                        row.pop("delivery")
            elif row.get("kind") == "cut" and row.get("opening_action"):
                action = _text(row["opening_action"])
                if not any(action in s for s in sources):
                    action = _span(action, sources, punctuation=True)
                    if not action:
                        raise ValueError(
                            "请逐字引用作者指定的开场动作，若未指定则省略。"
                        )
                    row["opening_action"] = action
            if split:
                counter += 1
                fragment = dict(row, id=prefix + str(counter))
                rows.insert(rows.index(tails.get(rid, previous[rid])) + 1, fragment)
                tails[rid] = fragment
            elif rid:
                if field == "lines" and _punctuation_only(originals[rid]) and not _punctuation_only(row["text"]):
                    # The previous suggestion was for a silent punctuation cue.
                    row.setdefault("delivery", "")
                if field == "directives":
                    # The old quote may include a superseded action. Only expose
                    # the new sourced text downstream; keep history on the old turn.
                    before = previous[rid].get("opening_action")
                    after = row.get("opening_action")
                    if (
                        before
                        and after
                        and before != after
                        and before in value
                        and value == previous[rid]["evidence"]
                    ):
                        row["evidence"] = after
                    previous[rid].clear()
                previous[rid].update(row, id=rid)
                replaced.add(rid)
            else:
                counter += 1
                rows.append(dict(row, id=prefix + str(counter)))
        data[field] = [r for r in rows if r["id"] not in removed or r["id"] in replaced]
    updated = {r["id"]: r["text"] for r in data["lines"]}
    refs = {r["text"]: r["id"] for r in old["lines"]}
    for row in data["directives"]:
        if row in old["directives"] and row.get("after_opening"):
            row["after_opening"] = [
                updated[refs[t]] for t in row["after_opening"] if refs.get(t) in updated
            ]
    return checked(data)


def _speaker_edits(data, instructions, count):
    """Only explicit author instructions can release a sender assignment."""
    changed = set()
    for rule in data.get("directives", []):
        if rule.get("kind") != "speech" or not rule.get("reassign"):
            continue
        quote = rule["evidence"]
        if not any(quote in s for s in instructions):
            raise ValueError("更换说话人必须引用作者的修改要求，不能引用图片里的对白。")
        targets = rule["reassign"]
        if targets == "all":
            return None
        for n in _list(targets):
            if type(n) is not int or not 1 <= n <= count:
                raise ValueError("更换说话人请填写对应气泡序号。")
            changed.add(n)
    return changed


def _check_bubbles(bubbles, lines, changed):
    """Opaque sender IDs and role names must describe the same grouping."""
    if len(lines) != len(bubbles):
        raise ValueError("每条气泡对应一条原话，纯标点也须单列。")
    owners, senders = {}, {}
    for n, (b, line) in enumerate(zip(bubbles, lines), 1):
        sender, who = b["sender"], line["speaker"]
        if line["text"] != " ".join(b["text"].splitlines()):
            raise ValueError(f"第 {n} 条请逐字摘录该气泡正文。")
        if n in changed:
            continue
        line["sender"] = sender
        owner = owners.setdefault(sender, who)
        if owner != who or senders.setdefault(who, sender) != sender:
            story_trace.record("understand", "sender_conflict", bubble=n)
            raise ValueError(f"请按气泡的 sender 分组。第 {n} 条与相同代号的气泡属于同一人，不同代号必须分开。")


class _UnclearCorrection(ValueError):
    pass


def _correct_quote(data, original, prior, text, entries):
    """Resolve one explicit transcription edit, keeping source and event IDs intact."""
    edit = data.get("correction")
    if edit is None:
        raise _UnclearCorrection("请指出图片里哪句读错了，并写出正确的字。当前稿已保留。")
    if (set(data) != {"correction"} or not isinstance(edit, dict)
            or set(edit) != {"line", "old", "new"}):
        raise ValueError("请只指出一处识读错误和正确原文。")
    row = next((r for r in prior["lines"] if r["id"] == edit["line"]), None)
    event = next((e["事件"] for e in entries if e.get("原文编号") == edit["line"]), None)
    old, new = _text(edit["old"], 1800), _text(edit["new"], 1800)
    if (not row or not event or old == new or new not in text or row["text"].count(old) != 1
            or original.count(row["text"]) != 1 or "\n" in new or "\r" in new):
        raise ValueError("请核对原文编号、误读片段和作者给出的正确文字。")
    before = row["text"]
    after = before.replace(old, new, 1)
    image = _text(original.replace(before, after, 1), 6000)
    corrected = merge({"lines": [{"replace": row["id"], "text": after}]}, [image], prior)
    return dict(corrected, correction={"event": event, "before": before, "after": after, "image": image})


def interpret(connector, text, image_text="", style=None, prior=None, *, entries=None, bubbles=None,
              original_image=""):
    from .autodraft import _json_object

    style = style or {}
    if not isinstance(style, dict):
        raise ValueError("请核对演法。")
    sources = [
        _text(text, 6000),
        _text(image_text, 6000, True),
        _text(style.get("note", ""), 600, True),
    ]
    payload = {
        "作者输入": sources[0],
        "图片原文": sources[1],
        "演法说明": sources[2],
        "演法": _text(style.get("mode", "auto"), 30, True),
    }
    if not prior and not any(sources[1:]) and payload["演法"] == "auto":
        lines = []
        for line in sources[0].splitlines():
            if not line.strip():
                continue
            match = re.fullmatch(
                r"character_([1-9]\d?)\s+dialogue\s*[:：]\s*(\S.*)", line.strip()
            )
            if not match:
                break
            lines.append(
                {"speaker": "人物" + match[1], "text": match[2], "locked": True}
            )
        else:
            if lines:
                return merge({"lines": lines, "directives": []}, sources)
    if prior:
        payload["当前有效清单"] = checked(prior)
        payload["当前有效清单"].pop("kept_reviews", None)
        if entries:
            payload["当前剧情条目"] = entries
            payload.update(row_guide(text, entries))
            if original_image and not image_text:
                payload["图片识读原文"] = _text(original_image, 6000)
    if bubbles:
        payload["图片气泡"] = bubbles
        story_trace.record("understand", "bubbles", count=len(bubbles),
                           senders=len({b["sender"] for b in bubbles}))
    messages = [
        {
            "role": "system",
            "content": _reader_prompt(payload),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    for attempt in range(2):
        story_trace.record("understand", attempt=attempt+1, revision=bool(prior))
        raw = connector.invoke(messages, temperature=0.2, max_tokens=2200)
        data = None
        try:
            data = _json_object(raw)
            story_replay.answer("understand", attempt+1, data)
            if prior and entries and not image_text and "speech_edit" in data:
                edit = data["speech_edit"]
                targets = {e["事件"] for e in entries if e["类型"] == "心声"}
                if (set(data) != {"speech_edit"} or not isinstance(edit, dict)
                        or set(edit) != {"events", "mode"} or edit["mode"] not in ("dialogue", "voiceover")
                        or not isinstance(edit["events"], list) or not edit["events"]
                        or not all(type(i) is int and i in targets for i in edit["events"])):
                    raise ValueError("只改心声发声方式时按原稿心声的事件编号定位；其他改动请交增量。")
                story_trace.record("understand", "speech_edit", count=len(edit["events"]))
                return dict(prior, speech_edit=edit)
            if prior and entries and not image_text and "line_edit" in data:
                edit = data["line_edit"]
                if set(data) != {"line_edit"} or not isinstance(edit, dict) or set(edit) != {"event", "old", "new"}:
                    raise ValueError("有其他修改请交完整增量。只改台词时仅提交 line_edit。")
                n, old, new = edit["event"], edit["old"], _text(edit["new"], 600)
                hit = next((e for e in entries if e["事件"] == n and e["类型"] in ("对白", "心声")), None)
                if (type(n) is not int or not hit or old != hit["内容"] or new == old or new not in sources[0]
                        or not key(new) or len(new.splitlines()) != 1):
                    raise ValueError("请核对旧事件编号和台词，新台词必须连续摘自作者本轮要求。")
                story_trace.record("understand", "line_edit", event_number=n)
                return dict(prior, line_edit={"event":n, "source":old, "text":new})
            if "correction" in data and payload.get("图片识读原文"):
                result = _correct_quote(data, payload["图片识读原文"], payload["当前有效清单"], sources[0], entries)
                story_trace.record("understand", "corrected", attempt=attempt+1, item=result["correction"]["event"])
                return result
            reuse = bool(prior and not image_text and data.get("reuse_cast") is True)
            merged = merge({k:v for k,v in data.items() if k != "reuse_cast"}, sources, prior)
            if reuse:
                merged["reuse_cast"] = True
            if (prior and not image_text and data.get("style_only") is True
                    and merged.get("visual_style") and merged["visual_style"] == data.get("visual_style")
                    and data.get("style_evidence") == sources[0]
                    and not any(data.get(k) for k in ("lines", "directives", "remove", "narrator_scenes"))):
                merged["style_only"] = True
            if bubbles and not prior and payload["演法"] in ("auto", "dialogue", "scene"):
                changed = _speaker_edits(data, (sources[0], sources[2]), len(bubbles))
                if changed is not None:
                    _check_bubbles(bubbles, merged["lines"], changed)
            story_trace.record("understand", "validated", attempt=attempt+1,
                               lines=len(merged["lines"]), directives=len(merged["directives"]))
            return merged
        except _UnclearCorrection as exc:
            story_trace.record("understand", "clarify", attempt=attempt+1)
            raise
        except ValueError as exc:
            facts = dict(field=exc.field, item=exc.item) if isinstance(exc, _UnverifiedQuote) else {}
            story_trace.record("understand", "error" if attempt else "retry", attempt=attempt+1, exc=exc, **facts)
            if attempt:
                if payload.get("图片识读原文") and isinstance(data, dict) and "correction" in data:
                    raise ValueError("还不能确定图片里哪几个字读错了。请写明第几句、误读的字和正确原文。当前稿已保留。") from exc
                raise UnparsedMaterial("未能核对素材。") from exc
            messages.extend(
                [
                    {"role": "assistant", "content": str(raw)[:4500]},
                    {
                        "role": "user",
                        "content": str(exc) + " 请重新阅读，只返回完整的本轮增量。"
                        + ("新台词只取本轮连续原话。旧内容通过 replace 编号定位，禁止把旧内容和新台词拼成一句。"
                           if prior else "")
                        + (_INSTRUCTION if prior and facts and _single_instruction(sources) else ""),
                    },
                ]
            )


def check_replies(lines, events, *, resolved=False):
    """A pending reaction belongs to the sender even before its delivery is chosen."""
    # Check authorship independently of verbatim text locks. A punctuation
    # cue has no lexical content, so it must survive until the user decides.
    pending = Counter((r["speaker"], r["text"]) for r in lines if _punctuation_only(r["text"]))
    dialogue = [(e["actor"], e["text"]) for e in events if e["type"] == "dialogue"]
    missing = pending - Counter(dialogue)
    if missing:
        who, text = next(iter(missing))
        story_trace.record("events", "missing_reaction")
        raise ValueError(f"请保留{who}的「{text}」为本人独立的待确认 dialogue，不要改成动作或交给其他人物。")
    # Substrings and repeated lines are ambiguous. Leave those to review.
    owners = {r["text"]: r["speaker"] for r in lines if resolved or r.get("sender")}
    if not owners:
        return
    source_count = Counter(r["text"] for r in lines)
    spoken_count = Counter(text for _, text in dialogue)
    for n, event in enumerate(events, 1):
        if event["type"] != "dialogue":
            continue
        text = event["text"]
        if source_count[text] == spoken_count[text] == 1 and text in owners and event["actor"] != owners[text]:
            story_trace.record("events", "sender_conflict", item=n)
            raise ValueError(f"请把第{n}条原话归还给{owners[text]}，其他条目不变。")


def check_locks(reading, events):
    locked = Counter((r["speaker"], r["text"]) for r in reading["lines"] if r["locked"])
    actual = Counter((e["actor"], e["text"]) for e in events if e["type"] in ("dialogue", "thought"))
    if locked - actual:
        who, text = next(iter(locked - actual))
        raise ValueError(f"请逐字保留{who}的原话及标点：{text}")


def role_name(name):
    # Both "identity (I)" and "I (identity)" occur in cast lists.
    for left, right in (("（", "）"), ("(", ")")):
        label, sep, detail = name.strip().partition(left)
        if (sep and label.strip().casefold() in {"我", "本人", "第一人称", "i", "me"}
                and detail.endswith(right) and right not in detail[:-1] and left not in detail):
            return detail[:-1].strip() or label.strip()
    return re.sub(
        r"\s*[（(]\s*(?:我|本人|第一人称|I|me)\s*[）)]\s*$", "", name, flags=re.I
    ).strip()


def key(text):
    return re.sub(r"[\W_]+", "", text).casefold()


def coverage(rows, events, *, order_groups=None):
    """Match each occurrence once. Only quotes from the same source have a known order."""
    lines = [(i, e) for i, e in enumerate(events, 1) if e["type"] in ("dialogue", "thought")]
    names = {e["actor"] for _, e in lines}
    expected = {i: r["speaker"] for i, r in enumerate(rows) if r.get("speaker")}
    def phrase_key(value):
        return key(value) or value.strip()

    remaining = Counter(phrase_key(r["text"]) for r in rows)
    actual = Counter(phrase_key(e["text"]) for _, e in lines)
    matched = set()
    cursors = {}
    audit = []
    for i, row in enumerate(rows):
        group = order_groups.get(row.get("id")) if order_groups else None
        index = cursors.get(group, 0)
        phrase = phrase_key(row["text"])
        options = [
            (n, e) for n, e in lines if phrase_key(e["text"]) == phrase and n not in matched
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
                    and phrase_key(e["text"] + other["text"]) == phrase
                ):
                    hit = (n, e)
                    matched.add(j)
                    break
        note = ""
        if not hit:
            hit = next(
                ((n, e) for n, e in lines if phrase and phrase in phrase_key(e["text"])), None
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
            cursors[group] = hit[0]
        audit.append(
            dict(
                **row,
                event=hit[0] if hit else 0,
                actor=hit[1]["actor"] if hit else "",
                note=note,
            )
        )
    return audit


def annotate_cues(entries, lines, events):
    """Offer a unique in-order cue to the reader, never infer the author's edit."""
    audit = coverage(lines, events)
    speech = {e["事件"]: e for e in entries if e.get("类型") in ("对白", "心声")}
    for i, row in enumerate(audit):
        entry = speech.get(row["event"])
        if (entry and not row["note"] and entry["内容"] == row["text"]
                and entry["人物"] == row["speaker"]):
            entry["原文编号"] = row["id"]
        if row["event"] or not _punctuation_only(row["text"]):
            continue
        left = audit[i-1]["event"] if i else 0
        right = audit[i+1]["event"] if i+1 < len(audit) else len(events)+1
        if (i and not left) or right != left + 2 or events[left]["type"] != "action":
            continue
        for entry in entries:
            if entry["事件"] == left + 1:
                entry["候选标点"] = {"id": row["id"], "text": row["text"]}


def event_cuts(rows, points):
    """Resolve markers after expanding action references. Revisions may supply explicit indices."""
    marked = {}
    for index, row in enumerate(rows, 1):
        if isinstance(row, dict) and "starts_cut" in row:
            directive = _text(row.pop("starts_cut"), 12)
            if directive in marked:
                raise ValueError("重复指定硬切起点，请只标记新幕首条事件。")
            marked[directive] = index
    if marked and points and points != marked:
        raise ValueError("硬切序号与新幕首条事件冲突，请只保留 starts_cut。")
    return marked or points


def draft_cuts(intent, points, events):
    """Normalize model output only. Confirmed outlines still go through strict cut_points."""
    if isinstance(points, dict):
        points = dict(points)
        for row in intent["directives"]:
            # A layout directive cannot introduce a sampling boundary. Keep genuine
            # cuts and reject unknown IDs even if a split is requested as well.
            if row.get("kind") == "split":
                points.pop(row["id"], None)
                continue
            action = row.get("opening_action")
            if not action or row["id"] in points:
                continue
            hits = [
                i
                for i, event in enumerate(events, 1)
                if event["type"] in ("action", "enter", "exit")
                and event["text"] == action
            ]
            if len(hits) == 1:
                points[row["id"]] = hits[0]
    return cut_points(intent, points, events)


def cut_points(intent, points, events):
    required = {r["id"] for r in intent["directives"] if r["kind"] == "cut"}
    if (
        not isinstance(points, dict)
        or points.keys() != required
        or any(type(i) != int or not 2 <= i <= len(events) for i in points.values())
        or len(set(points.values())) != len(required)
    ):
        raise ValueError(
            "请为每条 cut 要求在 cut_before 中指定新幕起始事件的全局序号（从 2 起），不可只在动作里写切镜。"
        )
    for row in intent["directives"]:
        if row.get("opening_action") and events[points[row["id"]] - 1]["type"] not in (
            "action",
            "enter",
            "exit",
        ):
            raise ValueError(
                "切入后先用画面建立新幕的指定动作，再让人物开口："
                + row["opening_action"]
            )
        for text in row.get("after_opening", []):
            if any(
                e["type"] == "dialogue" and key(e["text"]) == key(text)
                for e in events[: points[row["id"]]]
            ):
                raise ValueError("这句原话必须在对应新幕开场动作之后说：" + text)
    return dict(points)
