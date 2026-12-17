"""Review the default production path without loading models or saving plans."""
from __future__ import annotations

import hashlib
import re

from mie_craft.script import contract
from tela_production.application import timing_for_act

# These depend on a particular render plan. The shared V2 warnings assume
# that every shot after the first consumes a history prefix.
_PLAN_TAGS = (
    "duration pinned at the feasibility floor", "shot budget at the floor",
    "speech and action budget too tight", "single-speaker continuation clip",
    "text-only crowds", "shouting delivery", "long same-speaker burst",
)
_TIGHT = "speech and action budget too tight for a slow delivery"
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
_REACTION = re.compile(r"不解|疑惑|惊讶|愣住|错愕|困惑|诧异|茫然|反应|puzzled|confused|surprised", re.I)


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


def estimate(shot, participants=None, asset=None):
    if asset and asset.get("timing_mode") == "net_v1":
        return contract.estimate_shot_seconds(shot, rate=5.5, beat_seconds=1.2, travel_seconds=2, asset=asset)
    events = shot["events"]
    serial = [e for i, e in enumerate(events)
              if len((participants or {}).get(e["id"], ())) > 1 or not _with_line(events, i)]
    return contract.estimate_shot_seconds(dict(shot, events=serial), rate=5.5,
                                          beat_seconds=1.2, travel_seconds=2.0)


def _plan_warning(text):
    tag = text.rpartition("·")[2].strip()
    return any(tag.startswith(prefix) for prefix in _PLAN_TAGS)


def draft_notes(notes):
    """Keep editorial feedback, but leave timing and transitions to live validation."""
    return [n for n in notes if not isinstance(n, str) or not _plan_warning(n)]


def review(board, *, include_delivery=False):
    """Input is a validated V2 board. Only 'warnings' can enter automatic repair."""
    from webapp.services.script_application import describe
    warnings = draft_notes(contract.storyboard_warnings(board))
    notes = []
    review_data = dict(warnings=warnings, notes=notes, delivered_frames=None)
    try:
        draft = describe(board)
    except ValueError as exc:
        notes.append(f"暂时无法计算制作时长，{exc}")
        return review_data
    if include_delivery:
        from webapp.services.script_delivery import delivery
        review_data["delivery"] = delivery(draft)
    if any(a["duration_seconds"] is None for a in draft["acts"]):
        notes.append("有分镜跨越多个场景，请到应用剧本页确认拆分后的每幕时长。")
        return review_data
    shots = {s["id"]:s for s in draft["script"]["shots"]}
    total = 0
    for i, act in enumerate(draft["acts"]):
        try:
            timing = timing_for_act(act, i == 0)
        except ValueError:
            notes.append(f"第 {i+1} 幕无法按当前时长编排，请拆分或调整时长。")
            return review_data
        frames = timing["length"] - timing["context_length"]
        total += frames
        # The sampler shares time across camera changes. A line can finish
        # close to the cut without being clipped. Only actual budget deficits
        # belong in the automatic duration repair queue.
        needs = {sid: estimate(shots[sid], board.get("action_participants"), board)
                 for sid in act["shot_ids"]}
        deficit = sum(needs.values()) > frames / 24 + 1e-9
        rows = [e for sid in act["shot_ids"] for e in shots[sid]["events"]]
        dialogue = [e for e in rows if e["type"] == "dialogue"]
        if dialogue and not deficit and frames / 24 - sum(needs.values()) < 0.5:
            notes.append(f"第 {i+1} 幕请回听末句。发音完整、听感自然即可，无需额外留白。")
        if len(dialogue) >= 5 and len({e["character"] for e in dialogue}) == 1:
            notes.append(f"第 {i+1} 幕同一人连续发言，请核对末句归属和漏词，优先保留连贯表演。")
        for sid in act["shot_ids"]:
            shot = shots[sid]
            # A merged act shares a single frame-grid rounding, not one per cut.
            share = shot["duration_seconds"] / act["duration_seconds"]
            seconds = frames / 24 * share
            need = needs[sid]
            lines = [e for e in shot["events"] if e["type"] == "dialogue"]
            if deficit and seconds + 1e-9 < need:
                warnings.append(f"{sid} 按制作计划约 {seconds:.2f} 秒，台词与独立动作预计需要 {need:.2f} 秒，"
                                f"本段预计容纳不下，请核对实际语速和动作。 · {_TIGHT}")
            elif (len(lines) == 1 and len(lines[0]["text"].strip()) <= 4
                  and any(c.isalnum() for c in lines[0]["text"])
                  and seconds >= need + 2.5 and len(shot["events"]) <= 2
                  and any(e["type"] == "action" and _REACTION.search(e["text"]) for e in shot["events"])):
                notes.append(f"第 {int(sid.split('_')[1])} 镜只有一句「{lines[0]['text']}」，"
                             f"分配约 {seconds:.2f} 秒。若无需长停顿，可缩短反应镜头。")
    review_data["delivered_frames"] = total
    if abs(total/24 - board["target_duration_seconds"]) >= 0.5:
        notes.append(f"剧本目标 {board['target_duration_seconds']:g} 秒，按当前分幕和剪点预计成片 {total/24:g} 秒。")
    return review_data


def storyboard_warnings(board):
    return review(board)["warnings"]


def shared_voice_notes(draft):
    """Compare the selected audio bytes across speaking roles, including local overrides."""
    from webapp.services import application_media, library
    choices = {(b["role_id"], b.get("shot_id")): b for b in draft["bindings"] if b["kind"] == "voice"}
    if len({role for role, _ in choices}) < 2:
        return []
    names = {r["id"]:r["name"] for r in draft["script"]["roles"]}
    events = {e["id"]:e for shot in draft["script"]["shots"] for e in shot["events"]}
    hashes, groups = {}, {}
    for act in draft["acts"]:
        for eid in act["event_ids"]:
            event = events[eid]
            if event["type"] != "dialogue":
                continue
            role = event["character"]
            item = choices.get((role, act["shot_ids"][0]), choices.get((role, None)))
            if not item or item.get("status") != "ready" or not item.get("source"):
                continue
            src = item["source"]
            key = item["slot_id"]
            if key not in hashes:
                try:
                    if src["kind"] == "character":
                        path = library.character_audio_file(src["name"], src.get("index", 0))
                    elif src["kind"] == "input_audio":
                        path = application_media.media_path(src["ref"], True)
                    else:
                        continue
                    with path.open("rb") as stream:
                        h = hashlib.sha256()
                        for chunk in iter(lambda: stream.read(131072), b""):
                            h.update(chunk)
                        hashes[key] = h.digest()
                except (ValueError, OSError, IndexError):
                    continue  # Missing media is validated separately.
            groups.setdefault(hashes[key], {})[role] = names[role] + "（" + src.get("name", "导入音频") + "）"
    return ["、".join(group.values()) + "使用了完全相同的声样。若需不同音色，请更换其中一份。"
            for group in groups.values() if len(group) > 1]


def profile_gaps(draft):
    """Optional defaults for a legacy script, evaluated per effective shot binding."""
    script = draft["script"]
    execution = script.get("execution", {})
    names = {r["id"]:r["name"] for r in script["roles"]}
    rows = {b["slot_id"]:b for b in draft["bindings"]}
    events = {e["id"]:e for s in script["shots"] for e in s["events"]}
    gaps = {}
    def add(key, role, kind, i, figure=False):
        gap = gaps.setdefault((key,role),dict(slot_id=key,role_id=role,name=names[role],
                                              kind=kind,figure=figure,acts=[]))
        gap["acts"].append(i)
    for i,act in enumerate(draft["acts"],1):
        sid = act["shot_ids"][0]
        layout = rows.get("layout:"+sid)
        if layout is None:
            key = next((s["slot_id"] for s in draft["slots"] if s["kind"]=="composition"
                        and s.get("scene_id") and i in s["acts"]), "")
            layout = rows.get(key, {})
        for role in act["present"]:
            key = "portrait:"+role
            item = rows.get(key, {})
            if item.get("status")=="ready":
                continue
            if role in layout.get("figures", {}):
                if not layout.get("figure_appearances", {}).get(role):
                    add(layout["slot_id"],role,"portrait",i,True)
            elif not execution.get("character_designs", {}).get(role):
                add(key, role, "portrait", i)
        for role in dict.fromkeys(events[k]["character"] for k in act["event_ids"]
                                  if events[k]["type"]=="dialogue"):
            base = "voice:"+role
            key = base+":"+sid if base+":"+sid in rows else base
            if rows.get(key, {}).get("status")!="ready" and not execution.get("voices", {}).get(role):
                add(key,role,"voice",i)
    return list(gaps.values())


def application_notes(draft):
    """Non-blocking staging suggestions. Check actual bindings, not cast size alone."""
    ready = {b["slot_id"] for b in draft["bindings"] if b["status"] == "ready" and b.get("mode")!="text"}
    scenes = {s["id"]:s for s in draft["scenes"]}
    notes = shared_voice_notes(draft)
    for item in draft["bindings"]:
        if item["kind"] != "portrait" or item["status"] != "ready":
            continue
        text = item.get("identity_en", "")
        if any(re.search(r"\b(?:bracelet|bangle|wristband|wristwatch|anklet|earring|eyepatch)\b", part, re.I)
               and not re.search(r"\b(?:left|right|both|each|pair)\b", part, re.I)
               for part in re.split(r"[.;]|(?:,\s*|\s+and\s+)(?=(?:and )?(?:an?|one|another|the)\b)", text, flags=re.I)):
            role = next(r["name"] for r in draft["script"]["roles"] if r["id"] == item["role_id"])
            notes.append(role+"的单侧配饰未标明方向。请对照肖像，能确认时按角色自身的左、右补充位置。")
    voices = {b["slot_id"]:b for b in draft["bindings"] if b["kind"]=="voice"}
    events = {e["id"]:e for s in draft["script"]["shots"] for e in s["events"]}
    for role in draft["script"]["roles"]:
        rid = role["id"]
        key = "voice:"+rid
        speaking = [a for a in draft["acts"] if any(events[k]["type"]=="dialogue"
                    and events[k]["character"]==rid for k in a["event_ids"])]
        if len(speaking)>1 and any(not voices.get(key+":"+a["shot_ids"][0], voices.get(key, {})).get("source")
                                   for a in speaking):
            notes.append(role["name"]+"跨幕发言，仅用文字时音色可能变化。需要一致时可复用同一份声样。")
    notes.extend(b["slot_id"]+" · "+b["profile_note"] for b in draft["bindings"] if b.get("profile_note"))
    missing_layouts = {}
    for i, act in enumerate(draft["acts"],1):
        scene = scenes[act["scene_id"]]
        shot = act["shot_ids"][0]
        if act["transition"] in ("continue_video","video_only","audio_video") and act.get("context_length", 22) > 0:
            speakers = set(act["present"]) - set(act["silent"])
            if len(speakers) == 1 and not act["offscreen_speakers"]:
                notes.append(f"第 {i} 幕续接上幕画面，只有一位画内角色发言，请检查接点处人物是否保持在画面内。")
        layout = "layout:"+shot
        if layout not in draft["choices"]:
            layout = next((s["slot_id"] for s in draft.get("slots", []) if s["kind"]=="composition"
                           and s.get("scene_id") and i in s["acts"]), "composition:"+act["scene_id"])
        if (layout not in ready and "first_frame:"+shot not in ready
                and act["transition"] not in ("continue_video","video_only","audio_video")):
            missing_layouts.setdefault((act["scene_id"],layout), []).append(i)
        if (re.search(r"分屏|split[- ]screen", scene["name"]+" "+scene["description"], re.I)
                and layout not in ready and "first_frame:"+shot not in ready):
            notes.append(f"第 {i} 幕为分屏，可用一张构图参考或首帧明确左右画面、角色位置和视线。")
    for (sid,_), numbers in missing_layouts.items():
        if len(numbers) > 1:
            visits = "、".join(map(str, numbers))
            notes.append(f"第 {visits} 幕重复使用「{scenes[sid]['name']}」，缺少构图或首帧约束。"
                         "回切可能改变背景或增加人物，可为这些幕复用同一张构图参考。")
    repeat = [s["label"].removesuffix(" · 形象") for s in draft["slots"]
              if s["kind"]=="portrait" and len(s["acts"])>1 and s["slot_id"] not in ready]
    if repeat:
        notes.append("、".join(repeat)+"跨幕出现，可为每个角色复用同一张形象参考以保持外观一致。")
    return notes
