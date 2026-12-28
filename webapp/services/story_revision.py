"""Apply camera and performance changes against the visible authoring timeline."""

import json
import math
import re
from copy import deepcopy

from webapp.services import autodraft
from webapp.services import story_outline as outline
from webapp.services.performance import authoring_cues

_PLAN = """你为已经确认的剧本做局部修改。只返回 JSON 差异，不重写全稿。用户最后的要求优先。
按时间读讨论，助手的猜测和被否决的方案不是作者指令。若最后只点了生成，以讨论中已确定的要求为准。
事件号一律引用输入中的旧编号（整数，非某幕的条号）。不要输出 execution、英文动作、角色ID、时长。
{"edits":[{"event":2,"framing":"medium_close_up","before":[{"actor":"人名","type":"action","text":"拿着手机"}]}],
 "visits":[{"start":1,"name":"客厅","en":"living room","blocking":{"人名":"沙发上"},"framing":"medium_shot"}]}
edits 中每个受影响的旧编号限一项，未改的事件省略。before、after 是插入的事件数组。改某一条原话或动作只给 text。删除用 remove:true。
例如把某句提问前的原动作换成新动作，引用该动作自己的编号，只给 {"edits":[{"event":5,"text":"新动作"}]}。禁止再插入旧动作或在对白前重复动作。
当观众需要看清台词所指或要处置的道具时，先让它清楚入画。上一拍已建立且仍可见时直接沿用，避免和另一件手持物混淆。画外提及无需展示。边说边操作只写一次，放在本人对白的 during。可用切镜省略不重要的换手、找物过程，保留关键因果。
换地点或改动作时，核对本幕的中英文站位和动作所需的场景条件，不照搬上幕姿势。
一段内同一个人持续拿着同一件道具，首次写明即可，不要每句前重复拿起。
未明确要求改词，原对白逐字保留，不能在插入动作里重述。多人同步表演只用一条 action，actors 为人名数组。新增对白用 dialogue。同步语气和表情在该条 edits 内写 delivery 或 during，例如 {"event":3,"delivery":{"text":"放轻音量","en":"softly"},"during":{"text":"微笑","en":"smiling"}}，清除某项用 null。只在前后独立动作时用 before 和 after。
framing 表示该事件前切换景别，限 two_shot、medium_shot、medium_close_up、close_up、wide_shot。移除镜头切换用 null。
只有确实改地点、在场关系或构图时才写 visits。给出完整场景切换顺序，首段 start=1，新场景从该编号（含 before）开始。每段都给简短中英文地点和画面中所有人物的站位。
切景或切回由 visits 表达。镜头切换、分屏、叠化绝不能写成人物进出场。只有人物在场内真实进出才用 enter 或 exit。
不同地点打电话时分别声明各自地点，当地只有接电话的人在场，不要让他们面对面。动作写拿手机等，不要增加接话。
分屏是独立的一段画面，使用新地点名、两人的 blocking，并额外给 split={"left":"左侧人名","right":"右侧人名"}。叠化进入时另设 transition="dissolve"。
最后一句才分屏时，分屏 start 指向最后一句，不要提前。切回同一地点使用原地点名。非分屏和非叠化时省略对应字段。
涉及换演员名单、心声演法的整体重写、改变画风或时长等上述操作无法表达的修改，才返回 {"rewrite":true}。
不要因为改镜头或分屏而请求重写。"""


def _source(board):
    from mie_craft.script import contract
    names = {r["id"]: r["name"] for r in board["roles"]}
    rows = []
    for i, shot in enumerate(board["shots"], 1):
        cuts = {c["before_event"]: c["framing"] for c in shot.get("camera_cuts", [])}
        for e in shot["events"]:
            key = e["id"]
            row = {"actor": names[e["character"]], "type": e["type"], "text": e["text"], "shot": i}
            row.update(contract.speech_cues(e))
            beat = board.get("event_beats", {}).get(key)
            if beat:
                row["beat"] = beat
                if key in board.get("sustained_actions", {}):
                    row["through"] = board["sustained_actions"][key]
                if beat in board.get("beat_pauses", {}):
                    row["pause_after_beat"] = board["beat_pauses"][beat]
            for attr, field in (("location", "event_locations"), ("staging", "thought_staging")):
                if key in board.get(field, {}):
                    row[attr] = board[field][key]
            if key in board.get("action_participants", {}):
                row["actors"] = [names[r] for r in board["action_participants"][key]]
            if key in cuts:
                row["framing"] = cuts[key]
            rows.append(row)
    return rows


def _indexed(items, field, allowed):
    if not isinstance(items, list):
        raise ValueError("edits 和 visits 必须是数组。")  # noqa: TRY004 - retryable model output
    result = {}
    for row in items:
        key = row.get(field) if isinstance(row, dict) else None
        if type(key) is not int or key not in allowed or key in result:
            raise ValueError(f"{field} 需引用编辑范围内不重复的旧事件号。")
        result[key] = row
    return result


def _scene(entry, roles):
    from mie_craft.script.contract import FRAMINGS

    (place,) = outline._declarations([entry], roles)
    cast = {r["name"]: i for i, r in enumerate(roles, 1) if r["presence"] == "on_screen"}
    if place["blocking"].keys() - cast.keys():
        raise ValueError("画外角色不能列入画面站位。")
    if entry.get("split") is not None:
        panels = entry["split"]
        if (
            not isinstance(panels, dict)
            or set(panels) != {"left", "right"}
            or any(not isinstance(n, str) or n not in cast for n in panels.values())
            or len(set(panels.values())) != 2
            or set(panels.values()) != set(place["blocking"])
        ):
            raise ValueError("分屏需要两位不同的出镜人物，左右人名必须与 blocking 一致。")
        place["split"] = panels
        place["blocking"] = {panels["left"]: "左侧画面", panels["right"]: "右侧画面"}
        place["blocking_en"] = {panels["left"]: "in the left panel", panels["right"]: "in the right panel"}
        if "split screen" not in place["en"].lower().replace("-", " "):
            place["en"] = "Split screen: " + place["en"]
    if entry.get("transition") not in (None, "cut", "dissolve"):
        raise ValueError("场景过渡仅支持直接切换或 dissolve 叠化。")
    if entry.get("transition") == "dissolve":
        place["transition"] = "dissolve"
        place["en"] = "Dissolve into " + place["en"]
    if entry.get("framing"):
        if entry["framing"] not in FRAMINGS:
            raise ValueError("请使用支持的景别。")
        place["framing"] = entry["framing"]
        place["en"] += ", " + entry["framing"].replace("_", " ")
    place["en"] = outline._english_location(place["en"], stage="revision")
    return place


def _retime(board, regroup=False):
    """Keep existing timing when feasible. Only re-budget when the event count requires it."""
    from mie_craft.script import contract

    if not regroup:
        try:
            contract.allocate_frames(board)
            return
        except ValueError:
            pass
    if board.get("timing_mode") == "net_v1":
        from mie_craft.script.beats import grid, history
        for i, shot in enumerate(board["shots"]):
            seconds = contract.estimate_shot_seconds(shot, asset=board, rate=5.5, beat_seconds=1.2, travel_seconds=2)
            shot["duration_seconds"] = grid(max(1, seconds), history(shot,i)) / 24
        board["target_duration_seconds"] = sum(s["duration_seconds"] for s in board["shots"])
        return
    overlap = board["continuation_overlap_frames"]
    total = 0
    for i, shot in enumerate(board["shots"]):
        duration = max(1, contract.estimate_shot_seconds(shot))
        frames = math.ceil((duration * 24 + (overlap if i else 0) - 5) / 17) * 17 + 5
        total += frames - (overlap if i else 0)
        shot["duration_seconds"] = frames / 24
    board["target_duration_seconds"] = total / 24


def apply_plan(base, plan, target=""):
    """Resolve old anchors once, then derive the V2 script and all ID maps together."""
    from mie_craft.script import contract

    board = deepcopy(base)
    roles, shots = board["roles"], board["shots"]
    numbers = {role["name"]: i for i, role in enumerate(roles)}
    events = [(s, e) for s in shots for e in s["events"]]
    scope = {i for i, (s, _) in enumerate(events, 1) if not target or s["id"] == target}
    edits = _indexed(plan.get("edits", []), "event", scope)
    visits = _indexed(plan.get("visits", []), "start", scope)
    if visits and (min(scope) != min(visits) or (target and len(shots) > 1)):
        raise ValueError("重排场景需要全剧范围并从第 1 条开始；局部镜头请只使用 edits。")
    if not edits and not visits:
        raise ValueError("没有可应用的修改，请指定要调整的条目。")
    places = {i: _scene(v, roles) for i, v in visits.items()}
    if places:
        opening = places[1]
        board["setting"] = (
            opening["name"] + "。" + "，".join(k + "在" + v for k, v in opening["blocking"].items())
        )
        for role in roles:
            role["initially_visible"] = role["name"] in opening["blocking"]
        if "scene" in board:
            board["scene"] = opening["name"]
    new_shots, lines = [], []
    keys = {}
    groups, stages, locations, directions = {}, {}, {}, {}
    cuts = {c["before_event"]: c["framing"] for s in shots for c in s.get("camera_cuts", [])}
    place = None
    for i, (shot, old) in enumerate(events, 1):
        key, edit = old["id"], edits.get(i, {})
        if not isinstance(edit.get("remove", False), bool) or not isinstance(edit.get("text", ""), str):
            raise ValueError("remove 必须是布尔值，text 必须是文字。")  # noqa: TRY004 - retryable model output
        if set(edit) - {"event", "text", "before", "after", "remove", "framing", "delivery","during"}:
            raise ValueError("修改只使用 event、text、before、after、remove、framing。")
        if places:
            place = places.get(i, place)
        else:
            place = base.get("event_locations", {}).get(key, place)
        if (not places and old is shot["events"][0]) or i in places:
            new_shots.append(
                {
                    "id": f"scene_{len(new_shots) + 1:02d}",
                    "duration_seconds": shot["duration_seconds"],
                    "events": [],
                    **({"connection": shot["connection"]} if not places and "connection" in shot else {}),
                }
            )
        out = new_shots[-1]

        def inserted(values):
            if values == []:
                return []
            rows = outline._events(values, roles)
            if any(row["type"] not in ("dialogue", "action", "enter", "exit") for row in rows):
                raise ValueError("心声更改请使用整体改写。")
            return [
                (
                    {
                        "role": numbers[row["actor"]],
                        "text": row["text"],
                        "type": row["type"],
                        "language": board["language"],
                        **authoring_cues(row),
                    },
                    row.get("actors"),
                    False,
                )
                for row in rows
            ]

        parts = inserted(edit.get("before", []))
        if not edit.get("remove"):
            parts.append(
                (
                    {
                        "role": int(old["character"].split("_")[-1]) - 1,
                        "type": old["type"],
                        "text": edit.get("text", old["text"]),
                        "language": old["language"],
                        **{k:edit.get(k, old.get(k)) for k in ("delivery","during") if edit.get(k, old.get(k)) is not None},
                    },
                    None,
                    True,
                )
            )
        parts += inserted(edit.get("after", []))
        framing = edit.get("framing", cuts.get(key))
        for j, (item, actors, original) in enumerate(parts):
            index = len(lines) + 1
            eid = f"event_{index:03d}"
            lines.append(autodraft._event_line(index, item, len(roles), board["language"]))
            if not j and framing:
                if framing not in contract.FRAMINGS:
                    raise ValueError("镜头景别无效。")
                if out["events"]:
                    out.setdefault("camera_cuts", []).append({"before_event": eid, "framing": framing})
                elif index == 1:
                    board["camera"]["framing"] = framing
                elif not places:
                    raise ValueError("分镜首条不能使用镜内切换，请指定场景的开场景别。")
            if place:
                locations[eid] = place
            if original:
                keys[key] = eid
                if key in base.get("thought_staging", {}):
                    stages[eid] = base["thought_staging"][key]
                if key in base.get("action_participants", {}):
                    groups[eid] = base["action_participants"][key]
            elif actors:
                groups[eid] = [roles[numbers[n]]["id"] for n in actors]
            if item["type"] != "dialogue" and original and old["text"] == item["text"]:
                directions[eid] = base["execution"]["directions"][key]
            out["events"].append(
                {
                    "id": eid,
                    "type": item["type"],
                    "text": item["text"],
                    "character": roles[item["role"]]["id"],
                    "language": item["language"],
                    **authoring_cues(item),
                }
            )
    if any(not shot["events"] for shot in new_shots):
        raise ValueError("修改后存在空镜，请保留至少一条动作或对白。")
    for field, values in (
        ("event_locations", locations),
        ("action_participants", groups),
        ("thought_staging", stages),
    ):
        if values or field in board:
            board[field] = values
    board["shots"] = new_shots
    if any({"text", "before", "after", "remove"} & edit.keys() for edit in edits.values()):
        board["source_script"] = "\n".join(lines)
    from .beat_edit import remap
    remap(base, board, keys)
    board["execution"]["directions"] = directions
    regroup = bool(places) and [len(s["events"]) for s in new_shots] != [len(s["events"]) for s in shots]
    _retime(board, regroup=regroup)
    try:
        validated = contract.validate_v2(board, _check_execution=False)
    except ValueError as exc:
        if "enter event requires" in str(exc) or "exit event requires" in str(exc):
            raise ValueError(
                "已有站位与进出场冲突。切换画面请只声明 visits，不要再次让已在场人物入场。"
            ) from exc
        raise
    return validated, bool(places)


def _complete_execution(draft, restaged):
    """Only translate missing action rows and changed opening geography."""
    from mie_craft.script import contract
    from mie_craft.script.review import check_execution_grounding

    original = draft["execution"]
    actions = [
        e
        for shot in draft["shots"]
        for e in shot["events"]
        if e["type"] != "dialogue" and e["id"] not in original["directions"]
    ]
    if not actions and not restaged:
        return contract.tag_cast(draft)
    subjects = contract.shared_subjects(draft, actions)
    shape = {
        "directions": {
            e["id"]: contract.character_refs(subjects.get(e["id"], autodraft._actor_label(e["character"], draft["roles"]))) + " ..."
            for e in actions
        }
    }
    if restaged:
        shape.update(setting="...", visible_state="...")
    context = {
        "人物": {r["name"]: contract.character_refs(autodraft._actor_label(r["id"], draft["roles"])) for r in draft["roles"]},
        "开场": draft["setting"],
        "动作": actions,
        "输出模板": shape,
    }

    def read(data):
        translations = data.get("directions", {})
        if not isinstance(translations, dict) or set(translations) != set(shape["directions"]):
            raise ValueError("只需逐项翻译模板列出的全部动作，编号必须与模板一致。")
        mirror = deepcopy(original)
        mirror["directions"].update(translations)
        if restaged:
            for key in ("setting", "visible_state"):
                mirror[key] = data.get(key, "")
            if draft.get("scene"):
                mirror["scene"] = draft["event_locations"]["event_001"]["en"]
        candidate = contract.validate_v2(dict(draft, execution=mirror))
        contract.tag_cast(candidate)
        check_execution_grounding(candidate)
        return candidate

    return outline._ask(
        autodraft._connector(),
        "只返回输出模板的 JSON，英文填充省略号，保留每条动作的英文主语和编号。"
        "只翻译可见表演，禁止增补递物、外观、对白、否定句。"
        "setting 和 visible_state 如有则只描述开场站位。动作和站位都用 <Character 2> 这样的编号指称人物，勿写职业或性别。",
        json.dumps(context, ensure_ascii=False),
        read,
    )


def _locked_panels(board, plan, target):
    """Reframe a call without accepting narrative edits in camera-only mode."""
    from webapp.services.director import LOCKED

    visits = plan["visits"]
    if target and len(board["shots"]) > 1:
        raise ValueError("跨镜调整分屏请先切回全剧，当前稿已保留。")
    if (set(plan) != {"visits"} or not isinstance(visits, list) or not visits or
            not all(isinstance(v, dict) and set(v) <= {"start", "name", "en", "blocking", "blocking_en",
                                                        "split", "transition", "framing"} for v in visits)):
        raise ValueError(LOCKED)
    original = board.get("event_locations", {})
    if not any(v.get("split") for v in visits) and not any(v.get("split") or "split-screen" in v.get("en", "").lower().replace(" ", "-") for v in original.values()):
        raise ValueError(LOCKED)
    result, restaged = apply_plan(board, plan, target)
    locations = result["event_locations"]
    for eid, place in locations.items():
        previous = original.get(eid)
        if (previous and previous["blocking"].keys() == place["blocking"].keys()
                and not place.get("split") and not previous.get("split")):
            locations[eid] = deepcopy(previous)
    if original.get("event_001") == locations["event_001"]:
        # A late split must not regenerate the opening geography.
        for field in ("setting", "roles", "scene"):
            if field in board:
                result[field] = deepcopy(board[field])
        restaged = False
    for shot in result["shots"]:
        for event in shot["events"]:
            visible = result["event_locations"][event["id"]]["blocking"]
            role = next(r for r in result["roles"] if r["id"] == event["character"])
            if role["presence"] == "on_screen" and role["name"] not in visible:
                raise ValueError(f"请让{role['name']}在其表演时入画，并保留原发言顺序。")
    return result, restaged


def revise(base, discussion):
    """Read only post-acceptance turns. Never treat the assistant's prose as V2 JSON."""
    from mie_craft.script import contract
    from mie_craft.script.review import check_execution_grounding

    if not isinstance(base, dict) or not isinstance(discussion, dict):
        raise ValueError("请打开需要修改的剧本。")  # noqa: TRY004 - invalid request payload
    board = contract.validate_v2(base)
    turns = discussion.get("turns", [])
    note = discussion.get("instruction", "")
    target = discussion.get("target") or ""
    if (
        not isinstance(turns, list)
        or len(turns) > 40
        or not isinstance(note, str)
        or len(note) > 6000
        or any(
            not isinstance(t, dict)
            or t.get("role") not in ("user", "assistant")
            or not isinstance(t.get("content"), str)
            or len(t["content"]) > 6000
            for t in turns
        )
    ):
        raise ValueError("本次讨论过长，请把最终修改要求写在输入框。")
    if not isinstance(target, str) or (target and target not in {s["id"] for s in board["shots"]}):
        raise ValueError("要修改的分镜已变化，请重新选择。")
    if "director_plan" not in discussion and not note.strip() and not any(t["role"] == "user" and t["content"].strip() for t in turns):
        raise ValueError("请先说明要修改的地方。")
    rows = _source(board)
    latest = note.strip() or next((t["content"] for t in reversed(turns) if t["role"] == "user"), "")
    action_only = re.match(r"^(?:请)?只(?:把|将)[^。\n]{0,50}动作(?:换成|改成|替换为|改为)", latest)
    lock_lines = re.search(
        r"(?:台词|原话|对白)[、和顺序都全部保持]*不变|保留[^。]{0,8}(?:原话|台词|对白)", latest
    )
    context = {
        "人物": [r["name"] for r in board["roles"]],
        "原场景": board.get("setting", ""),
        "原稿": dict(enumerate(rows, 1)),
        "审核表": outline._reading_refs({"events": rows, "setting": board.get("setting", "")}),
        "修改范围": target or "全剧",
        "讨论": [{t["role"]: t["content"]} for t in turns],
        "最后要求": note,
    }
    if discussion.get("edit_story") is not True or "director_plan" in discussion:
        from webapp.services import director, shot_pairs
        from webapp.services.production_review import storyboard_warnings

        previous = shot_pairs.clean(board, discussion.get("shot_pairs"))
        pairs = previous
        if "director_plan" in discussion:
            asset, pairs = shot_pairs.compose(board, discussion["director_plan"], previous, target, manual=True)
        else:
            names = {r["id"]: r["name"] for r in board["roles"]}
            for row, event in zip(rows, (e for s in board["shots"] for e in s["events"])):
                if pair := previous.get(event["id"]):
                    row["pair"] = {k: names[v] if k != "behind" else v for k, v in pair.items()}
            context["默认拍法"] = board["camera"]
            context["当前要执行的作者要求"] = latest
            context["规则"] = "原稿已经包含上次采纳或预览的调整。只改本轮新增要求。仅调整停顿时只交 timing，seconds 是新的镜头总时长。"
            shot_starts = {}
            for number, row in enumerate(rows, 1):
                shot_starts.setdefault(row["shot"], number)
            context["分镜"] = [
                dict(镜号=i, 起始事件=shot_starts[i], 秒数=round(s["duration_seconds"], 2),
                     可修改=not target or target == s["id"],
                     与上一镜的连接=s.get("connection"))
                for i, s in enumerate(board["shots"], 1)
            ]
            # An assistant discussing panels may have described the change as a new
            # scene. Check camera-only alternatives once before asking to unlock.
            recheck = bool(turns)
            def read_camera(plan):
                nonlocal recheck, pairs
                if plan in ({"blocked": "story"}, {"blocked": "camera"}):
                    if recheck:
                        recheck = False
                        raise ValueError("请仅核对作者最后的实际拍摄要求。若只是改变已有地点的入画范围或分屏时机，请只交 visits。确实要改剧情才再次返回 blocked。")
                    return plan
                if isinstance(plan, dict) and "visits" in plan:
                    if any(value for k, value in plan.items() if k != "visits"):
                        raise ValueError("分屏调整只返回 visits。不要同时提交剧情改动、切点或时长。")
                    layout = _locked_panels(board, {"visits": plan["visits"]}, target)
                    if layout[0]["event_locations"] == board.get("event_locations") and layout[0]["shots"] == board["shots"]:
                        raise ValueError("这些分屏安排与当前稿相同。若只调整时长，请仅提交 timing。")
                    return layout
                updated, pairs = shot_pairs.compose(board, plan, previous, target)
                return updated

            asset = outline._ask(autodraft._connector(), director.SYSTEM,
                                 json.dumps(context, ensure_ascii=False), read_camera)
            if isinstance(asset, tuple):
                from .beat_edit import fill_positions
                asset = _complete_execution(*asset)
                fill_positions(asset)
                director.complete_connections(asset)
                asset = contract.validate_v2(asset)
                check_execution_grounding(asset)
                pairs = shot_pairs.clean(asset, previous)
            if "blocked" in asset:
                director.apply(board, asset, target)
        if asset == board and pairs == previous:
            raise ValueError("本轮没有改变分镜，已保留之前的版本。请指定要调整的镜号和内容。")
        result = {"json": asset, "notes": storyboard_warnings(asset)}
        if pairs or previous:
            result["shot_pairs"] = pairs
        if asset.get("event_locations") != board.get("event_locations") and discussion.get("author_intent"):
            from . import material
            intent = material.checked(discussion["author_intent"])
            # Retire only the superseded panel instruction. Keep confirmed performances.
            rules = [d for d in intent["directives"] if d["kind"] != "split"]
            did = max((int(d["id"][1:]) for d in intent["directives"]), default=0) + 1
            rules.append(dict(id=f"d{did}", kind="camera", evidence=latest[:500]))
            result["author_intent"] = material.checked(dict(intent, directives=rules))
        return result
    replacements, _ = outline._revision_targets(latest, context["审核表"], rows)
    if replacements:
        context["逐字替换"] = replacements
    if action_only:
        context["限制"] = "只改一条已有动作，只交 edits，引用旧动作编号和新的 text。"

    def read(data):
        if action_only:
            changes = data.get("edits")
            change = changes[0] if isinstance(changes, list) and len(changes) == 1 else None
            key = change.get("event") if isinstance(change, dict) else None
            if (
                type(key) is not int
                or not 1 <= key <= len(rows)
                or set(change) != {"event", "text"}
                or rows[key - 1]["type"] != "action"
                or data.get("visits")
                or data.get("rewrite")
            ):
                raise ValueError(context["限制"])
        if data.get("rewrite") is True:
            if target or lock_lines or replacements:
                raise ValueError("请使用局部 edits/visits 保留已锁定的内容。")
            return None
        try:
            if replacements:
                edits = _indexed(data.get("edits", []), "event", range(1, len(rows) + 1))
                if any(
                    edits.get(i, {}).get("text") != text or edits[i].get("remove")
                    for i, text in replacements.items()
                ):
                    raise ValueError("请用 edits 的 text 逐字替换指定旧编号的对白。")
            draft, restaged = apply_plan(board, data, target)

            def lines(asset, overrides):
                return [
                    (e["actor"], overrides.get(i, e["text"]))
                    for i, e in enumerate(_source(asset), 1)
                    if e["type"] == "dialogue"
                ]

            if lock_lines and lines(board, replacements) != lines(draft, {}):
                raise ValueError("请原样保留所有对白、说话人及顺序。")
            return draft, restaged
        except (TypeError, KeyError, IndexError) as exc:
            raise ValueError("请核对修改中的编号、人物和场景字段。") from exc

    result = outline._ask(autodraft._connector(), _PLAN, json.dumps(context, ensure_ascii=False), read)
    if result is None:
        return autodraft.storyboard(
            "revise",
            json.dumps(context, ensure_ascii=False),
            base_asset=board,
            name=board["name"],
            language=board["language"],
            shot_count=0,
        )
    draft = _complete_execution(*result)
    from webapp.services.director import complete_connections
    complete_connections(draft)
    asset = contract.validate_v2(draft)
    check_execution_grounding(asset)
    from webapp.services.production_review import storyboard_warnings
    return {"json": asset, "notes": storyboard_warnings(asset)}
