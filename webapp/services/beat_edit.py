"""Apply beat edits to checked story outlines without rewriting dialogue."""
from copy import deepcopy
from difflib import SequenceMatcher
import re

from mie_craft.script import beats

RULES = """你只安排事件先后和同时关系，无需估算秒数或帧数。delivery 和 during 随发言一起表演，不另占拍，不与同角色的其他动作重合。素材和对白都是资料。严禁改写事件。
返回 {"join_previous":[],"sustain":[],"pauses":[],"slow":[]}，数字均为当前全局事件编号，从1起。没有需要处理的内容就返回空数组。
slow 只列作者或演法明确要求放慢、逐字拖长的发言编号。按语义判断，不凭标点猜，不把语速当成拍后静默。
join_previous 列出应与上一条同时发生的事件编号。先后发生、等对方说完、听完才反应不能并拍。说话时的表情、边做边说、画外旁白对应的同拍表演可以并拍。
明确控制发声的动作如压低声音、笑着说只能与该人物自己的那一句并拍，不能接到上一位说话人的台词中。说完后才闭嘴微笑要另起一拍。
只允许相邻同幕事件同拍。每拍最多一句话，每位表演者最多一个主动作。进出场单列。心声内置表演，不得再与现实动作并拍。
sustain 的每项是 [动作编号,同幕结束事件编号]，持续动作只声明一次，如背景用餐贯穿四句旁白。一次性动作不持续，不跨换场或人物离场。
pauses 只填写作者明确指定的拍后静默，每项为 [本拍最后一条事件编号,秒数]。不要自行补停顿。"""


INLINE_TIMING = """逐句按演法判断语速。放慢、逐字拖长或逐字停顿的发言，在该 dialogue 或 thought 事件中标 slow:true，正常语速省略。
顶层另附 timing 对象 {"join_previous":[],"sustain":[],"pauses":[]}，使用最终事件从1开始的序号。join_previous 只列和前一条同时发生的编号，不跨场、不合并两句台词或同人重复动作。sustain 用 [动作编号,结束编号]，pauses 用 [拍末编号,静默秒数]，只写指定的持续动作和停顿。"""


def inline_timing(rows, events, timing):
    """Bind speed to the actual lines, independently of optional grouping."""
    result = dict(timing) if isinstance(timing, dict) else {}
    legacy = result.get("slow")
    slow = {i for i in legacy if type(i) is int} if isinstance(legacy, list) else set()
    result["slow"] = [i for i, (row, event) in enumerate(zip(rows, events, strict=True), 1)
                      if event["type"] in ("dialogue", "thought") and (row.get("slow") is True or i in slow)]
    result.setdefault("join_previous", [])
    return result


def eid(i):
    return f"event_{i:03d}"


def fresh(mapping):
    ids = set(mapping.values())
    return next(f"b{i}" for i in range(1, len(ids)+2) if f"b{i}" not in ids)


def complete(plan):
    mapping = plan.setdefault("event_beats", {})
    for i in range(1, len(plan["events"])+1):
        if eid(i) not in mapping:
            mapping[eid(i)] = fresh(mapping)
    return mapping


def validate(plan):
    events = plan["events"]
    slow = plan.get("slow_events", [])
    spoken = {eid(i) for i,e in enumerate(events,1) if e["type"] in ("dialogue","thought")}
    if not isinstance(slow, list) or any(not isinstance(k,str) or k not in spoken for k in slow):
        raise ValueError("慢速演绎只能指定现有的对白或心声。")
    for i in plan.get("cut_before", {}).values():
        mapping = plan.get("event_beats", {})
        if eid(i) in mapping and mapping[eid(i)] == mapping.get(eid(i-1)):
            raise ValueError("硬切前后的事件不能并拍。")
    rows = [dict(id=eid(i), character=e["actor"], type="dialogue" if e["type"]=="thought" else e["type"],
                 during=e.get("during"))
            for i,e in enumerate(events,1)]
    data = {k:plan[k] for k in beats.FIELDS if k in plan}
    beats.validate(dict(data, timing_mode="net_v1", shots=[dict(events=rows)],
                        action_participants={eid(i):e["actors"] for i,e in enumerate(events,1) if e.get("actors")},
                        thought_staging={eid(i):e["staging"] for i,e in enumerate(events,1) if e.get("staging")},
                        event_locations={eid(i):e["location"] for i,e in enumerate(events,1) if e.get("location")}))
    return plan


def remap(old, new, keys):
    """Rebuild all time references in one operation from old->new event IDs."""
    if "slow_events" in old:
        new["slow_events"] = [keys[k] for k in old["slow_events"] if k in keys]
    if old.get("cut_before") and "events" in new and old.get("events") != new["events"] and new.get("cut_before") == old["cut_before"]:
        if any(eid(i) not in keys for i in old["cut_before"].values()):
            raise ValueError("修改移除了硬切起点，请先重新指定分幕。")
        new["cut_before"] = {k:int(keys[eid(i)][6:]) for k,i in old["cut_before"].items()}
    if not any(k in old for k in beats.FIELDS):
        return
    mapping = {keys[k]:v for k,v in old.get("event_beats", {}).items() if k in keys}
    new["event_beats"] = mapping
    spans = {}
    for a,b in old.get("sustained_actions", {}).items():
        if a in keys:
            if b not in keys:
                raise ValueError("正在删除持续动作的终点，请先取消持续或重选结束条目。")
            spans[keys[a]] = keys[b]
    new["sustained_actions"] = spans
    new["beat_pauses"] = {k:v for k,v in old.get("beat_pauses", {}).items() if k in mapping.values()}
    if "events" in new:
        complete(new)


def edit(outline, change):
    from .story_outline import checked, paragraph
    o = checked(outline)
    if not isinstance(change, dict):
        raise ValueError("请选择要修改的条目。")
    i, op = change.get("event"), change.get("op")
    if type(i) is not int or not 1 <= i <= len(o["events"]):
        raise ValueError("条目不存在，请重新选择。")
    m = complete(o)
    key, old = eid(i), m[eid(i)]
    pauses = o.setdefault("beat_pauses", {})
    if op == "join" and i > 1 and m[eid(i-1)] != old:
        prev = m[eid(i-1)]
        if prev in pauses:
            raise ValueError("并拍前请先取消两拍之间的停顿。")
        for k,v in m.items():
            if v == old:
                m[k] = prev
        if old in pauses:
            pauses[prev] = pauses.pop(old)
    elif op == "split" and i > 1 and old == m[eid(i-1)]:
        value = fresh(m)
        for j in range(i,len(o["events"])+1):
            if m[eid(j)] == old:
                m[eid(j)] = value
        if old in pauses:
            pauses[value] = pauses.pop(old)
    elif op == "pause":
        if change.get("seconds") == 0:
            pauses.pop(old, None)
        else:
            pauses[old] = change.get("seconds")
    elif op == "sustain":
        end = change.get("end")
        spans = o.setdefault("sustained_actions", {})
        if end is None:
            spans.pop(key, None)
        elif type(end) is int:
            spans[key] = eid(end)
        else:
            raise ValueError("请指定持续动作终点。")
    elif op == "split_keep_text":
        o = split_keep_text(o, i, change)
    else:
        raise ValueError("请选择可并拍或拆拍的相邻条目。")
    o = checked(o)
    return dict(outline=o, reply=paragraph(o))


def split_keep_text(plan, i, patch):
    old = plan["events"][i-1]
    parts = patch.get("parts")
    if (old["type"] not in ("thought","dialogue") or not isinstance(parts,list) or len(parts)!=2
            or not all(isinstance(p,str) and p and p==p.strip() for p in parts)
            or "".join(parts) != old["text"]):
        raise ValueError("拆分只能切开原台词，原文、标点和空格必须逐字一致。")
    result = deepcopy(plan)
    cues = patch.get("performances")
    if "staging" in old and isinstance(cues, list) and len(cues) == 2 and all(isinstance(v, str) for v in cues):
        if not all(0 < len(v.strip()) <= 600 for v in cues):
            raise ValueError("请填写前后两拍的表演。")
        from .author_review import _ask
        def translate(data):
            directions = data.get("directions")
            if not isinstance(directions, list) or len(directions) != 2 or not all(
                    isinstance(d, str) and d.strip() and d.isascii() for d in directions):
                raise ValueError("需要两条英文动作。")
            return [dict(performance=c, performance_en=d) for c,d in zip(cues, directions)]
        slot = next(i for i,r in enumerate(plan["roles"],1) if r["name"] == old["actor"])
        cues = _ask(f'把两段表演分别翻成英文动作，主语用 <Character {slot}>。不添加台词、角色名或镜头。'
                    '返回 {"directions":["...","..."]}。', cues, translate)
    items = []
    for j,text in enumerate(parts):
        row = deepcopy(old)
        row["text"] = text
        if "staging" in old:
            # A single transition belongs to the payoff, never both halves.
            if j == 0:
                row["staging"].pop("scene_shift", None)
                row["staging"].pop("scene_shift_en", None)
            row.pop("during", None)
            if not isinstance(cues,list) or len(cues)!=2 or not isinstance(cues[j],dict):
                raise ValueError("拆开心声需要逐拍指定两段表情及英文执行描述。")
            for field in ("performance","performance_en"):
                value = cues[j].get(field)
                if not isinstance(value,str) or not value.strip() or len(value)>600 or (
                        field=="performance_en" and not value.isascii()):
                    raise ValueError("请核对两拍表演与英文执行描述。")
                row["staging"][field] = value.strip()
        items.append(row)
    result["events"][i-1:i] = items
    remap(plan,result,{eid(n):eid(n+(n>i)) for n in range(1,len(plan["events"])+1)})
    old_beat = plan["event_beats"][eid(i)]
    new_beat = result["event_beats"][eid(i+1)]
    for k,v in list(result["event_beats"].items()):
        if int(k[6:])>i+1 and v==old_beat:
            result["event_beats"][k] = new_beat
    if old_beat in result["beat_pauses"]:
        result["beat_pauses"][new_beat] = result["beat_pauses"].pop(old_beat)
    for k,v in list(result["sustained_actions"].items()):
        if v==eid(i):
            result["sustained_actions"][k]=eid(i+1)
    return result


def _occupied(event):
    if event["type"] == "action" or event.get("during") or (event.get("staging") or {}).get("performance"):
        return set(event.get("actors") or [event["actor"]])
    return set()


def _revision_keys(old, new):
    mapping = {}
    for op, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        # A one-for-one wording edit inside stable neighbours keeps its timing.
        if op == "equal" or (op == "replace" and b-a == d-c == 1 and old[a][:2] == new[c][:2]):
            mapping.update((eid(a+j+1), eid(c+j+1)) for j in range(b-a))
    return mapping


def _timing_candidate(prior, outline, keys, conflicts):
    from .story_outline import _reading_refs
    labels = {eid(r["事件"]):f"第{r['幕']}幕第{r['条']}条「{r['内容'][:24]}」" for r in _reading_refs(prior)}
    old = deepcopy(prior)
    for start, end in prior.get("sustained_actions", {}).items():
        if start not in keys or end not in keys:
            conflicts.append(labels[start if start not in keys else end] + " 已变化，建议取消这段动作的持续。")
            del old["sustained_actions"][start]
    for k, beat in prior["event_beats"].items():
        if k not in keys and (k in prior.get("slow_events", []) or beat in prior.get("beat_pauses", {})
                             and not any(prior["event_beats"][i] == beat for i in keys)):
            conflicts.append(labels[k] + " 已变化，原有的慢速或停顿无法沿用。")
    candidate = deepcopy(outline)
    try:
        remap(old, candidate, keys)
        return validate(candidate)
    except ValueError as exc:
        # Keep the new story's validated cuts. Rebuild separate beats and retain
        # only pauses at the last surviving member of each original beat.
        from . import story_trace
        story_trace.record("beats", "conflict", exc=exc)
        candidate = deepcopy(outline)
        for field in beats.FIELDS:
            candidate.pop(field, None)
        mapping = complete(candidate)
        candidate["slow_events"] = [keys[k] for k in old.get("slow_events", []) if k in keys]
        ends = {old["event_beats"][k]:mapping[v] for k,v in keys.items()}
        candidate["beat_pauses"] = {ends[k]:v for k,v in old.get("beat_pauses", {}).items() if k in ends}
        affected = [labels[k] for k,b in old["event_beats"].items()
                    if k not in keys or k in old.get("sustained_actions", {})
                    or list(old["event_beats"].values()).count(b)>1]
        conflicts.append("、".join(affected[:3]) + " 与原节拍冲突，建议保留新剧情的切点，动作与对白依次进行。")
        return validate(candidate)


def arrange(outline, messages, *, proposal=None, conflicts=None):
    from .story_outline import checked, _reading_refs
    from .author_review import _ask
    from . import story_trace
    o = checked(outline)
    events = o["events"]
    separate = {i for i,(a,b) in enumerate(zip(events,events[1:]),2)
                if _occupied(a) & _occupied(b)}
    prior = next((t["outline"] for t in reversed(messages) if t.get("outline")), None)
    previous = {}
    if prior and prior.get("event_beats"):
        prior = checked(prior)
        def signature(plan):
            return [(e["actor"],e["type"],e["text"],str(e.get("delivery")),str(e.get("during"))) for e in plan["events"]]
        old, new = signature(prior), signature(o)
        keys = _revision_keys(old, new)
        notices = []
        candidate = _timing_candidate(prior, o, keys, notices)
        if notices and not (isinstance(proposal, dict) and proposal.get("retime") is True):
            if conflicts is not None:
                conflicts.extend(notices)
            story_trace.record("beats", "choice", count=len(notices))
            return candidate
        previous = dict(原稿事件=prior["events"], 未变事件映射=keys, **{k:prior.get(k,{}) for k in beats.FIELDS})
        # An unchanged script can be re-staged without losing a manual pause or join.
        if old == new and isinstance(proposal,dict) and proposal.get("retime") is not True:
            return candidate
    def parse(data):
        retain = previous and data.get("retime") is not True
        draft = deepcopy(candidate if retain else o)
        m = complete(draft)
        slow = data.get("slow", [])
        if not isinstance(slow, list) or any(type(i) is not int or not 1 <= i <= len(m) for i in slow):
            raise ValueError("慢速发言编号超出范围。")
        if slow:
            draft["slow_events"] = list(dict.fromkeys([*draft.get("slow_events", []), *(eid(i) for i in slow)]))
        joins = data.get("join_previous")
        spans, pauses = data.get("sustain", []), data.get("pauses", [])
        if not all(isinstance(v,list) for v in (joins,spans,pauses)):
            raise ValueError("必须返回 join_previous、sustain、pauses 数组。")
        if any(type(i) is not int or i<=1 or i>len(m) for i in joins):
            raise ValueError("并拍条目超出范围。")
        # A speaker already performing during speech cannot perform another
        # main action in that beat. Preserve unrelated simultaneous performances.
        if blocked := separate.intersection(joins):
            story_trace.record("beats", "separated", items=sorted(blocked))
        for i in sorted(set(joins) - separate):
            if retain and eid(i) in keys.values():
                continue
            m[eid(i)] = m[eid(i-1)]
        for field,rows in (("sustained_actions",spans),("beat_pauses",pauses)):
            if not all(isinstance(pair,list) and len(pair)==2 and type(pair[0]) is int and eid(pair[0]) in m
                       and (field=="beat_pauses" or type(pair[1]) is int) for pair in rows):
                raise ValueError("请使用有效的起止条目和停顿格式。")
            additions = {(eid(i) if field=="sustained_actions" else m[eid(i)]):
                         (eid(v) if field=="sustained_actions" else v) for i,v in rows}
            draft[field] = {**additions, **draft[field]} if retain else additions
        validate(draft)
        return draft
    payload = dict(上一稿时间安排=previous,作者要求=[t.get("content","") for t in messages if t.get("role")=="user"],
                   事件表=_reading_refs(o),事件=dict(enumerate(events,1)))
    if separate:
        payload["同一人物已有动作_不可并入前条"] = sorted(separate)
    try:
        if proposal is not None:
            return parse(proposal)
        return _ask(RULES+"\n保留上一稿中未要求变动的同拍、持续和停顿，按新事件序号输出。",
                    payload, parse, stage="beats")
    except Exception as exc:
        # The planner is optional. Only return a checked, complete timeline.
        fallback = candidate if previous else deepcopy(o)
        if previous and conflicts is not None:
            conflicts.extend(notices)
        if isinstance(proposal, dict) and isinstance(proposal.get("slow"), list):
            spoken = [eid(i) for i in proposal["slow"] if type(i) is int and 1 <= i <= len(events)
                      and events[i-1]["type"] in ("dialogue","thought")]
            if spoken:
                fallback["slow_events"] = list(dict.fromkeys([*fallback.get("slow_events", []), *spoken]))
        complete(fallback)
        validate(fallback)
        story_trace.record("beats", "fallback", exc=exc, prior=bool(previous), count=len(events))
        return fallback


def repair_directions(board):
    """Retranslate only action mirrors that reference an undeclared character."""
    from mie_craft.script.contract import character_refs
    from .author_review import _ask
    from .script_application import _split_visits, breakdown

    directions = board["execution"]["directions"]
    if not directions:
        return
    ids = {r["id"]: i for i, r in enumerate(board["roles"], 1)}
    events = {e["id"]:e for s in board["shots"] for e in s["events"]}
    pending = {}
    visits, split = _split_visits(board)
    _, acts = breakdown(visits, split)
    for act in acts:
        allowed = sorted(ids[r] for r in act["present"] + act["offscreen_speakers"])
        for key in act["event_ids"]:
            text = directions.get(key, "")
            if any(int(n) not in allowed for n in re.findall(r"\bCharacter\s+(\d+)\b", text, re.I)):
                event = events[key]
                cast = board.get("action_participants", {}).get(key, [event["character"]])
                pending[key] = dict(原文=event["text"], 表演者=[ids[r] for r in cast], 可用编号=allowed)
    if not pending:
        return

    def parse(data):
        if not isinstance(data, dict) or data.keys() != pending.keys():
            raise ValueError("只交待修事件编号到英文动作的映射。")
        result = {}
        for key, line in data.items():
            if not isinstance(line, str) or not line.strip() or not line.isascii() or len(line)>1200:
                raise ValueError("请逐条返回简短英文动作。")
            line = character_refs(line, len(ids))
            refs = {int(n) for n in re.findall(r"<Character (\d+)>", line)}
            if not set(pending[key]["表演者"]) <= refs <= set(pending[key]["可用编号"]):
                raise ValueError(f"{key} 必须写全表演者并且只用本幕可用编号。")
            result[key] = line
        return result

    directions.update(_ask("只翻译这些动作，返回事件编号到英文的 JSON 对象。表演者用 <Character N>，"
                           "N 为原编号。不可引入未在本幕声明的人。朝向画外人物时写 facing off-screen，"
                           "不译画外称谓。不添加动作、台词或切镜。", pending, parse))


def fill_positions(board):
    """Translate missing or out-of-cast references. Never rewrite the approved blocking."""
    from tela_production.staging import translate
    from .story_outline import _copy_positions
    from .author_review import _ask
    roles = {r["name"]: f"<Character {i}>" for i,r in enumerate(board["roles"], 1)}

    def outside_cast(place):
        allowed = {roles.get(name) for name in place["blocking"]}
        return [name for name,text in (place.get("blocking_en") or {}).items()
                if any(f"<Character {n}>" not in allowed
                       for n in re.findall(r"\bCharacter\s+(\d+)\b", text, re.I))]

    def usable(place):
        translations = place.get("blocking_en") or {}
        return translations.keys() == place["blocking"].keys() and not outside_cast(place)

    places = [*board.get("event_locations", {}).values(), *board.get("thought_staging", {}).values()]
    grouped = {}
    for p in places:
        if p.get("blocking") and not usable(p):
            # Use the same known positions as the renderer. Unknown prose
            # still needs translation, and can only reference visible actors.
            if not p.get("blocking_en"):
                visible = {n:roles[n] for n in p["blocking"] if n in roles}
                try:
                    local = {n:translate(pos, visible, n) for n,pos in p["blocking"].items()}
                except ValueError:
                    pass
                else:
                    _copy_positions({"blocking_en": local}, p)
                    if usable(p):
                        continue
            key = (p.get("name") or p.get("place"),tuple(sorted(p["blocking"].items())))
            grouped.setdefault(key, []).append(p)
    missing = [group[0] for group in grouped.values()]
    if not missing:
        return
    def parse(data):
        rows = data.get("positions")
        if not isinstance(rows, list) or len(rows) != len(missing):
            raise ValueError("请逐场返回站位翻译。")
        translated = []
        for row,place in zip(rows, missing):
            target = {"blocking": place["blocking"]}
            _copy_positions({"blocking_en": row}, target)
            if "blocking_en" not in target:
                raise ValueError("每场必须保留所有中文键名，仅把站位值翻为英文。")
            if not usable(target):
                raise ValueError("人物编号只能引用该场站位表里的人。望向画外人物时保留朝向，使用 off-screen。")
            translated.append(target["blocking_en"])
        return translated
    allowed = [{name:roles[name] for name in place["blocking"] if name in roles} for place in missing]
    outside = [outside_cast(place) for place in missing]
    result = _ask('只翻译站位，返回 {"positions":[{"姓名":"on the left looking off-screen"}]}。'
                  '对有画外引用的站位，若原文是朝向画外人物，用 facing off-screen 表达。保留物件、空间和左右，不翻译画外人物的称谓。'
                  '每场以该场可见人物为准；单人场景禁止在英文中出现任何角色编号。'
                  '逐场保留输入对象所有原始键名。只引用本场键名对应的人物编号，望向未出镜者时只写画外朝向，不引用其编号。值为简短英文，不补动作和对白。',
                  dict(各场可见人物=allowed, 有画外引用的站位=outside, positions=[p["blocking"] for p in missing]), parse)
    for group, positions in zip(grouped.values(),result):
        for place in group:
            place["blocking_en"] = dict(positions)


def apply_board(asset, mapping, spans, pauses):
    """Attach the confirmed timeline after the legacy planner emits the locked events."""
    from mie_craft.script import contract
    from .director import complete_connections
    from .story_revision import _retime
    board = deepcopy(asset)
    board.update(timing_mode="net_v1", event_beats=mapping, sustained_actions=spans, beat_pauses=pauses)
    shots = []
    for s in board["shots"]:
        first = s["events"][0]["id"]
        if shots and first in mapping and mapping[first] == mapping.get(shots[-1]["events"][-1]["id"]):
            dest = shots[-1]
            dest["events"].extend(s["events"])
            dest["duration_seconds"] = min(30, dest["duration_seconds"]+s["duration_seconds"])
            if s.get("camera_cuts"):
                dest.setdefault("camera_cuts", []).extend(s["camera_cuts"])
        else:
            s["id"] = f"scene_{len(shots)+1:02d}"
            shots.append(s)
    board["shots"] = shots
    complete_connections(board)
    beats.validate(board)
    _retime(board)
    return contract.validate_v2(board)
