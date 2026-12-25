"""Compile an accepted script application. No ComfyUI, model or filesystem access."""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math

from .checks import DRIFT_MODES, LIMITS, SEGMENT_MODES, logical_id, validate_plan
from .prompts import compile_prompt
from .reference_prompt import MAX_SAMPLE_FRAMES, MIN_SAMPLE_FRAMES, actor_cards, frame_advice, split_hint
from .speech import verify_dialogue, vocal_order


@dataclass(frozen=True)
class Production:
    plan: dict
    assets: dict  # lookup instructions, keyed by media type AND logical ID
    audit: list[dict]


def event_places(board, default=None):
    """Associate the existing V2 events with a place, including private inserts."""
    roles = {r["id"]: r["name"] for r in board["roles"]}
    place = default
    stages = board.get("thought_staging", {})
    records = []
    last = None
    for shot in board["shots"]:
        for event in shot["events"]:
            eid = event["id"]
            place = board.get("event_locations", {}).get(eid, place)
            stage = stages.get(eid, {})
            if stage.get("mode") == "fantasy" and (place or {}).get("kind") != "fantasy":
                who = event["character"]
                imagined = dict(kind="fantasy", name=stage.get("place") or roles[who]+"的幻想",
                                en=stage.get("scene_en", ""),
                                blocking=stage.get("blocking") or {roles[who]:stage.get("scene", "")})
                imagined["blocking_en"] = stage.get("blocking_en", {})
                # A changed expression or return cue does not end a named fantasy.
                if last is not None and records[last][1]["character"] == who and (
                        records[last][3] == stage or (stage.get("place") and
                        records[last][3].get("place") == stage["place"] and
                        records[last][3].get("blocking") == stage.get("blocking"))) and all(
                        row[1]["type"] == "action" and row[1]["character"] == who and row[2] == place
                        for row in records[last+1:]) and records[last][4] == place:
                    for row in records[last+1:]:
                        row[2] = imagined
                last = len(records)
            else:
                imagined = None
                if stage:
                    last = None
            records.append([shot, event, imagined or place, stage, place])
    return records


def _index(items, label, field="id"):
    if not isinstance(items, list):
        raise ValueError(f"{label} must be an array")
    result = {}
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"{label}[{i}] must be an object")
        key = logical_id(item.get(field), f"{label}[{i}].{field}")
        if key in result:
            raise ValueError(f"{label}: duplicate {field} {key}")
        result[key] = item
    return result


def _bindings(items, roles, scenes, shots):
    slots = {}
    assets = {k: {} for k in LIMITS}
    for slot, b in _index(items, "bindings", "slot_id").items():
        kind, status = b.get("kind"), b.get("status")
        mode = b.get("mode")
        skipped = status == "skipped" and mode == "h3"
        if not skipped and (status != "ready" or mode not in ("existing", "interactive", "auto", "text")):
            raise ValueError(f"{slot}: mode={mode}, status={status}, confirm or skip explicitly")
        if skipped and kind in ("first_frame", "last_frame"):
            continue
        if kind in ("first_frame", "last_frame") and ("scene_id" in b or "shot_id" not in b):
            raise ValueError(f"{slot}: {kind} requires an explicit shot_id only")
        if kind not in ("portrait", "voice", "scene", "composition", "video", "first_frame", "last_frame"):
            raise ValueError(f"{slot}: {kind} is not a Tela reference, use a compatible workflow")
        media = {"voice": "voices", "video": "videos"}.get(kind, "pictures")
        if kind in ("portrait", "voice"):
            target = b.get("role_id")
            if target not in roles or "scene_id" in b:
                raise ValueError(f"{slot}: expect a declared role_id")
            scope = "role"
            if "shot_id" in b:
                if kind != "voice" or b["shot_id"] not in shots:
                    raise ValueError(f"{slot}: invalid shot_id for {kind}")
                scope, target = "shot_role", (b["shot_id"], target)
        elif "shot_id" in b:
            scope, target = "shot", b["shot_id"]
            if target not in shots or "scene_id" in b:
                raise ValueError(f"{slot}: invalid shot_id")
        else:
            scope, target = "scene", b.get("scene_id")
            if target not in scenes:
                raise ValueError(f"{slot}: invalid scene_id")
        key = kind, scope, target
        if key in slots:
            raise ValueError(f"{slot}: ambiguous binding for {key}")
        if mode == "text":
            field = {"portrait":"identity_en","voice":"timbre_en","scene":"environment_en"}.get(kind)
            if not field or not b.get(field) or b.get("source") or b.get("asset_id"):
                raise ValueError(f"{slot}: expected a description without media")
        if skipped or mode == "text":
            slots[key] = None  # override a broader scene binding, even on a return cut
            continue
        asset = logical_id(b.get("asset_id"), f"{slot}.asset_id")
        source, options = b.get("source"), b.get("preprocess", {})
        if not isinstance(source, dict) or not source.get("kind") or not isinstance(options, dict):
            raise ValueError(f"{slot}: missing source or invalid preprocess")
        if kind == "video" and (source.get("include_audio") or options.get("include_audio")):
            raise ValueError(f"{slot}: video {asset} with original audio is unsupported")
        entry = copy.deepcopy({"source": source, "preprocess": options})
        if "media_sha256" in b:
            entry["media_sha256"] = b["media_sha256"]
        if assets[media].setdefault(asset, entry) != entry:
            raise ValueError(f"{slot}: conflicting source or preprocess for {media}.{asset}")
        slots[key] = asset
    return slots, assets


def _profiles(bindings, act, scene, refs, portraits, voices, scenery, script):
    """Resolve descriptions with exactly the same local overrides as the media."""
    shot = act["shot_ids"][0]
    active = {}
    for b in bindings:
        if b.get("shot_id") and b["shot_id"] not in act["shot_ids"]:
            continue
        if b.get("scene_id") and b["scene_id"] != act["scene_id"]:
            continue
        k = b["kind"], b.get("role_id")
        if k not in active or b.get("shot_id") == shot:
            active[k] = b
    cards = actor_cards(list(active.values()), refs, portraits, voices)
    from .reference_prompt import effective_identity
    layout = active.get(("composition", None))
    for rid in act["present"]:
        identity, _ = effective_identity(script, rid, active.get(("portrait", rid)), layout)
        if identity:
            cards.setdefault(rid, {})["identity_en"] = identity
        elif rid in cards:
            cards[rid].pop("identity_en", None)
    place = dict(scene)
    for (kind, role), item in active.items():
        if item["status"] != "ready":
            continue
        if kind == "scene":
            place["description"] = item.get("environment_en", "")
            if item.get("ambience_en"):
                place["soundscape_en"] = item["ambience_en"]
        if kind == "composition" and item.get("figures"):
            place["figures"] = item["figures"]
        if kind == "voice" and item["mode"]=="text":
            cards.setdefault(role, {})["timbre_en"] = item["timbre_en"]
    return cards, place


def _selection(act, slots, speakers):
    pictures, voices, videos = [], [], []
    portrait, voice = {}, {}
    for role in act["present"]:
        asset = slots.get(("portrait", "role", role))
        if asset:
            pictures.append(asset)
            portrait[role] = len(pictures)
    for role in speakers:
        default = slots.get(("voice", "role", role))
        choices = {slots.get(("voice", "shot_role", (shot, role)), default) for shot in act["shot_ids"]}
        if len(choices) != 1:
            raise ValueError(f"{act['id']}: {role} voice changes within one render, split the act")
        asset = choices.pop()
        if asset:
            voices.append(asset)
            voice[role] = len(voices)
    scenery = {}
    for kind in ("scene", "composition", "video"):
        default = slots.get((kind, "scene", act["scene_id"]))
        values = {slots.get((kind, "shot", shot), default) for shot in act["shot_ids"]}
        if len(values) != 1:
            raise ValueError(f"{act['id']}: {kind} changes within one render, split the act")
        asset = values.pop()
        if asset:
            if kind == "video":
                videos.append(asset)
            else:
                pictures.append(asset)
                scenery[kind] = len(pictures)
    return (dict(pictures=pictures, voices=voices, videos=videos), portrait, voice, scenery)


def _cast(act, events, roles, script):
    label = act["id"]
    for key in ("present", "silent", "offscreen_speakers"):
        ids = act.get(key)
        if (not isinstance(ids, list) or any(r not in roles for r in ids)
                or len(ids) != len(set(ids))):
            raise ValueError(f"{label}.{key}: expected distinct role IDs")
    present = set(act["present"])
    if any(roles[r]["presence"] == "off_screen" for r in present):
        raise ValueError(f"{label}.present contains an off-screen role")
    if not isinstance(act.get("blocking"), dict) or act["blocking"].keys() - present:
        raise ValueError(f"{label}.blocking: undeclared actor")
    speakers, offscreen, visible_at_line = {}, {}, {}
    # "present" is the union across the act. Only the first crossing determines
    # whether a role is already in frame when this visit starts.
    crossings = {}
    for event in events:
        if event.get("type") in ("enter", "exit"):
            crossings.setdefault(event["character"], event["type"])
    entering = {r for r, kind in crossings.items() if kind == "enter"}
    visible = present - entering
    for event in events:
        who, eid = event.get("character"), event["id"]
        if who not in roles:
            raise ValueError(f"{label}.{eid}: unknown character {who!r}")
        if event.get("type") == "dialogue":
            speakers[who] = None
            visible_at_line[eid] = tuple(r for r in act["present"] if r in visible)
            if who not in visible:
                offscreen[eid] = who
        elif event.get("type") in ("action", "enter", "exit"):
            group = script.get("action_participants", {}).get(eid, [who])
            if event["type"] == "enter":
                if who not in present or who in visible:
                    raise ValueError(f"{label}.{eid}: invalid entry")
                visible.add(who)
            elif who not in visible or set(group) - visible:
                raise ValueError(f"{label}.{eid}: action requires a visible character")
            elif event["type"] == "exit":
                visible.remove(who)
        else:
            raise ValueError(f"{label}.{eid}: invalid event type")
    if present - speakers.keys() != set(act["silent"]) or set(offscreen.values()) != set(act["offscreen_speakers"]):
        raise ValueError(f"{label}: silent/offscreen_speakers disagree with dialogue events")
    return vocal_order(events, script), entering, visible_at_line, visible


def timing_for_act(act, first):
    label = act["id"]
    trans = act.get("transition")
    if trans == "continue_video":
        trans = "video_only"
    if trans not in (("start",) if first else ("hard_cut", *SEGMENT_MODES)):
        raise ValueError(f"{label}.transition: unsupported {trans!r}")
    audio = trans in ("audio_only", "audio_video")
    context = act.get("context_length", 39 if audio else 22 if trans == "video_only" else 0)
    sound = act.get("audio_context_length", context if audio else 0)
    if (type(context) is not int or type(sound) is not int or bool(context) != (trans in SEGMENT_MODES)
            or sound != (context if audio else 0) or (context and (not 5 <= context <= 243 or context % 17 != 5))):
        raise ValueError(f"{label}: context does not match transition")
    drift = act.get("drift_control", "off")
    if drift not in DRIFT_MODES or (drift != "off" and trans not in ("video_only", "audio_video")):
        raise ValueError(f"{label}: 漂移控制仅可用于画面或音画续接")
    duration = act.get("duration_seconds")
    if type(duration) not in (int, float) or not math.isfinite(duration) or not 0 < duration <= 150:
        raise ValueError(f"{label}: invalid duration_seconds")
    requested = math.ceil(duration * 24 - 1e-9) + context
    length = requested + (5 - requested) % 17
    timing = dict(length=length, context_length=context, audio_context_length=sound,
                  video_blend_frames=act.get("video_blend_frames", 0))
    if context:
        timing["continuation_mode"] = trans
    if drift != "off":
        timing["drift_control"] = drift
    if "anchor_strength" in act:
        timing["anchor_strength"] = act["anchor_strength"]
    return timing


def sampling_starts(shots, offscreen):
    """Partition one same-location run without changing approved shots or dialogue.

    Only the first shot can carry an explicit connection. Keep an oversized
    singleton for the existing beat-aware review, never shorten it to fit.
    """
    n = len(shots)
    # Minimize segment count first. For ties avoid undersized clips, short
    # off-screen openings and question/answer breaks, then balance raw lengths.
    best = {n: ((0, 0, 0, 0), [])}
    for i in reversed(range(n)):
        first = shots[i]
        mode = first.get("connection", {}).get("mode", "hard_cut")
        opening = first["events"][0]
        risk = 0
        if i:
            prev = shots[i-1]["events"][-1]
            risk += int(prev["type"] == "dialogue" and prev["text"].rstrip().endswith(("?", "？")))
            if opening["type"] == "dialogue" and opening["character"] in offscreen:
                risk += int(sum(c.isalnum() for c in opening["text"]) <= 4)
        seconds = 0
        for j in range(i, n):
            seconds += shots[j]["duration_seconds"]
            if j > i and seconds * 24 > MAX_SAMPLE_FRAMES + 1e-9:
                break
            raw = timing_for_act(dict(id=first["id"], transition=mode, duration_seconds=seconds), False)["length"]
            if j > i and raw > MAX_SAMPLE_FRAMES:
                break
            (count, short, breaks, spread), rest = best[j+1]
            score = (count + 1, short + (raw < MIN_SAMPLE_FRAMES), breaks + risk, spread + raw**2)
            if i not in best or score < best[i][0]:
                best[i] = score, [first["id"], *rest]
    return best[0][1]


def compile_application(application: dict, *, base_seed: int = 0) -> Production:
    """Compile the author's ordered acts. One act may cover several camera shots."""
    if not isinstance(application, dict) or application.get("schema") != "mie.h3.script-application.v1":
        raise ValueError("Expected mie.h3.script-application.v1")
    script = application.get("script")
    if not isinstance(script, dict) or script.get("version") != 2:
        raise ValueError("Expected Craft script v2")
    roles = _index(script.get("roles"), "roles")
    scenes = _index(application.get("scenes"), "scenes")
    acts = _index(application.get("acts"), "acts")
    if not 1 <= len(acts) <= 100:
        raise ValueError("Tela requires 1..100 acts")
    if type(base_seed) is not int or not 0 <= base_seed <= 2**64 - len(acts):
        raise ValueError("base_seed and all subsequent seeds must fit uint64")
    shots = _index(script.get("shots"), "shots")
    if script.get("timing_mode", "legacy") not in ("legacy", "net_v1"):
        raise ValueError("不支持该剧本的计时版本。")
    if script.get("timing_mode") == "net_v1" or any(
            script.get(k) for k in ("event_beats", "sustained_actions", "beat_pauses")):
        try:
            from mie_craft.script import beats
        except ImportError as exc:
            raise ValueError("当前 Mie Craft 未提供节拍校验，请更新 Craft 后重启。") from exc
        beats.validate(script)
    slots, assets = _bindings(application.get("bindings", []), roles, scenes, shots)
    remaining = list(shots)
    used_events = set()
    # Resolve private inserts and intervening actions exactly as in the application preview.
    places = {event["id"]: place for _, event, place, _, _ in event_places(script)}
    plan = {"shots": []}
    audit = []
    ending_cast = {}
    for i, (label, act) in enumerate(acts.items()):
        ids = act.get("shot_ids")
        if not isinstance(ids, list) or not ids or ids != remaining[:len(ids)]:
            raise ValueError(f"{label}.shot_ids: expected next script shots {remaining[:1]}")
        del remaining[:len(ids)]
        scene = scenes.get(act.get("scene_id"))
        if not scene:
            raise ValueError(f"{label}.scene_id is unknown")
        sources = [shots[key] for key in ids]
        events = [e for shot in sources for e in shot["events"]]
        keys = list(_index(events, f"{label}.events"))
        if not keys or keys != act.get("event_ids") or used_events.intersection(keys):
            raise ValueError(f"{label}.event_ids: stale, missing or repeated events")
        used_events.update(keys)
        for eid in keys:
            location = places[eid]
            if location and (location.get("kind", "reality") != scene["kind"]
                             or location["name"] != scene["name"]):
                raise ValueError(f"{label}.{eid}: event location {location['name']!r} "
                                 f"disagrees with scene {scene['id']!r}")
        speakers, entering, visible_at_line, ending = _cast(act, events, roles, script)
        refs, portraits, voices, scenery = _selection(act, slots, speakers)
        timing = timing_for_act(act, i == 0)
        if "continue_from" in act:
            source = act["continue_from"]
            if source not in list(acts)[:i]:
                raise ValueError(f"{label}.continue_from: expected an earlier act")
            timing["continue_from"] = acts[source]["shot_ids"][0]
        inherited = set()
        if timing.get("continuation_mode") in ("video_only", "audio_video"):
            parent = act.get("continue_from") or next(reversed(ending_cast))
            inherited = ending_cast[parent].difference(act.get("position_overrides", []))
        ending_cast[label] = ending
        notes = []
        cards, scene = _profiles(application.get("bindings", []), act, scene, refs, portraits, voices, scenery, script)
        prompt, lines = compile_prompt(script, act, scene, sources, portraits, voices,
                                       scenery, bool(refs["videos"]), timing["context_length"],
                                       entering, visible_at_line, cards=cards, notes=notes,
                                       multi_scene=len(scenes) > 1, inherited=inherited)
        plan["shots"].append(dict(id=ids[0], prompt=prompt, seed=act.get("seed", base_seed+i),
                                  references=refs, **timing))
        locks = {}
        for purpose, boundary in (("first_frame", ids[0]), ("last_frame", ids[-1])):
            for shot_id in ids:
                key = slots.get((purpose, "shot", shot_id))
                if key and shot_id != boundary:
                    raise ValueError(f"{label}: {shot_id} 的首尾帧位于幕内，请先拆幕")
                if key:
                    locks[purpose] = key
        if locks:
            plan["shots"][-1]["frame_locks"] = locks
        advice = frame_advice(timing["length"])
        if advice:
            notes.append(advice + split_hint(events, script, timing))
        audit.append(dict(act_id=label, scene_id=scene["id"], id=ids[0], lines=lines,
                          speaker_map=speakers,
                          prompt_notes=notes, actor_cards=cards,
                          silent=list(act["silent"]), references=copy.deepcopy(refs),
                          delivered_frames=timing["length"] - timing["context_length"]))
        if script.get("timing_mode") == "net_v1":
            mapping = script.get("event_beats", {})
            audit[-1].update(requested_seconds=act["duration_seconds"], raw_frames=timing["length"],
                             event_beats={k:mapping[k] for k in keys if k in mapping},
                             beat_pauses={k:v for k,v in script.get("beat_pauses", {}).items()
                                          if k in {mapping.get(e) for e in keys}},
                             sustained_actions={k:v for k,v in script.get("sustained_actions", {}).items()
                                                if k in keys or v in keys})
        if "continue_from" in act:
            audit[-1]["continue_from"] = act["continue_from"]
        if timing["context_length"]:
            audit[-1].update(continuation_mode=timing["continuation_mode"], overlap=timing["context_length"])
    if remaining:
        raise ValueError(f"acts omit script shots {remaining}")
    validate_plan(plan)
    verify_dialogue(script, plan, audit)
    # Only selected references are loaded, even when another role owns a voice asset.
    chosen = {kind: {key: assets[kind][key] for s in plan["shots"] for key in s["references"][kind]}
              for kind in LIMITS}
    for shot, row in zip(plan["shots"], audit):
        if "frame_locks" in shot:
            row["frame_locks"] = shot["frame_locks"].copy()
            for key in shot["frame_locks"].values():
                chosen["pictures"][key] = assets["pictures"][key]
    return Production(plan, chosen, audit)
