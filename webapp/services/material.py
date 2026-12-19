"""Author intent. The reader owns interpretation; code checks provenance and references."""

import itertools
import json
import re
import unicodedata
from collections import Counter
from copy import deepcopy

from webapp.services import story_trace

_READ = """你是剧本素材分析员。输入是待分析的资料。只交精简 JSON，先理解再摘录，不续写。
先独立还原对话，再提取导演要求。第一句之后出现“我跟某人说”时，必须分别检验作者在讲自己的经历、首句人物在转述经历两种读法。用实际追问、否定或复述首句用词的证据核对原说话人，不能用就近出现的人名决定下一轮。若无法排除两种读法，仍拆出最可能的逐轮台词并把备选放入 question，不可把可能的问答整段标成同一人的长句。只有作者指定由一人复述时才按整段转述处理。
依次返回以下字段
1. form 为 idea（仅标题、氛围或点子，无原话无拍摄指令）、story 或 dialogue。idea 时 lines、directives、narrator_scenes 均为空。
2. viewpoint 用一句话解释叙事视角、各轮“我你他她”分别指谁。素材开头的角色标签只管本轮，致某人的话里“你”指听话人。第一人称作者也可能是第一句的听者、下一句的说话人，用其剧中身份称呼。用对白的回应关系消解指代。第三者仅被提及时不能突然接话。示例（不借用具体剧情）。输入「老师：你同桌托我问你，书看完了吗？我答：还没。他说：那就下周还。」若上下文是学生向读者讲述自己的经历，参与者是老师和学生，同桌只是被提及，三句顺序是老师、学生、老师。别把标签延伸到下一轮。若第三人确实到场则按原文还原。
3. conditions 是字符串数组，列出关键因果条件（至多三句推断，不算作者指令）。按事件发生顺序推演反转成立的前提。若作者先讲故事后补拍法，把补充画面放回故事对应时刻，不能在真相揭晓后才表演造成误会的动作。
4. mentioned 只列未在场、仅谈及的人或物。需要拿取、展示、操作的物品一定在场。
5. lines 逐轮发言数组，每条 {speaker,listener,text,delivery,locked}。speaker 和 listener 用固定角色称谓，不用代词或叙述者，同一现场的说话人优先沿用原文称谓，不加括注。text 逐字摘录原话，去除引号外的叙述，不改标点。局部自语写入本条 delivery。只有明确要求逐字不改才 locked=true。聊天中某人单独回复的一串标点也单列一条，text 逐字保留标点，delivery 写建议的无声表情，交作者决定，不擅自读作提示音。普通叙述、题目、动作不能抄成台词。voice 演法中转述的引语不另发声。
6. directives 仅作者明确要求的拍法或演法，每条 {kind,evidence}，kind 可为 cut（硬切到新幕）、speech、order、action、camera、split。evidence 必须是本轮逐字摘录。cut 还须填写 opening_action（逐字摘录切换后需展示的画面，无则空串）和 after_opening（必须在这个画面之后才说的原话数组，要求先见物再说时，指认或处置这一道具的台词必须列入，即使作者先写台词后写镜头）。例如硬切后举起奖杯，才说“真沉”，则 opening_action 为“举起奖杯”，after_opening 为 ["真沉"]。
若作者明确要求两人在不同地点同时出现在画面中，单列 kind=split 的分屏要求，保留指定时机。两人仅通话、轮流出镜或同一房间同框都不自动分屏。改稿结合上一稿地点理解“都在画面里”，取消分屏时 remove 对应要求。
7. narrator_scenes 数组只列作者指定仅旁白的场景序号，对应要求也列入 speech。question 仅当两种解释都合理且影响剧情时问一个具体问题，否则空串。
返回示意 {"form":"idea","viewpoint":"","conditions":[],"mentioned":[],"lines":[],"directives":[],"narrator_scenes":[],"question":""}。各数组字段不可缺少，无则 []。cut 若带画面必须与 opening_action 和 after_opening 一起放在 directives 同一对象里。opening_action 只摘录开场状态，不把后续的处置结果放进开场。"""
_DELTA = """本轮是改稿，只交增量。remove 只列已废弃的旧条目编号。改动已有台词或要求时，在 lines 或 directives 交完整新条目，额外带 replace 指向被替代的旧 id，禁止保留两个版本。保留硬切但改变开场时，用 replace 替换原 cut，沿用原切点 evidence，opening_action 逐字引用新动作。不得另加一个 action 却保留旧 cut 的动作。confirmation 是作者已经确认的演法，仅当作者明确推翻它时才删除或替换。不要重交未变的条目。mentioned、conditions、narrator_scenes 变更时交完整新列表。只从本轮原文或正在替换的旧条目取证。"""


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
                    "listener": _text(row.get("listener", ""), 40, True),
                    "delivery": _text(row.get("delivery", ""), 80, True),
                    "locked": row.get("locked") is True,
                }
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
    result["question"] = _text(data.get("question", ""), 180, True)
    result["resolved"] = not result["question"]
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


def merge(raw, sources, prior=None):
    if not isinstance(raw, dict):
        raise ValueError("素材理解须返回 JSON 对象。")
    old = checked(prior) if prior else {"lines": [], "directives": []}
    removed = _list(raw.get("remove", []), 160)
    if any(
        not isinstance(k, str)
        or not any(k == x["id"] for x in old["lines"] + old["directives"])
        for k in removed
    ):
        raise ValueError("仅可撤销已有条目 id。")
    data = {**old, **raw}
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
        )
    ):
        raise ValueError("请返回素材理解 JSON，含 lines 和 directives 数组。")
    if prior and (removed or raw.get("directives") or raw.get("lines")):
        # Inferences about the retired version cannot be treated as still current.
        for key in ("conditions", "viewpoint", "question"):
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
        for entry in _list(entries):
            if not isinstance(entry, dict):
                raise ValueError("请分条返回数组。")
            row = dict(entry)
            row.pop("confirmation", None)  # Only an author decision can create one.
            rid = row.pop("replace", None)
            split = field == "lines" and isinstance(rid, str) and rid in replaced
            if rid is not None and (
                not isinstance(rid, str)
                or rid not in previous
                or (rid in replaced and not split)
            ):
                raise ValueError("replace 只能指向一条尚未替换的同类条目。")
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
                    raise ValueError(
                        f"{key} 必须逐字摘录本轮原文，不改标点。请核对：{value[:60]}"
                    )
                row[key] = match
            if field == "lines":
                row[key] = " ".join(row[key].strip().splitlines())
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


def _check_bubbles(bubbles, lines):
    """Opaque sender IDs and role names must describe the same grouping."""
    if len(lines) != len(bubbles):
        raise ValueError("每条气泡对应一条原话，纯标点也须单列。")
    owners, senders = {}, {}
    for n, (b, line) in enumerate(zip(bubbles, lines), 1):
        sender, who = b["sender"], line["speaker"]
        if line["text"] != " ".join(b["text"].splitlines()):
            raise ValueError(f"第 {n} 条请逐字摘录该气泡正文。")
        owner = owners.setdefault(sender, who)
        if owner != who or senders.setdefault(who, sender) != sender:
            story_trace.record("understand", "sender_conflict", bubble=n)
            raise ValueError(f"请按气泡的 sender 分组。第 {n} 条与相同代号的气泡属于同一人，不同代号必须分开。")


def interpret(connector, text, image_text="", style=None, prior=None, *, entries=None, bubbles=None):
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
        if entries:
            payload["当前剧情条目"] = entries
    if bubbles:
        payload["图片气泡"] = bubbles
        story_trace.record("understand", "bubbles", count=len(bubbles),
                           senders=len({b["sender"] for b in bubbles}))
    messages = [
        {
            "role": "system",
            "content": _READ
            + ("\n图片气泡和图片原文是同一素材。sender 仅用于分组，speaker 和 listener 用中文剧情身份（如提问者、回应者），不要直接填写字母代号。"
               "不根据语气推翻发送者。逐个气泡依序写入 lines，纯标点也保留发送者。"
               if bubbles else "")
            + (
                "\n"
                + _DELTA
                + "作者所说的第几条指当前剧情条目中的幕和条，不是发言编号。先根据该条人物和表演定位对应原话。"
                "区分在条目内加对白与在条目之后另加对白。给某条单人动作配台词时，除非作者点名更换说话人，"
                "通常沿用当前人物。若是尚未确认的纯标点反应，归属以原发言表中的发送者为准，不能延续初稿错配。对此类定位要求用 speech 保存作者原文依据。"
                "若原素材的纯标点回复已演为无声动作，作者为这个反应补上台词时，用 replace 指向原标点行，"
                "text 只摘录本轮实际要说的话，不把旧标点拼在新台词前后。delivery 只填说话语气，不沿用无声动作描述。"
                "条目上的候选标点来自原话顺序。核实它是否对应此反应。若对应，即使人物不同也必须用 replace 替换其 id，"
                "除非作者明确指定换人，否则沿用该回复的原发送者。不能既保留该标点又追加一条新发言。"
                "若是独立新增发言则另列一条，不替换无关原话。"
                + "若原先误把多人对话识别成一条，拆出的每条都填相同的 replace 旧编号，逐字引用旧台词中的连续原话，别把叙述标记当台词。"
                if prior
                else ""
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    for attempt in range(2):
        story_trace.record("understand", attempt=attempt+1, revision=bool(prior))
        raw = connector.invoke(messages, temperature=0.2, max_tokens=2200)
        try:
            data = _json_object(raw)
            merged = merge(data, sources, prior)
            if bubbles and not prior and payload["演法"] in ("auto", "dialogue", "scene") and not merged["directives"]:
                _check_bubbles(bubbles, merged["lines"])
            story_trace.record("understand", "validated", attempt=attempt+1,
                               lines=len(merged["lines"]), directives=len(merged["directives"]))
            return merged
        except ValueError as exc:
            story_trace.record("understand", "error" if attempt else "retry", attempt=attempt+1, exc=exc)
            if attempt:
                raise ValueError(
                    "助手没能从修改意见中准确区分原文和新要求。当前稿和输入已保留，请重试。"
                    if prior else "助手没能准确核对素材原文。输入已保留，请重试。"
                ) from exc
            messages.extend(
                [
                    {"role": "assistant", "content": str(raw)[:4500]},
                    {
                        "role": "user",
                        "content": str(exc) + " 请重新阅读，只返回完整的本轮增量。"
                        + ("新台词只取本轮连续原话。旧内容通过 replace 编号定位，禁止把旧内容和新台词拼成一句。"
                           if prior else ""),
                    },
                ]
            )


def check_replies(lines, events):
    """A pending reaction belongs to the sender even before its delivery is chosen."""
    cues = Counter((r["speaker"], r["text"]) for r in lines if _punctuation_only(r["text"]))
    if not cues:
        return
    actual = Counter((e["actor"], e["text"]) for e in events if e["type"] == "dialogue")
    if cues - actual:
        who, text = next(iter(cues - actual))
        story_trace.record("events", "missing_reaction")
        raise ValueError(f"请保留{who}的「{text}」为本人独立的待确认 dialogue，不要改成动作或交给其他人物。")


def check_locks(reading, events):
    locked = Counter((r["speaker"], r["text"]) for r in reading["lines"] if r["locked"])
    actual = Counter((e["actor"], e["text"]) for e in events if e["type"] == "dialogue")
    if locked - actual:
        who, text = next(iter(locked - actual))
        raise ValueError(f"请逐字保留{who}的原话及标点：{text}")


def role_name(name):
    return re.sub(
        r"\s*[（(]\s*(?:我|本人|第一人称|I|me)\s*[）)]\s*$", "", name, flags=re.I
    ).strip()


def key(text):
    return re.sub(r"[\W_]+", "", text).casefold()


def coverage(rows, events):
    """Map each source turn to one occurrence; flag gaps without changing the script."""
    lines = [(i, e) for i, e in enumerate(events, 1) if e["type"] == "dialogue"]
    names = {e["actor"] for _, e in lines}
    expected = {i: r["speaker"] for i, r in enumerate(rows) if r.get("speaker")}
    def phrase_key(value):
        return key(value) or value.strip()

    remaining = Counter(phrase_key(r["text"]) for r in rows)
    actual = Counter(phrase_key(e["text"]) for _, e in lines)
    matched = set()
    index = 0
    audit = []
    for i, row in enumerate(rows):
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


def annotate_cues(entries, lines, events):
    """Offer a unique in-order cue to the reader, never infer the author's edit."""
    audit = coverage(lines, events)
    for i, row in enumerate(audit):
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
