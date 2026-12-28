"""Creative-side script application. No model prompts, frame math or production ordering."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading

from mie_craft.script.contract import _replay_visibility, validate_v2

from webapp import config
from webapp.services import library, shot_visuals
from webapp.services.jsonfile import write_json
from tela_production.preflight import WEB_SEED, assess

SCHEMA = "mie.h3.script-application.v1"
_LOCK = threading.RLock()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _locations(board):
    from tela_production.application import event_places
    execution = board["execution"]
    environment = execution.get("setting", "")
    if not environment and not board.get("event_locations") and not board.get("thought_staging"):
        environment = execution.get("scene", "")
    return event_places(board, {"name": board.get("setting") or "现实", "en": environment})


def _split_visits(board):
    """One authored shot can contain a cut into fantasy and back.

    Return a separate shot list for act analysis. Never reset the original
    shot durations while validating the cast or assigning production acts.
    Net scripts get automatic estimates. Legacy drafts keep manual overrides.
    """
    visits = {}
    for shot, event, place, _, _ in _locations(board):
        key = (place.get("kind", "reality"), place["name"], place.get("id"))
        parts = visits.setdefault(shot["id"], [])
        if not parts or parts[-1][0] != key:
            parts.append((key, []))
        parts[-1][1].append(event)
    if all(len(parts) == 1 for parts in visits.values()):
        return board, set()
    split, shots = set(), []
    for shot in board["shots"]:
        parts = visits[shot["id"]]
        for index, (_, events) in enumerate(parts):
            sid = f"scene_{len(shots)+1:02d}"
            segment = dict(shot, id=sid, events=events)
            if index:
                segment.pop("connection", None)
            if len(parts) > 1:
                split.add(sid)
                segment["duration_seconds"] = None
                in_shot = {e["id"] for e in events[1:]}
                segment["camera_cuts"] = [c for c in shot.get("camera_cuts", []) if c["before_event"] in in_shot]
            shots.append(segment)
    if len(shots) > 20:
        raise ValueError("拆分跨场镜头后超过 20 镜，请回到创作页分段确认")
    return dict(board, shots=shots), split


def _sample_boundaries(board, locations, split):
    from tela_production.application import sampling_starts
    offscreen = {r["id"] for r in board["roles"] if r["presence"] == "off_screen"}
    places = {shot["id"]: (p.get("kind", "reality"), p["name"], p.get("id"))
              for shot, _, p, _, _ in locations}
    runs = []
    for shot in board["shots"]:
        sid = shot["id"]
        if (not runs or "connection" in shot or sid in split or runs[-1][-1]["id"] in split
                or places[sid] != places[runs[-1][-1]["id"]]):
            runs.append([])
        runs[-1].append(shot)
    return {sid for run in runs if len(run) > 1 for sid in sampling_starts(run, offscreen)[1:]}


def breakdown(board, split=(), *, legacy_groups=False):
    """Keep the event timeline authoritative. A single shot may span more than one act."""
    roles = {r["name"]: r["id"] for r in board["roles"]}
    role_names = {r["id"]: r["name"] for r in board["roles"]}
    positions = {"left":"画面左侧", "center":"画面中央", "right":"画面右侧", "none":""}
    defaults = {r["id"]: positions[r["position"]] for r in board["roles"]}
    before = _replay_visibility(board)
    scenes, acts = {}, []
    locations = list(_locations(board))
    boundaries = set() if legacy_groups else _sample_boundaries(board, locations, split)
    for shot, event, place, stage, real in locations:
        key = event["id"]
        kind = place.get("kind", "reality")
        sid = place.get("id") or "place_" + digest([kind, place["name"]])[:12]
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", sid):
            raise ValueError("场景 ID 需要唯一的字母、数字、下划线或短横线组合")
        blocking = {roles[n]: pos for n, pos in place.get("blocking", {}).items() if n in roles}
        visible = set(blocking) if place is not real else set(before[key])
        if event["type"] == "enter":
            visible.add(event["character"])
        if not blocking:
            blocking = {r:defaults[r] for r in roles.values() if r in visible}
        scene = scenes.setdefault(sid, dict(id=sid, name=place["name"], kind=kind,
                                            description=place.get("en",""), blocking=blocking))
        if (kind, place["name"]) != (scene["kind"], scene["name"]):
            raise ValueError("同一场景 ID 对应多个场景，请先核对场景声明")
        separate = (acts and shot["id"] not in acts[-1]["shot_ids"]
                    and ("connection" in shot or shot["id"] in boundaries
                         or shot["id"] in split or acts[-1]["shot_ids"][-1] in split))
        if not acts or acts[-1]["scene_id"] != sid or separate:
            acts.append(dict(id=f"act_{len(acts)+1:02d}", scene_id=sid,
                             transition=shot.get("connection", {}).get("mode", "hard_cut") if acts else "start",
                             shot_ids=[], event_ids=[], present=[], blocking={}, offscreen_speakers=[]))
        act = acts[-1]
        if shot["id"] not in act["shot_ids"]:
            act["shot_ids"].append(shot["id"])
        act["event_ids"].append(key)
        for rid in roles.values():
            if rid in visible and rid not in act["present"]:
                act["present"].append(rid)
                act["blocking"][rid] = blocking.get(rid, defaults[rid])
                name = role_names[rid]
                translated = place.get("blocking_en", {}).get(name)
                if translated and rid in blocking:
                    act.setdefault("blocking_en", {})[rid] = translated

    events = {e["id"]:e for s in board["shots"] for e in s["events"]}
    seconds = {s["id"]:s["duration_seconds"] for s in board["shots"]}
    for act in acts:
        # A visible actor's voiceover stays a dialogue event with thought_staging;
        # only genuinely absent speakers go in the off-screen cast.
        speakers = dict.fromkeys(events[k]["character"] for k in act["event_ids"] if events[k]["type"] == "dialogue")
        act["offscreen_speakers"] = [r for r in speakers if r not in act["present"]]
        act["silent"] = [r for r in act["present"] if r not in speakers]
        # Never guess how long the creator intended an insert to last.
        act["duration_seconds"] = (None if act["shot_ids"][0] in split else
                                   sum(seconds[k] for k in act["shot_ids"]))
    return list(scenes.values()), acts


def _opening_cast(act, events):
    crossings = {}
    for eid in act["event_ids"]:
        e = events[eid]
        if e["type"] in ("enter", "exit"):
            crossings.setdefault(e["character"], e["type"])
    return [r for r in act["present"] if crossings.get(r) != "enter"]


def _position_hint(act, role):
    from tela_production.staging import POSITIONS
    first = re.split("[,，]", act["blocking"].get(role, ""))[0].strip()
    return act.get("blocking_en", {}).get(role) or POSITIONS.get(first, "")


def _layout_groups(board, used, events):
    """Group by the actual opening frame, not the union of all visitors."""
    shots = {s["id"]:s for s in board["shots"]}
    groups = {}
    for act in used:
        cast = _opening_cast(act, events)
        shot = shots[act["shot_ids"][0]]
        frame = next((c["framing"] for c in shot.get("camera_cuts", [])
                      if c["before_event"] == act["event_ids"][0]), None)
        positions = {r:[act["blocking"].get(r),act.get("blocking_en", {}).get(r)] for r in cast}
        key = digest([positions, frame, shot.get("camera", board.get("camera"))])
        groups.setdefault(key, (cast, []))[1].append(act)
    return list(groups.values())


def _layout_for(draft, i):
    return next(s for s in draft["slots"] if s["kind"]=="composition" and s.get("scene_id") and i in s["acts"])


def requirements(board, scenes, acts):
    slots = []
    def add(kind, scope, name, strong, why, used, deps=()):
        slot_id = kind + ":" + next(iter(scope.values()))
        slots.append(dict(slot_id=slot_id, kind=kind, **scope, label=name, strong=strong, reason=why,
                          acts=[i+1 for i, act in enumerate(acts) if act in used], depends_on=list(deps)))

    events = {e["id"]:e for s in board["shots"] for e in s["events"]}
    for role in board["roles"]:
        rid = role["id"]
        seen = [a for a in acts if rid in a["present"]]
        spoke = [a for a in acts if any(events[k]["type"] == "dialogue" and events[k]["character"] == rid
                                      for k in a["event_ids"])]
        if seen:
            repeated = len(seen) > 1 or len(seen[0]["shot_ids"]) > 1
            add("portrait", {"role_id":rid}, role["name"]+" · 形象", repeated,
                "跨镜保持同一外形和服装" if repeated else "指定人物外观", seen)
        if spoke:
            add("voice", {"role_id":rid}, role["name"]+" · 音色",
                len(spoke) > 1 or board.get("audio_mode") == "reference", "只用于实际发声的台词", spoke)
    for scene in scenes:
        sid = scene["id"]
        used = [a for a in acts if a["scene_id"] == sid]
        add("scene", {"scene_id":sid}, scene["name"]+" · 环境", False, "可沿用文字布景", used)
        groups = _layout_groups(board, used, events)
        for j,(cast, visits) in enumerate(groups):
            repeated = len(cast) > 1 or len(visits) > 1
            add("composition", {"scene_id":sid}, scene["name"]+" · 构图与站位", repeated,
                "固定人物位置和相对大小，减少回切时人物消失" if repeated else "控制景别与人物位置", visits,
                ["scene:"+sid] + ["portrait:"+r for r in cast])
            slot = slots[-1]
            slot["opening"] = {r:_position_hint(visits[0], r) for r in cast}
            slot["blocking"] = {r:visits[0]["blocking"].get(r, "") for r in cast}
            if len(groups)>1:
                slot["scoped"] = True
                slot["label"] += " · 第" + "、".join(map(str, slot["acts"])) + "幕"
                if j:
                    slot["slot_id"] += ":"+visits[0]["shot_ids"][0]
    for i, shot in enumerate(board["shots"], 1):
        for kind, label in (("first_frame", "首帧"), ("last_frame", "尾帧")):
            hits = [a for a in acts if shot["id"] in a["shot_ids"]]
            act = hits[0 if kind == "first_frame" else -1]
            layout = _layout_for({"slots":slots}, acts.index(act)+1)
            add(kind, {"shot_id":shot["id"]}, f"第 {i} 镜 · {label}", False, "约束此刻的姿势、表情和视线",
                [act], [layout["slot_id"]])
            present = set(layout["opening"])
            if kind=="last_frame":
                for eid in act["event_ids"]:
                    event = events[eid]
                    if event["type"]=="enter":
                        present.add(event["character"])
                    elif event["type"]=="exit":
                        present.discard(event["character"])
            slots[-1]["frame_cast"] = [r for r in act["present"] if r in present]
            slots[-1]["depends_on"].extend("portrait:"+r for r in slots[-1]["frame_cast"]
                                           if r not in layout["opening"])
    return slots


def _overrides(draft):
    """Optional per-act settings. An absent override inherits the main casting."""
    names = {r["id"]: r["name"] for r in draft["script"]["roles"]}
    for i, act in enumerate(draft["acts"], 1):
        shot = act["shot_ids"][0]
        for rid in [*act["present"], *act["offscreen_speakers"]]:
            if rid in act["silent"]:
                continue
            yield dict(kind="voice", role_id=rid, shot_id=shot, slot_id=f"voice:{rid}:{shot}",
                       label=names[rid]+" · 本幕音色", strong=False, reason="仅覆盖本幕",
                       acts=[i], depends_on=[])
        base = _layout_for(draft, i)
        yield dict(base, slot_id="layout:"+shot, shot_id=shot, label="本幕独立构图",
                   acts=[i], strong=False, reason="仅覆盖本幕", scene_id=None)


def describe(script, *, legacy_groups=False):
    board = validate_v2(script)
    version = shot_visuals.board_hash(board)
    board, split = _split_visits(board)
    scenes, acts = breakdown(board, split, legacy_groups=legacy_groups)
    if split and board.get("timing_mode") == "net_v1":
        # A place change inside a planned shot needs a fresh net budget.
        # Do this on the application copy, without editing the author's timeline.
        from mie_craft.script.beats import grid, history
        from mie_craft.script.contract import estimate_shot_seconds
        by_shot = {a["shot_ids"][0]: a for a in acts}
        for i, shot in enumerate(board["shots"]):
            if shot["id"] not in split:
                continue
            seconds = estimate_shot_seconds(shot, asset=board, rate=5.5, beat_seconds=1.2, travel_seconds=2)
            duration = grid(max(1, seconds), history(shot, i)) / 24
            if duration > 30:
                continue
            shot["duration_seconds"] = duration
            act = by_shot[shot["id"]]
            act.update(duration_seconds=duration, needs_duration=True)
        if all(s["duration_seconds"] for s in board["shots"]):
            board["target_duration_seconds"] = sum(s["duration_seconds"] for s in board["shots"])
    by_id = {s["id"]:s["connection"] for s in board["shots"] if "connection" in s}
    recommendations = {a["id"]:by_id[a["shot_ids"][0]] for a in acts[1:] if a["shot_ids"][0] in by_id}
    return dict(schema=SCHEMA, script=board, scenes=scenes, acts=acts,
                recommendations=recommendations,
                slots=requirements(board, scenes, acts), board_hash=version)


def _recommended_cuts(acts):
    from tela_production.application import timing_for_act
    cuts, previous = {}, None
    for i, act in enumerate(acts):
        mode = act["transition"]
        if mode not in ("start", "hard_cut"):
            overlap = 22 if mode == "video_only" else 39
            if previous is not None:
                while overlap > previous and overlap > 5:
                    overlap -= 17
            cuts[act["id"]] = dict(transition=mode, context_length=overlap)
        if act["duration_seconds"] is None:
            previous = None
        else:
            timing = timing_for_act({**act, **cuts.get(act["id"], {})}, i == 0)
            previous = timing["length"] - timing["context_length"]
    return cuts


_PROFILE = {"portrait":"identity_en","voice":"timbre_en","scene":"environment_en"}


def _english(value):
    value = value.strip()
    if not value:
        return ""
    if len(value)>420 or not re.fullmatch(r"[a-zA-Z0-9 ,.'’()/&:;?!-]+", value) or re.search(
            r"\(S\d+\)|\bCharacter\s+\d+|(?:subject_definitions|retention_analysis|summary):", value, re.I):
        raise ValueError("请检查英文描述，使用 420 字符以内的自然语言，不要加入素材编号或提示词标签")
    return value


def _profile(slot, choice, item, meta):
    kind = slot["kind"]
    if kind == "composition":
        figures = {r:_english(choice["figure_"+r]) for r in slot.get("opening", {})
                   if choice.get("figure_"+r, "").strip()}
        if figures:
            if len({v.casefold() for v in figures.values()}) != len(figures):
                raise ValueError("请用不同的位置区分构图中的人物")
            item["figures"] = figures
            item["figure_appearances"] = {r:_english(choice["appearance_"+r]) for r in figures
                                          if choice.get("appearance_"+r,"").strip()}
        return
    if kind not in _PROFILE:
        return
    if kind=="scene":
        ambient = choice.get("ambience_en", meta.get("ambience") or "")
        if ambient:
            item["ambience_en"] = _english(ambient)
    if choice.get("media_only") == "yes":
        item["media_only"] = True
        return
    if (kind == "voice" and meta.get("voice_description_pending")
            and not any(choice.get(k) for k in ("description", "description_en"))):
        item["unverified"] = True
        item["profile_note"] = "音色描述待核对。本次仅用声样，可在角色库试听后确认。"
        return
    if (kind in ("portrait","scene") and meta.get("description_pending")
            and not any(choice.get(k) for k in ("description", "description_en"))):
        item["unverified"] = True
        item["profile_note"] = ("场景图已更换，旧布景描述待核对。本次仅用图片。" if kind=="scene"
                                else "角色库肖像已更换，原描述待核对。本次仅用图片。")
        return
    from tela_production.reference_prompt import asset_profile
    field = _PROFILE[kind]
    raw = choice.get("description", meta.get("voice" if kind=="voice" else "description", "")) or ""
    if raw:
        item["description"] = raw
    if "description" in choice or "description_en" in choice:
        value = _english(choice.get("description_en") or (raw if raw.isascii() else ""))
        if value:
            item[field] = value
    elif kind == "scene":
        if meta.get("environment_en"):
            item[field] = _english(meta["environment_en"])
        elif raw and raw.isascii():
            try:
                item[field] = _english(raw)
            except ValueError:
                pass
    else:
        item.update(asset_profile(kind, meta))
    if raw and not item.get(field):
        item["profile_note"] = "原描述尚未用于视频。请提供英文短描述或仅使用素材。"
    if item.get(field):
        item["desc_source"] = choice.get("desc_source") or (
            "library" if meta and "description_en" not in choice and "description" not in choice else "manual")
        if kind=="portrait" and item["desc_source"]=="library" and meta.get("identity_en"):
            item["desc_source"] = "identity"


def _binding(slot, choice):
    item = {k:slot[k] for k in ("slot_id","kind","role_id","scene_id","shot_id") if slot.get(k)}
    mode = choice.get("mode", "h3")
    if mode not in ("existing", "interactive", "auto", "h3", "text"):
        raise ValueError("未知资产选择方式")
    item["mode"] = mode
    if mode == "h3":
        return dict(item, status="skipped")
    if choice.get("error"):
        return dict(item, status="failed", error=choice["error"])
    if mode == "text":
        if slot["kind"] not in _PROFILE:
            raise ValueError("此项需要实际的图片或声音文件")
        _profile(slot, choice, item, {})
        if not item.get(_PROFILE[slot["kind"]]):
            raise ValueError("仅用文字时请提供英文描述，或先翻译中文描述")
        return dict(item, status="ready")
    if choice.get("job"):
        return dict(item, status="generating")
    if not choice.get("ref") and not choice.get("name"):
        return dict(item, status="pending")
    meta = {}
    if choice.get("ref"):
        from webapp.services.application_media import media_path
        ref = choice["ref"]
        audio = slot["kind"] == "voice"
        if not media_path(ref, audio).is_file():
            raise ValueError("素材文件已丢失")
        source = dict(kind="input_audio" if audio else "input_image", ref=ref)
    else:
        kind = "character" if "role_id" in slot else "scene"
        asset = choice["name"]
        meta = library.get_asset_meta(asset, kind)
        count_key = "audio_count" if slot["kind"] == "voice" else "image_count"
        if not meta.get(count_key):
            raise ValueError("所选资产没有音色样本" if count_key == "audio_count" else "所选资产没有图片")
        source = dict(kind=kind, name=asset, index=0)
    _profile(slot, choice, item, meta)
    status = "review" if mode == "interactive" and not choice.get("accepted") else "ready"
    preprocess = {}
    return dict(item, asset_id="asset_"+digest([source,preprocess])[:20], source=source,
                preprocess=preprocess, status=status)


def _media_mark(item, cache):
    from tela_production.takes import digest as canonical_digest
    from webapp.services import application_media
    src = item.get("source")
    if not src:
        return None
    # The same character and index can refer to both a portrait and a voice.
    key = (item["kind"], digest(src))
    if key not in cache:
        if item["kind"] == "voice":
            path = (application_media.media_path(src["ref"], True) if "ref" in src
                    else library.character_audio_file(src["name"], src.get("index", 0)))
            with path.open("rb") as stream:
                h = hashlib.sha256()
                for chunk in iter(lambda: stream.read(131072), b""):
                    h.update(chunk)
                cache[key] = h.hexdigest()
        else:
            cache[key] = hashlib.sha256(application_media._image_bytes(src)).hexdigest()
    item["media_sha256"] = canonical_digest([cache[key], item.get("preprocess", {})])
    return digest([cache[key], item.get("preprocess")])


def _picture_settings(kind, choice, look, size):
    if kind == "voice" or not (choice.get("ref") or choice.get("job") or choice.get("name")):
        return {}
    selected = {"look": look or ""}
    if kind in ("scene", "composition", "first_frame", "last_frame"):
        selected["size"] = size
    return selected


def _review_dependencies(draft, slot, choice, item, deps, words, bindings, labels):
    key = slot["slot_id"]
    old_media = choice.setdefault("dependencies", deps)
    old_words = choice.setdefault("word_dependencies", words)
    layout = slot["kind"] == "composition"
    if layout:
        visual = {dep:bindings[dep].get("identity_en") or bindings[dep].get("environment_en") or ""
                  for dep in deps}
        before = choice.setdefault("visual_inputs", visual if old_words==words else {})
    # Keep polling even if a portrait changed while the GPU was working.
    if choice.get("job") or item["status"]=="failed":
        return
    changed = []
    for dep in dict.fromkeys([*deps, *old_media, *old_words]):
        image = old_media.get(dep)!=deps.get(dep)
        text = old_words.get(dep)!=words.get(dep)
        if not image and not text:
            continue
        if not layout and not image:
            item["profile_note"] = "参考描述已更新，可保留当前图或按新描述重做。"
            continue
        label = labels.get(dep, dep)
        changed.append(label)
        if layout:
            draft["layout_changes"].setdefault(key, []).append(dict(
                label=label, image=image, text=text, before=before.get(dep), after=visual.get(dep)))
    changes = draft["picture_changes"].get(key)
    if changes and (choice.get("stage") or choice.get("mode") in ("auto", "interactive")) and slot["kind"] != "portrait":
        changed.extend("全片画风" if field == "look" else "视频尺寸" for field in changes)
    if changed:
        draft["dependency_changes"][key] = changed
        item["status"] = "stale"


def _fill(draft, choices, times):
    errors, bindings, fingerprints = [], {}, {}
    labels = {s["slot_id"]:s["label"] for s in draft["slots"]}
    draft["dependency_changes"] = {}
    draft["layout_changes"] = {}
    draft["picture_changes"] = {}
    media, descriptions, cache = {}, {}, {}
    for slot in draft["slots"]:
        key = slot["slot_id"]
        choice = choices.get(key, {})
        stage = _stage(choice["stage"], slot) if "stage" in choice else None
        # A flattened placeholder is treated as a real character by H3.
        # Normalize old mixed canvases in the draft, keeping the editor layers.
        if stage and choice.get("ref") and any(not p["photo"] for p in stage["layers"]):
            choice = choices[key] = {"mode":"stage", "stage":choice["stage"]}
        text_stage = choice.get("mode") == "stage"
        if text_stage and not stage:
            raise ValueError("请先摆放角色。")
        try:
            item = _binding(slot, {} if text_stage else choice)
            mark = _media_mark(item, cache)
        except (OSError, ValueError, IndexError) as exc:
            mark = None
            item = _binding(slot, {"mode":choice.get("mode"), "error":str(exc)})
        attach = choice.pop("_attach_description", False)
        if mark and any(k in choice for k in ("description","description_en","ambience_en")):
            if attach:
                choice["profile_media"] = mark
            if choice.get("profile_media") != mark:
                for k in (*_PROFILE.values(),"ambience_en","description","desc_source"):
                    item.pop(k, None)
                item["profile_note"] = "媒体已更换，旧描述已停用。请核对后重新应用。"
                item["unverified"] = True
        if item.get("figures") and mark and attach:
            choice["figure_media"] = mark
        if item.get("figures") and mark and choice.get("figure_media") != mark:
            item.pop("figures")
            item.pop("figure_appearances", None)
            item["profile_note"] = "构图已更换，请重新确认人物位置。"
        deps = {dep:media[dep] for dep in slot["depends_on"]}
        words = {dep:descriptions[dep] for dep in slot["depends_on"]}
        if text_stage:
            # No composite image. Selected portraits and scenery remain separate inputs.
            deps, words = {}, {}
            # Layer order, photos and mirroring only change the editor preview.
            mark = digest({p["id"]: [p["x"], p["y"], p["h"], p.get("facing")]
                           for p in stage["layers"]})
        elif stage:
            # Only the pixels actually flattened into this PNG can go stale.
            baked = {"portrait:"+p["id"] for p in stage["layers"] if p["photo"]}
            if stage["background"]:
                baked.add(slot["depends_on"][0])
            deps = {k:v for k,v in deps.items() if k in baked}
            words = {}
        current = _picture_settings(slot["kind"], choice, draft["script"].get("look"), draft.get("video_size","960x544"))
        if current:
            baseline = choice.setdefault("picture_basis", current)
            delta = {k: [baseline.get(k), v] for k, v in current.items() if baseline.get(k) != v}
            if delta:
                draft["picture_changes"][key] = delta
        if choice.get("ref") or choice.get("job"):
            _review_dependencies(draft, slot, choice, item, deps, words, bindings, labels)
        media[key] = digest([mark, deps])
        # Keep the legacy digest shape without letting room tone invalidate pictures.
        visual = [item.get(k) for k in _PROFILE.values()]
        descriptions[key] = digest([[*visual, None, item.get("figures"), item.get("figure_appearances")], words])
        fingerprints[key] = digest([item, media[key], descriptions[key]])
        if stage and not text_stage:
            fingerprints[key] = digest([fingerprints[key], stage])
        if item["status"] not in ("ready", "skipped"):
            errors.append(slot["label"]+" · "+item.get("error", {
                "pending":"待准备", "generating":"生成中", "stale":"依赖已变化，请重新确认",
                "review":"待确认"}.get(item["status"], "生成失败")))
        bindings[key] = item
    for act in draft["acts"]:
        if act["duration_seconds"] is None or act.get("needs_duration"):
            duration = times.get(act["id"], act["duration_seconds"])
            act["needs_duration"] = True
            if type(duration) in (float, int) and 0 < duration <= 30:
                act["duration_seconds"] = duration
                shot = next(s for s in draft["script"]["shots"] if s["id"] == act["shot_ids"][0])
                shot["duration_seconds"] = duration
            else:
                errors.append(f"{act['id']} 跨场拆镜，请确认本幕时长（0 至 30 秒）")
    if any(a.get("needs_duration") for a in draft["acts"]) and all(a["duration_seconds"] for a in draft["acts"]):
        draft["script"]["target_duration_seconds"] = sum(a["duration_seconds"] for a in draft["acts"])
        draft["script"]["continuation_overlap_frames"] = 0
    pairs = draft.get("authoring", {}).get("shot_pairs")
    inputs = {"slots": fingerprints, "shot_pairs": pairs} if pairs else fingerprints
    draft.update(bindings=list(bindings.values()), errors=errors, choices=choices, times=times,
                 input_hash=digest(inputs), slot_hashes=fingerprints)


def _path(board_hash, title):
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 60:
        raise ValueError("制作方案名称需要 1 至 60 个字")
    return config.SETTINGS_FILE.parent / "script_applications" / board_hash / (digest(title)+".json")


class Conflict(ValueError):
    pass


_FACING = {
    "counter": "facing the counter, body and gaze toward the counter, seen from behind at a slight angle",
    "camera": "facing the camera",
    "back": "facing away from the camera",
    "left": "facing screen left in profile",
    "right": "facing screen right in profile",
}


def _stage_position(layer, act, roles):
    x = layer["x"]
    side = "on the left" if x < .38 else "on the right" if x > .62 else "in the center"
    position = f"{side}, at {round(x*100)} percent of frame width from the left"
    facing = layer.get("facing")
    if facing is None:  # Preserve the compiled plans of previously saved layouts.
        return position
    if facing != "script":
        return position + ", " + _FACING[facing]

    from tela_production.staging import translate
    rid = layer["id"]
    names = {r["name"]: f"Character {i}" for i,r in enumerate(roles,1) if r["id"] in act["present"]}
    # Inherit the direction only, never the old horizontal position.
    for source in (act.get("blocking_en", {}).get(rid), act["blocking"].get(rid)):
        for clause in re.split("[，,。；;]", source or ""):
            try:
                words = translate(clause.strip(), names, rid).split()
            except ValueError:
                continue
            for i, word in enumerate(words[:-1]):
                if word.lower()=="facing":
                    return position + ", facing " + " ".join(words[i+1:]).rstrip(".")
    return position


def _stage(raw, slot):
    """Normalized coordinates, back to front. Never accept URLs or prompt text."""
    try:
        data = json.loads(raw)
        layers = data["layers"]
        if (slot["kind"] == "composition" and set(data)=={"background","layers"}
                and type(data["background"]) is bool and isinstance(layers, list)
                and len(layers)==len(slot["opening"]) and {p["id"] for p in layers}==set(slot["opening"])
                and all(set(p)-{"facing"}=={"id","x","y","h","flip","photo"}
                        and (p.get("facing","script")=="script" or p["facing"] in _FACING)
                        and type(p["flip"]) is type(p["photo"]) is bool
                        and all(type(p[k]) in (int,float) and 0<=p[k]<=1 for k in ("x","y","h"))
                        and .1<=p["h"]<=p["y"] for p in layers)):
            return data
    except (KeyError, ValueError, TypeError):
        pass
    raise ValueError("构图中的出场人物或位置已变化，请重新摆放。")


def _change(previous, new):
    selection = _selection_change(previous, new)
    if selection["mode"] == "h3":
        return selection
    keys = ("description","description_en","ambience_en","media_only","desc_source")
    if any(k in keys or k.startswith(("figure_","appearance_")) for k in new):
        selection = {k:v for k,v in selection.items() if k not in keys and k!="profile_media" and not k.startswith(("figure_","appearance_"))}
        selection.update({k:v for k,v in new.items() if k in keys or k.startswith(("figure_","appearance_")) and k!="figure_media"})
        if (selection.get("ref") or selection.get("name")) and not selection.get("job"):
            selection["_attach_description"] = True
    same_media = all(previous.get(k,"")==selection.get(k,"") for k in ("name","ref"))
    if same_media and selection.get("ref"):
        for key in ("stage","generation"):
            if key in previous:
                selection[key] = previous[key]
    if same_media and "picture_basis" in previous:
        selection["picture_basis"] = previous["picture_basis"]
    if same_media and selection.get("ref"):
        for k in ("dependencies","word_dependencies","visual_inputs"):
            if k in previous:
                selection[k] = previous[k]
    if (not same_media and not selection.get("name") and (previous.get("name") or previous.get("ref")) and
            selection["mode"]=="existing" and not any(k in new for k in keys)):
        for k in keys:
            if k in previous and k!="media_only":
                selection[k] = previous[k]
        if previous.get("profile_media"):
            selection["profile_media"] = previous["profile_media"]
    return selection


def _selection_change(previous, new):
    if not isinstance(new, dict) or any(not isinstance(v, str) or len(v)>2000 for v in new.values()):
        raise ValueError("资产选择内容无效")
    mode = new.get("mode", "h3")
    if mode == "h3":
        return {"mode":"h3"}
    if mode == "stage":
        if not new.get("stage") or set(new) != {"mode","stage"}:
            raise ValueError("请先摆放角色。")
        return {"mode":"stage", "stage":new["stage"]}
    if mode == "text":
        return {"mode":"text"}
    if mode == "existing":
        if new.get("ref"):
            return dict(mode=mode, ref=new["ref"])
        return dict(mode=mode, name=new.get("name", ""))
    if mode not in ("auto", "interactive"):
        raise ValueError("未知资产选择方式")
    prompt = new.get("prompt", "")
    base = new.get("base_ref", "")
    placements = {k:v.strip() for k,v in new.items() if k.startswith("placement_") and v.strip()}
    if (previous.get("mode") == mode and previous.get("prompt") == prompt
            and previous.get("base_ref", "") == base
            and placements == {k:v for k,v in previous.items() if k.startswith("placement_")}):
        return dict(previous)
    return dict(mode=mode, prompt=prompt, **placements, **({"base_ref":base} if base else {}))


def _direct_acts(acts, cuts, seeds):
    from tela_production.application import timing_for_act
    from tela_production.checks import SEGMENT_MODES, DRIFT_MODES

    ids = [a["id"] for a in acts]
    if (not isinstance(cuts, dict) or cuts.keys() - set(ids[1:])
            or not isinstance(seeds, dict) or seeds.keys() - set(ids)):
        raise ValueError("请核对需要调整的幕号，首幕只能作为开场")
    for i, act in enumerate(acts):
        key = act["id"]
        if key in seeds:
            seed = seeds[key]
            if type(seed) is not int or not 0 <= seed < 2**53:
                raise ValueError("返工种子无效")
            act["seed"] = seed
        if key not in cuts:
            if i:
                act["transition"] = "hard_cut"
            continue
        cut = cuts[key]
        if (not isinstance(cut, dict) or cut.keys() - {"transition","context_length","drift_control","anchor_strength","continue_from"}
                or cut.get("transition") not in SEGMENT_MODES or cut.get("drift_control","off") not in DRIFT_MODES):
            raise ValueError(f"第 {i+1} 幕连接方式无效")
        if "continue_from" in cut and (cut["continue_from"] not in ids[:i]
                or cut["transition"] not in ("video_only","audio_video")):
            raise ValueError(f"第 {i+1} 幕请从之前的幕中选择画面或音画续接来源")
        act.update(cut)
        strength = act.get("anchor_strength", 0.25)
        if (type(strength) not in (int,float) or not 0 <= strength <= 1
                or ("anchor_strength" in act and "anchor" not in act.get("drift_control","off"))):
            raise ValueError(f"第 {i+1} 幕请启用画面色调与纹理校正，强度应在 0 到 1 之间")
        try:
            timing_for_act(dict(act, duration_seconds=1), False)
        except ValueError as exc:
            raise ValueError(f"第 {i+1} 幕请核对漂移控制和重叠帧数，重叠须为 5、22、39 等，每次增加 17 帧") from exc


def _resolve(draft, choices, times, cuts, seeds):
    _direct_acts(draft["acts"], cuts, seeds)
    draft.update(cuts=cuts, seeds=seeds)
    draft["slots"].extend(s for s in draft["overrides"] if s["slot_id"] in choices)
    frames = [s for s in draft["slots"] if s["kind"] in ("first_frame","last_frame")]
    for frame in frames:
        layout = "layout:" + draft["acts"][frame["acts"][0]-1]["shot_ids"][0]
        if layout in choices:
            frame["depends_on"][0] = layout
    draft["slots"] = [s for s in draft["slots"] if s not in frames] + frames
    _fill(draft, choices, times)


def _identities(draft):
    from tela_production.reference_prompt import effective_identity
    items = {b["slot_id"]: b for b in draft["bindings"]}
    grouped = {}
    for i, act in enumerate(draft["acts"], 1):
        layout = items.get("layout:"+act["shot_ids"][0])
        if layout is None:
            layout = items[_layout_for(draft, i)["slot_id"]]
        for rid in act["present"]:
            portrait = items.get("portrait:"+rid)
            text, source = effective_identity(draft["script"], rid, portrait, layout)
            row = grouped.setdefault((rid, text, source), dict(role_id=rid, identity_en=text,
                                                             source=source, acts=[]))
            row["acts"].append(i)
    return list(grouped.values())


def _check_inputs(base, request):
    if base["input_hash"] == request.get("expected_input_hash"):
        return
    previous = request.get("expected_slot_hashes")
    changed = {key for key, value in base["slot_hashes"].items()
               if isinstance(previous, dict) and previous.get(key) != value}
    # The hash of a layout also includes all its upstream selections. Name the
    # changed source once instead of listing every dependent frame.
    labels = [s["label"] for s in base["slots"]
              if s["slot_id"] in changed and changed.isdisjoint(s["depends_on"])]
    detail = "（"+"、".join(labels)+"）" if labels else ""
    raise Conflict("素材或描述已更新"+detail+"。请保存当前改动，核对本次角色外貌后再制作。")


def _preview_plan(draft):
    """Incomplete edits may be saved. Only inspect and confirm require a valid plan."""
    if draft["errors"] or "preflight" in draft or "preflight_error" in draft:
        return
    from tela_production import compile_application
    try:
        document = handoff(draft)
        draft["preflight"] = assess(document, compile_application(document, base_seed=WEB_SEED).plan)
    except ValueError as exc:
        draft["preflight_error"] = str(exc)


def application(name, title, request=None):
    """Save deltas against an immutable script version. Never trust client job/result fields."""
    from webapp.services import application_media, visual_options
    record = library.get_storyboard(name)
    script = record["json"]
    draft = describe(script)
    path = _path(draft["board_hash"], title)
    with _LOCK:
        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        from webapp.services.scene_review import selections
        reviews = saved.get("image_reviews", {})
        # Cuts, overrides and seeds in previous projects are keyed by act number.
        # Never reassign one of those numbers to a different group on reopen.
        legacy_groups = bool(saved) and "sampling_groups" not in saved
        if legacy_groups:
            draft = describe(script, legacy_groups=True)
        draft["execution_changes"] = record.get("execution_changes", [])
        draft["authoring"] = record.get("authoring", {})
        groups = [a["shot_ids"] for a in draft["acts"]]
        if saved.get("sampling_groups", groups) != groups:
            raise Conflict("采样分组已变化，请新建制作方案后核对分镜。")
        overrides = {s["slot_id"]:s for s in _overrides(draft)}
        slots = {s["slot_id"]:s for s in draft["slots"]} | overrides
        draft["overrides"] = list(overrides.values())
        revision = digest(saved)
        choices, times = saved.get("choices", {}), saved.get("times", {})
        # Normalize legacy choices only in this draft. The saved revision and
        # the original confirmed handoff stay unchanged until the next save.
        draft["restored_portraits"] = []
        for key, choice in choices.items():
            region = choice.pop("region", None)
            if region and key in slots and slots[key]["kind"] == "portrait":
                draft["restored_portraits"].append(slots[key]["label"])
        # Older drafts have no per-image stamp. Compare against the last
        # saved options, never the new values arriving in this request.
        for key, choice in choices.items():
            if key in slots and "picture_basis" not in choice:
                basis = _picture_settings(slots[key]["kind"], choice,
                    saved.get("visual_style") or script.get("look"), saved.get("video_size", visual_options.DEFAULT_SIZE))
                if basis:
                    choice["picture_basis"] = basis
        cuts, seeds = saved.get("cuts", {}), saved.get("seeds", {})
        if not saved:
            cuts = _recommended_cuts(draft["acts"])
        if request is not None:
            if not isinstance(request, dict):
                raise ValueError("制作方案需要对象")
            if request.get("board_hash") != draft["board_hash"] or request.get("revision") != revision:
                raise Conflict("剧本或方案已更新，请重新打开核对")
            if draft["execution_changes"] and request.get("action") == "confirm":
                raise ValueError("请先回到剧本更新或核对英文执行描述。变动项为" + "、".join(draft["execution_changes"]))
            changes = request.get("changes", {})
            # Compare the saved selections against disk before applying local edits.
            # Also require the hash on older clients if they use library assets.
            check = (request.get("action") == "confirm" and (
                "expected_input_hash" in request or any(c.get("name") for c in choices.values()))) or (
                request.get("action") == "approve" and "expected_input_hash" in request)
            if check:
                base = copy.deepcopy(draft)
                visual_options.configure(base, saved.get("visual_style",""), saved.get("video_size", visual_options.DEFAULT_SIZE))
                _resolve(base, copy.deepcopy(choices), times, cuts, seeds)
                _check_inputs(base, request)
            cuts, seeds = request.get("cuts", cuts), request.get("seeds", seeds)
            times = request.get("times", times)
            if not isinstance(times, dict) or not isinstance(changes, dict) or changes.keys() - slots.keys():
                raise ValueError("无法识别时长或插槽，请重新核对")
            for key, value in changes.items():
                if key in overrides and value == {"mode":"inherit"}:
                    choices.pop(key, None)
                else:
                    changed = _change(choices.get(key, {}), value)
                    if "stage" in value and changed.get("ref") and changed["mode"]=="existing":
                        _stage(value["stage"], slots[key])
                        changed["stage"] = value["stage"]
                    if slots[key]["kind"]=="composition" and changed["mode"] in ("interactive","auto"):
                        prior = choices.get(key, {})
                        if not changed.get("ref"):
                            if prior.get("previous_layout"):
                                changed["previous_layout"] = prior["previous_layout"]
                            elif prior.get("ref"):
                                changed["previous_layout"] = prior
                    if changed.get("base_ref"):
                        if slots[key]["kind"] == "voice" or not application_media.media_path(changed["base_ref"], False).is_file():
                            raise ValueError("请提供有效的参考图")
                    choices[key] = changed
        params = request or {}
        look = params.get("visual_style", saved.get("visual_style", ""))
        size = params.get("video_size", saved.get("video_size", visual_options.DEFAULT_SIZE))
        visual_options.configure(draft, look, size)
        _resolve(draft, choices, times, cuts, seeds)
        if request is not None:
            action = request.get("action", "save")
            if action == "confirm" and request.get("reviewed_input_hash", draft["input_hash"]) != draft["input_hash"]:
                raise Conflict("预览后素材或描述已变动，请重新核对本次外貌。")
            if action == "identities":
                return dict(identities=_identities(draft), input_hash=draft["input_hash"])
            if action == "reference":
                # Resolve the full selected original, without saving the draft.
                item = next((b for b in draft["bindings"] if b["slot_id"] == request.get("slot_id")), None)
                if not item or item["kind"] == "voice" or not item.get("source"):
                    raise ValueError("请先选择或生成一张图片")
                return {"ref":application_media.input_image(item)}
            if action in ("generate", "repeat_seed", "poll", "approve","restore_layout"):
                if action=="approve" and changes and request.get("slot_id") in slots:
                    slot=slots[request["slot_id"]]
                    if slot["kind"]=="composition" and set(changes).intersection(slot["depends_on"]):
                        raise Conflict("上游素材有未保存的调整，请先保存方案，再核对构图。")
                application_media.advance(draft, action, request.get("slot_id"))
                _fill(draft, choices, times)
            elif action in ("inspect", "confirm"):
                if draft["errors"]:
                    raise ValueError("、".join(draft["errors"]))
                from tela_production import compile_application
                try:
                    document = handoff(draft)
                    result = compile_application(document, base_seed=WEB_SEED)
                    draft["audit"] = result.audit
                    draft["preflight"] = assess(document, result.plan)
                except ValueError as exc:
                    for i, act in enumerate(draft["acts"], 1):
                        if str(exc).startswith(act["shot_ids"][0]+".context_length:"):
                            raise ValueError(f"第 {i} 幕重叠帧数过多，请缩短重叠或增加来源幕的交付时长。") from exc
                        if str(exc).startswith(act["shot_ids"][0]+": overlap must be shorter"):
                            raise ValueError(f"第 {i} 幕重叠不能覆盖整段锚点画面，请减少重叠帧数。") from exc
                        if str(exc).startswith(act["shot_ids"][0]+".references.voices: Ref2VA"):
                            raise ValueError(f"第 {i} 幕指定了音色，需同时提供画面参考。"
                                             "可补角色图、场景图或构图，或将音色改为仅用文字或自由生成。") from exc
                    raise
                if action == "inspect":
                    return dict(audit=draft["audit"], bindings=draft["bindings"], preflight=draft["preflight"],
                                identities=_identities(draft), input_hash=draft["input_hash"])
                if request.get("reviewed_plan", draft["preflight"]["review_id"]) != draft["preflight"]["review_id"]:
                    raise Conflict("预检后计划或风险已变化，请重新核对。")
            elif action != "save":
                raise ValueError("未知操作")
            saved = dict(title=title, choices=choices, times=times)
            if look:
                saved["visual_style"] = look
            if size != visual_options.DEFAULT_SIZE:
                saved["video_size"] = size
            reviews = request.get("image_reviews", reviews)
            _preview_plan(draft)
            reviews = selections(draft.get("preflight", {}), reviews)
            if reviews:
                saved["image_reviews"] = reviews
            if not legacy_groups:
                saved["sampling_groups"] = groups
            if cuts:
                saved["cuts"] = cuts
            if seeds:
                saved["seeds"] = seeds
            if action == "confirm":
                saved["confirmed"] = handoff(draft)
                saved["input_hash"] = draft["input_hash"]
                saved["accepted_review"] = draft["preflight"]["review_id"]
            write_json(path, saved)
            revision = digest(saved)
        titles = sorted({json.loads(p.read_text(encoding="utf-8"))["title"] for p in path.parent.glob("*.json")})
        from webapp.services.production_review import application_notes, profile_gaps
        _preview_plan(draft)
        return dict(draft, title=title, titles=titles, review_notes=application_notes(draft),
                    image_reviews=selections(draft.get("preflight", {}), reviews),
                    identities=_identities(draft),
                    profile_gaps=profile_gaps(draft),
                    revision=revision, confirmed=not draft["execution_changes"] and bool(draft.get("preflight"))
                    and saved.get("accepted_review") == draft["preflight"]["review_id"]
                    and saved.get("confirmed") == handoff(draft)
                    and saved.get("input_hash", draft["input_hash"]) == draft["input_hash"]
                    if not draft["errors"] else False,
                    presets=application_media.available(), characters=library.list_characters(), environments=library.list_scenes())


def _listeners(draft):
    """Only project unambiguous, unchanged source dialogue onto this revision."""
    from collections import defaultdict
    script = draft["script"]
    roles = {r["name"]:r["id"] for r in script["roles"]}
    lines = draft.get("authoring", {}).get("intent", {}).get("lines", [])
    targets, matches = defaultdict(list), defaultdict(list)
    for line in lines:
        key = (roles.get(line["speaker"]), line["text"])
        targets[key].append(roles.get(line.get("listener")))
    for shot in script["shots"]:
        for e in shot["events"]:
            if e["type"] == "dialogue" and e["id"] not in script.get("thought_staging", {}):
                matches[e["character"], e["text"]].append(e["id"])
    result = {}
    for key, ids in matches.items():
        receivers = targets.get(key, [])
        if len(receivers) == len(ids) and len(set(receivers)) == 1 and receivers[0] not in (None, key[0]):
            result.update(dict.fromkeys(ids, receivers[0]))
    return result


def handoff(draft):
    from . import shot_pairs
    if draft["errors"]:
        raise ValueError("存在未解决的制作要求")
    bindings = []
    acts = [{k:v for k,v in act.items() if k != "needs_duration"} for act in draft["acts"]]
    listeners = _listeners(draft)
    pairs = shot_pairs.clean(draft["script"], draft.get("authoring", {}).get("shot_pairs"))
    for act in acts:
        if framed := {k:pairs[k] for k in act["event_ids"] if k in pairs}:
            act["shot_pairs"] = framed
        addressed = {k:listeners[k] for k in act["event_ids"] if k in listeners}
        if addressed:
            act["listeners"] = addressed
    for slot, item in zip(draft["slots"], draft["bindings"], strict=True):
        choice = draft["choices"].get(slot["slot_id"], {})
        layout = choice.get("stage")
        text_stage = choice.get("mode") == "stage"
        if layout and (text_stage or item["status"]=="ready"):
            layers = _stage(layout, slot)["layers"]
            for index in slot["acts"]:
                act = acts[index-1]
                if not slot.get("shot_id") and "layout:"+act["shot_ids"][0] in draft["choices"]:
                    continue
                positions = dict(act.get("blocking_en", {}))
                for layer in layers:
                    position = _stage_position(layer, act, draft["script"]["roles"])
                    if text_stage:
                        # The canvas anchors y at the bottom edge, not the center.
                        center = round((layer["y"] - layer["h"] / 2) * 100)
                        height = round(layer["h"] * 100)
                        position += (f", center {center} percent from the top, "
                                     f"about {height} percent of frame height")
                    positions[layer["id"]] = position
                act["blocking_en"] = positions
                # Explicit layouts apply to their whole scope, including a shared scene.
                act["position_overrides"] = [layer["id"] for layer in layers]
        if slot.get("scoped") and slot.get("scene_id"):
            for i in slot["acts"]:
                ids = draft["acts"][i-1]["shot_ids"]
                if "layout:"+ids[0] in draft["choices"]:
                    continue
                for sid in ids:
                    local = dict(item, shot_id=sid, slot_id="group:"+sid)
                    local.pop("scene_id")
                    bindings.append(local)
        elif slot["slot_id"].startswith("layout:") or (slot.get("role_id") and slot.get("shot_id")):
            for i, shot in enumerate(draft["acts"][slot["acts"][0]-1]["shot_ids"]):
                bindings.append(dict(item, shot_id=shot, slot_id=item["slot_id"]+(f":{i}" if i else "")))
        else:
            bindings.append(item)
    canvas = {"video_size": draft["video_size"]} if draft.get("video_size", "960x544") != "960x544" else {}
    if slow := draft.get("authoring", {}).get("slow_events"):
        canvas["slow_events"] = slow
    return dict(schema=SCHEMA, script=draft["script"], scenes=draft["scenes"], **canvas,
                acts=acts,
                bindings=bindings)
