"""Assess the exact application and compiled sampling plan, without a web server."""
import re

from .reference_prompt import MIN_SAMPLE_FRAMES, frame_advice
from .takes import digest

WEB_SEED = 192614

# Only an adjacent delivery cue by the speaker can share the line's time.
# Keep independent movement, explicit pauses, entrances and exits as beats.
_DIRECTION = re.compile(
    r"(?:以|用|故意|特意|刻意|改用|压低|提高|放慢|加快|不|直接|继续|保持|带着)*"
    r"(?:[\u3400-\u9fff]{0,5}的)?(?:语气|语调|语速|口吻|音量|嗓音|声音|声线|方言|普通话|口音|轻声|低声|大声|小声)"
    r"(?:继续|平静|温和|缓慢|激动|冷淡|轻柔|冷静|急促|地|着|说话|说|问|回答|回应|追问|发问|反问|解释|道)*[。！]?"
    r"|speaks? (?:softly|quietly|in a .+? tone)\.?", re.I)
_MOVEMENT = re.compile(
    r"停顿|沉默|等待|等了|顿了|片刻|几秒|秒钟|随后|接着|然后|之后|先|再|"
    r"走|跑|转身|转头|抬|放下|拿起|递|伸手|起身|坐下|跳|开门|关门|"
    r"\b(?:pause|wait|then|walk|turn|stand|raise|pick up)\w*\b", re.I)
_POSE = re.compile(r"(?:(?:面向|对着|看着|望着|面对|盯着)[^，。！？、,]{1,12}[，,]?)?"
                   r"(?:神情|神色|表情|神态|面色|一脸|面带)[^，。！？、,]{1,8}[。！]?")


def _with_line(events, i):
    event = events[i]
    if event["type"] != "action" or i+1 >= len(events):
        return False
    following = events[i+1]
    if following["type"] != "dialogue" or following["character"] != event["character"]:
        return False
    text = event["text"].strip()
    if _MOVEMENT.search(text):
        return False
    return bool(_POSE.fullmatch(text) or _DIRECTION.fullmatch(text))


def estimate(shot, participants=None, asset=None, *, rate=5.5):
    from mie_craft.script import contract
    if asset and asset.get("timing_mode") == "net_v1":
        return contract.estimate_shot_seconds(shot, rate=rate, beat_seconds=1.2, travel_seconds=2, asset=asset)
    events = shot["events"]
    serial = [e for i, e in enumerate(events)
              if len((participants or {}).get(e["id"], ())) > 1 or not _with_line(events, i)]
    return contract.estimate_shot_seconds(dict(shot, events=serial), rate=rate,
                                          beat_seconds=1.2, travel_seconds=2.0)


def _groups(board, shot):
    events = shot["events"]
    if board.get("timing_mode") == "net_v1":
        from mie_craft.script.beats import groups
        yield from groups(events, board.get("event_beats", {}))
        return
    # Preserve the legacy exception for a delivery cue adjacent to its line.
    participants = board.get("action_participants", {})
    pending = []
    for i, event in enumerate(events):
        pending.append(event)
        if len(participants.get(event["id"], ())) <= 1 and _with_line(events, i):
            continue
        yield None, pending
        pending = []


def _beat_duration(board, part, slow_events):
    directed = any(e["id"] in (slow_events or ()) for e in part["events"])
    return estimate(part, board.get("action_participants"), board, rate=4. if directed else 5.5)


def performance_seconds(board, shot, slow_events=()):
    """Preserve unrounded durations through frame allocation and final budget checks."""
    if not slow_events:
        return estimate(shot, board.get("action_participants"), board)
    return sum(_beat_duration(board, dict(shot, events=items), slow_events)
               for _, items in _groups(board, shot))


def pacing(board, shots, seconds, *, slow_events=()):
    """Estimates for the director, never timestamps or sampling instructions."""
    beats = []
    total = slow = 0.
    participants = board.get("action_participants")
    lines = 0
    tail = 0.
    for shot in shots:
        for key, items in _groups(board, shot):
            part = dict(shot, events=items)
            duration = _beat_duration(board, part, slow_events)
            total += duration
            slow += estimate(part, participants, board, rate=4.)
            has_line = any(e["type"] == "dialogue" for e in items)
            lines += int(has_line)
            if has_line:
                tail = 0.
            elif lines and any(e["type"] == "action" for e in items):
                tail += duration
            beats.append(dict(event_ids=[e["id"] for e in items], seconds=round(duration, 3),
                              pause=board.get("beat_pauses", {}).get(key, 0)))
    note = ""
    spacious = lines >= 2 and seconds - slow > max(2., .20 * slow)
    if total > seconds + 1e-9:
        note = "按指定语速可能容纳不下。" if slow_events else "按常规语速可能容纳不下。"
    elif lines and seconds - total < .5:
        note = "余量偏小，请回听末句。"
    elif spacious:
        note = f"比慢速估算多 {seconds-slow:.2f} 秒，留意句间空档。刻意留白可保留。"
    if tail:
        note += f"估时已含末句后 {tail:.2f} 秒的动作，预览时请核对末拍动作是否演完。"
    return dict(seconds=round(seconds, 3), estimated_seconds=round(total, 3),
                slow_seconds=round(slow, 3), tail_seconds=round(tail, 3), beats=beats, note=note, spacious=spacious)



_SITTING = re.compile(r"坐(?:着|在|于|姿)|端坐|落座于|\b(?:sitting|seated|sits)\b", re.I)
_STANDING = re.compile(r"站(?:着|在|于|立|姿)|直立|\b(?:standing|stands)\b", re.I)
_MOVE = re.compile(r"起身|站起|坐下|坐到|起立|落座|走到|走向|移步|站了起来|坐了下来|"
                   r"\b(?:gets? up|stands? up|standing up|sits? down|sitting down|walk\w*|rises?|rising)\b", re.I)


def posture_conflict(positions, actions):
    def poses(parts):
        return {i for i, pattern in enumerate((_SITTING, _STANDING))
                if any(pattern.search(s) for s in parts)}
    if any(_MOVE.search(s) for s in actions):
        return False
    start, performed = poses(positions), poses(actions)
    return bool(start and performed and len(start | performed) > 1)


def _staging(board, act, events, shot, flag):
    names = {r["id"]:r["name"] for r in board["roles"]}
    directions = board["execution"]["directions"]
    # Opening posture remains relevant through dialogue and stationary group
    # beats, until this actor moves, enters/exits or has a first solo action.
    finished = set()
    for event in events:
        rid, eid = event["character"], event["id"]
        if event["type"] == "enter" and not shot.get("frame_locks", {}).get("first_frame"):
            flag("entry", f"{names[rid]}需要入场。若入场过程很重要，可选一张尚未出现该角色的首帧。", [eid])
        if event["type"] in ("enter", "exit"):
            finished.add(rid)
            continue
        if event["type"] != "action":
            during = event.get("during") or {}
            if any(_MOVE.search(during.get(k, "")) for k in ("text", "en")):
                finished.add(rid)
            continue
        actions = [event["text"], directions.get(eid, "")]
        actors = board.get("action_participants", {}).get(eid, [rid])
        if len(actors) > 1:
            if any(_MOVE.search(s) for s in actions):
                finished.update(actors)
            continue
        if rid in finished:
            continue
        finished.add(rid)
        positions = [act.get(k, {}).get(rid, "") for k in ("blocking","blocking_en")]
        if posture_conflict(positions, actions):
            flag("posture", f"{names[rid]}开场站位与第 {act['event_ids'].index(eid)+1} 条动作的站坐姿势可能冲突，请核对中英文描述。", [eid])


def _visuals(document, act, shot, events, i):
    rows = []
    for b in document.get("bindings", []):
        kind, asset = b["kind"], b.get("asset_id")
        if not asset or kind not in ("scene", "composition", "first_frame", "last_frame"):
            continue
        if b.get("shot_id") and b["shot_id"] not in act["shot_ids"]:
            continue
        if b.get("scene_id") and b["scene_id"] != act["scene_id"]:
            continue
        if kind.endswith("_frame"):
            if shot.get("frame_locks", {}).get(kind) != asset:
                continue
        elif asset not in shot["references"]["pictures"]:
            continue
        if any(r["kind"] == kind and r["asset_id"] == asset for r in rows):
            continue
        actions = [e["text"] if e["type"] != "dialogue" else e.get("during", {}).get("text")
                   for e in events]
        conditions = "；".join(a for a in actions if a)
        key = digest([act["id"], kind, asset, b.get("media_sha256"), act.get("blocking"),
                      act.get("blocking_en"), events, shot["prompt"]])
        rows.append(dict(key=key, kind=kind, asset_id=asset, act=i, actions=conditions))
    return rows


def assess(document, plan):
    board = document["script"]
    shots = {s["id"]: s for s in board["shots"]}
    checks, rows, visuals = [], [], []
    unchecked = {}
    for binding in document.get("bindings", []):
        if binding.get("source") and binding.get("asset_id") and not binding.get("media_sha256"):
            kind = {"voice": "voices", "video": "videos"}.get(binding["kind"], "pictures")
            unchecked[kind, binding["asset_id"]] = binding["slot_id"]
    for i, (act, shot) in enumerate(zip(document["acts"], plan["shots"], strict=True), 1):
        parts = [shots[s] for s in act["shot_ids"]]
        if shot["id"] != parts[0]["id"]:
            raise ValueError(f"第 {i} 幕的制作计划与剧本不符")
        frames = shot["length"] - shot["context_length"]
        seconds = frames / 24
        need = sum(performance_seconds(board, s, document.get("slow_events")) for s in parts)
        budget = pacing(board, parts, seconds, slow_events=document.get("slow_events"))
        rows.append(dict(id=shot["id"], seed=shot["seed"], frames=frames,
                         raw_frames=shot["length"], **budget))

        def flag(code, message, event_ids=None):
            checks.append(dict(act=i, code=code, message=message,
                               event_ids=event_ids or act["event_ids"]))

        events = [e for part in parts for e in part["events"]]
        _staging(board, act, events, shot, flag)
        if unchecked:
            used = {(k, v) for k, ids in shot["references"].items() for v in ids}
            used.update(("pictures", v) for v in shot.get("frame_locks", {}).values())
            slots = sorted(unchecked[key] for key in used.intersection(unchecked))
            if slots:
                flag("media_unverified", "旧绑定缺少确认时的摘要，素材内容未校验。请重新选择并确认素材。"
                     + "、".join(slots))
        visuals.extend(_visuals(document, act, shot, events, i))
        advice = frame_advice(shot["length"])
        if advice:
            flag("frame_range", advice)
        if need > seconds + 1e-9:
            travel = [e["id"] for s in parts for e in s["events"] if e["type"] in ("enter","exit")]
            flag("budget", f"交付 {seconds:.2f} 秒，台词和动作预计需要 {need:.2f} 秒。"
                 + ("请优先留足关键对白和反应，视剧情需要安排进出场。" if travel else "请核对语速和表演节奏。"), travel)
        elif budget["spacious"]:
            flag("spacing", budget["note"])
    report = dict(plan_sha256=digest(plan), delivered_frames=sum(r["frames"] for r in rows),
                  target_seconds=board.get("target_duration_seconds"), acts=rows, checks=checks, visuals=visuals)
    report["review_id"] = digest([report, document.get("bindings", [])])
    # Display-only grouping and capacity must not invalidate approved takes.
    report["short_visits"] = [i for i, row in enumerate(rows, 1) if row["raw_frames"] < MIN_SAMPLE_FRAMES]
    from .timeline import decode_budget
    report["decode"] = decode_budget(plan["shots"])
    return report


def origin(plan):
    """Diagnostic fields stay out of the sampler and do not affect take identities."""
    rows = []
    for shot in plan["shots"]:
        row = {key: shot.get(key) for key in ("id", "length", "seed", "context_length",
                                              "audio_context_length", "continue_from", "references", "frame_locks")}
        row["prompt"] = digest(shot.get("prompt"))
        rows.append(row)
    return dict(version=1, plan_sha256=digest(plan), shots=rows)


def check_origin(plan, collection, required=False):
    source = collection.get("h3_origin") if isinstance(collection, dict) else None
    if source is None:
        if required:
            raise ValueError("计划未校验，请将同一剧本节点的计划和素材集合同时接入一采。")
        return False
    if not isinstance(source, dict) or source.get("version") != 1 or not source.get("plan_sha256"):
        raise ValueError("计划来源标记无效，请重新导出。")
    if source["plan_sha256"] == digest(plan):
        return True
    msg = "计划与素材来源不一致，请重新连接同一版剧本。"
    expected = source.get("shots")
    if isinstance(expected, list) and isinstance(plan, dict) and isinstance(plan.get("shots"), list):
        if len(expected) != len(plan["shots"]):
            raise ValueError(f"{msg} 幕数应为 {len(expected)}，实收 {len(plan['shots'])}")
        if all(isinstance(s, dict) for s in expected + plan["shots"]):
            for before, after in zip(expected, origin(plan)["shots"]):
                for key in after:
                    if before.get(key) != after[key]:
                        raise ValueError(f"{msg} {before.get('id')} {key} 应为 {str(before.get(key))[:96]}，"
                                         f"实收 {str(after[key])[:96]}")
    raise ValueError(msg + " 请核对全局提示词或其他采样参数。")
