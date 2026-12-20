"""Review the authored timeline before choosing any assets. No I/O or generation."""
from __future__ import annotations

import re
from copy import deepcopy

from tela_production import compile_application
from tela_production.reference_prompt import MAX_SAMPLE_FRAMES, MIN_SAMPLE_FRAMES, frame_advice, split_hint, split_points
from webapp.services import script_application as application

_VIEW = re.compile(r"监控机位|监控视角|监控画面|俯拍|俯视|鸟瞰|高机位|仰拍|低机位|"
                   r"\b(?:surveillance|cctv|overhead|bird.s.eye|high.angle|low.angle)\b", re.I)
_COUNT = re.compile(r"[两二三四五六七八九十\d]+(?:次|下|声|遍)|\b(?:twice|thrice|\d+ times)\b", re.I)
_EATING = re.compile(r"吃菜|喝酒|进食|咀嚼|喝水|喝茶|喝汤|\b(?:eat|drink|chew)(?:s|ing)?\b", re.I)
_TURN = re.compile(r"忽然|突然|随即|然后|随后|转而|眼睛一亮|\b(?:suddenly|then)\b", re.I)
_HAN = re.compile(r"[\u3400-\u9fff]")
_RESOLUTION = re.compile(r"眼(?:睛|前)一亮|豁然开朗|灵光一闪|如释重负|精神一振|想到(?:了)?办法|^有了[！!。]?$|\b(?:brightens|eyes light up|relieved|got it)\b", re.I)
_WORRY = re.compile(r"面露难色|愁眉苦脸|眉头紧锁|愁容满面|不知所措|陷入焦虑|\b(?:looks worried|frowns|at a loss)\b", re.I)


def _default_plan(draft):
    acts = deepcopy(draft["acts"])
    application._direct_acts(acts, application._recommended_cuts(acts), {})
    document = {key: draft[key] for key in ("schema", "script", "scenes")}
    return compile_application(dict(document, acts=acts, bindings=[]), base_seed=0).plan["shots"]


def _options(draft, plan, index, slow_events):
    """Offer only edits which actually fix this act when recompiled."""
    from mie_craft.script.beats import grid
    from tela_production.preflight import performance_seconds
    from . import director

    board = draft["script"]
    act, original = draft["acts"][index], plan[index]
    if board.get("timing_mode") != "net_v1" or len(act["shot_ids"]) != 1:
        return []
    shots = board["shots"]
    slot = next(i for i,s in enumerate(shots) if s["id"] == act["shot_ids"][0])
    events = shots[slot]["events"]
    history = original["context_length"]
    choices = []

    def offer(mode, change, after=""):
        try:
            edited = director.apply(board, change)
            candidate = application.describe(edited)
            actual = _default_plan(candidate)
        except ValueError:
            return False
        count = 1 if mode == "tight" else 2
        parts = actual[index:index+count]
        if len(actual) != len(plan)+count-1 or len(parts) != count:
            return False
        expected = [a["event_ids"] for a in draft["acts"]]
        expected[index:index+1] = [[e["id"] for e in s["events"]] for s in edited["shots"][slot:slot+count]]
        if expected != [a["event_ids"] for a in candidate["acts"]]:
            return False
        for old, new in zip(plan[:index]+plan[index+1:], actual[:index]+actual[index+count:]):
            if (old["length"], old["context_length"]) != (new["length"], new["context_length"]):
                return False
        if any(frame_advice(s["length"]) for s in parts):
            return False
        if count == 2 and parts[1]["context_length"] != (22 if mode == "video_only" else 0):
            return False
        choices.append(dict(mode=mode, plan=change, after=after, frames=[s["length"] for s in parts],
                            seconds=[round((s["length"]-s["context_length"])/24, 2) for s in parts]))
        return True

    def minimum(rows, h):
        return grid(max(1, performance_seconds(board, {"events":rows}, slow_events)), h)

    if minimum(events, history) + history <= MAX_SAMPLE_FRAMES:
        offer("tight", dict(timing=[dict(shot=slot+1,seconds=(MAX_SAMPLE_FRAMES-history)/24)]))
    starts = []
    pos = 1
    for shot in shots:
        starts.append(pos)
        pos += len(shot["events"])
    points = split_points(events, board, original)
    # Prefer the end of a line over separating its setup from its speaker.
    points.sort(key=lambda i: events[i-1]["type"] != "dialogue")
    for mode,h in (("video_only",22),("hard_cut",0)):
        for i in points:
            left, right = minimum(events[:i], history), minimum(events[i:], h)
            # Keep the original playing time to the nearest legal pair of lengths.
            spare = original["length"] - history - left - right
            for _ in range(round(spare / 17)):
                if left + history <= right + h:
                    left += 17
                else:
                    right += 17
            if frame_advice(left+history) or frame_advice(right+h):
                continue
            connection = dict(mode=mode,reason="在完整表演之间分段，保留台词顺序。")
            change = dict(starts=sorted(starts+[starts[slot]+i]),
                          connections=[dict(shot=slot+2,connection=connection)],
                          timing=[dict(shot=slot+1,seconds=left/24),dict(shot=slot+2,seconds=right/24)])
            if offer(mode, change, events[i-1]["text"]):
                break
        if len(choices) >= 2:
            break
    return choices


def _merge_short_pair(draft, plan, slow_events):
    """Offer one reversible edit. Keep all other boundaries, timing and performances."""
    from mie_craft.script.beats import grid
    from tela_production.preflight import performance_seconds
    from . import director

    board, acts = draft["script"], draft["acts"]
    shots = board["shots"]
    if board.get("timing_mode") != "net_v1" or len(shots) != len(acts) or any(
            a["shot_ids"] != [s["id"]] for a, s in zip(acts, shots)):
        return
    starts = [1]
    for shot in shots[:-1]:
        starts.append(starts[-1] + len(shot["events"]))
    for i in range(len(acts)-1):
        a, b = acts[i:i+2]
        if a["scene_id"] != b["scene_id"] or b["transition"] != "hard_cut":
            continue
        if any(act["transition"] not in ("start", "hard_cut") for act in acts[i:i+3]):
            continue
        pair = plan[i:i+2]
        if any(s["length"] >= MIN_SAMPLE_FRAMES or s["context_length"] for s in pair):
            continue
        joined = shots[i]["events"] + shots[i+1]["events"]
        seconds = sum(s["length"] for s in pair) / 24
        need = performance_seconds(board, {"events": joined}, slow_events)
        frames = max(grid(need, 0), grid(seconds, 0, nearest=True))
        if frame_advice(frames):
            continue
        change = dict(starts=starts[:i+1]+starts[i+2:], timing=[dict(shot=i+1, seconds=frames/24)])
        try:
            candidate = application.describe(director.apply(board, change))
            compiled = _default_plan(candidate)
        except ValueError:
            continue
        ids = [act["event_ids"] for act in acts]
        ids[i:i+2] = [a["event_ids"] + b["event_ids"]]
        if ids != [act["event_ids"] for act in candidate["acts"]]:
            continue
        lengths = [(s["length"], s["context_length"]) for s in plan]
        lengths[i:i+2] = [(frames, 0)]
        if lengths == [(s["length"], s["context_length"]) for s in compiled]:
            return dict(shots=[i+1, i+2], seconds=round(frames/24, 2), plan=change)


def delivery(draft, *, offer_choices=False, slow_events=()):
    board = draft["script"]
    roles = {r["id"]: r["name"] for r in board["roles"]}
    shots = {s["id"]: s for s in board["shots"]}
    events = {e["id"]: e for s in shots.values() for e in s["events"]}
    stages = board.get("thought_staging", {})
    findings, visits, recommendations = [], [], []
    report = dict(schema="mie.h3.script-delivery.v1", board_hash=draft["board_hash"],
                  acts=visits, checks=findings, references=recommendations, compiled=False)

    def flag(code, message, acts=(), event_ids=()):
        findings.append(dict(code=code, message=message, acts=list(acts), event_ids=list(event_ids)))

    scenes = {s["id"]: s for s in draft["scenes"]}
    for slot in draft["slots"]:
        repeat = slot["kind"] == "composition" and len(slot["acts"]) > 1
        if slot["strong"]:
            recommendations.append(dict(slot_id=slot["slot_id"], label=slot["label"], acts=slot["acts"],
                                        reason="回到同一布景时核对背景、站位和人物比例" if repeat else slot["reason"]))

    plan = None
    missing = [i for i, a in enumerate(draft["acts"], 1) if a["duration_seconds"] is None]
    if missing:
        flag("timing", "跨场拆分后还没有逐幕时长，请在应用时确认。", missing)
    else:
        try:
            plan = _default_plan(draft)
            report["compiled"] = True
        except ValueError as exc:
            flag("compile", f"默认方案未能编排，请检查分幕和连接方式。{exc}")

    visual = board["execution"]
    if board.get("light") == "custom" and len({a["scene_id"] for a in draft["acts"]}) > 1:
        flag("shared_light", "多场景共用一段自定义光照。若各场景的时间或灯光不同，请将差异写进各自的场景描述，避免每一幕都带上其他地点的灯光。",
             range(1, len(draft["acts"]) + 1))
    authored = " ".join(str(src.get(k) or "") for src in (board, visual)
                        for k in ("setting", "scene", "visible_state", "constraints"))
    if plan and _VIEW.search(authored) and not any(
            _VIEW.search(line) for sh in plan for line in sh["prompt"] if "<d>" not in line):
        flag("camera", "剧本写了特殊机位，默认画面描述未体现。请核对对应幕的摄影机位置和取景范围。")

    spoken_blocking = []
    previous = None
    for i, act in enumerate(draft["acts"], 1):
        scene = scenes[act["scene_id"]]
        rows = [events[k] for k in act["event_ids"]]
        lines = [e for e in rows if e["type"] == "dialogue"]
        times = [e["id"] for e in lines if re.search(r"\d{1,2}点\d{1,2}分", e["text"])]
        if times:
            flag("spoken_time", "报时含数字，请在定稿时确认读法，试听时核对时分。已确认的原话保持不变。",
                 [i], times)
        actions = [e for e in rows if e["type"] != "dialogue"]
        beats = board.get("event_beats", {})
        for action in actions:
            beat = beats.get(action["id"])
            if beat and re.search(r"压低声音|提高音量|笑着说", action["text"]):
                wrong = [e["id"] for e in lines if beats.get(e["id"]) == beat
                         and e["character"] != action["character"]]
                if wrong:
                    flag("voice_beat", "发声动作与别人的台词同拍。请核对说话人，将语气动作并入本人对白。", [i], [action["id"], *wrong])
        cast = [roles[r] for r in act["present"]]
        silent = [roles[r] for r in act["silent"]]
        off = [roles[r] for r in act["offscreen_speakers"]]
        visits.append(dict(number=i, scene=scene["name"], scene_id=scene["id"], kind=scene["kind"],
                           present=cast, silent=silent, offscreen=off, event_ids=act["event_ids"],
                           blocking={roles[r]: v for r, v in act["blocking"].items()}))
        prompt = plan[i-1]["prompt"] if plan else []
        if plan and (advice := frame_advice(plan[i-1]["length"])):
            flag("frame_range", advice + split_hint(rows, board, plan[i-1]), [i], act["event_ids"])
            if plan[i-1]["length"] > MAX_SAMPLE_FRAMES:
                findings[-1].update(frames=plan[i-1]["length"], seconds=round(
                    (plan[i-1]["length"]-plan[i-1]["context_length"])/24,2),
                    choices=_options(draft,plan,i-1,slow_events) if offer_choices else [])
        definitions = [line for line in prompt if "<Subject " in line and "<d>" not in line]
        if lines and any(_HAN.search(pos) and any(pos in line for line in definitions)
                         for pos in act["blocking"].values()):
            spoken_blocking.append(i)
        if previous and scene["kind"] == "fantasy" and previous["type"] == "action":
            stage = stages.get(rows[0]["id"], {})
            if (previous["character"] == rows[0]["character"] and _TURN.search(previous["text"])
                    and _TURN.search(stage.get("performance", ""))):
                flag("performance", "切入幻想前后都有情绪转折，请核对动作是否提前或重复。",
                     [i-1, i], [previous["id"], rows[0]["id"]])
        if previous and scene["kind"] != "fantasy" and visits[-2]["kind"] == "fantasy":
            before = stages.get(previous["id"], {}).get("performance", "") + "\n" + previous["text"]
            first = rows[0]
            if (first["character"] == previous["character"] and first["type"] == "action"
                    and (_RESOLUTION.search(before) or _RESOLUTION.search(previous["text"]))
                    and _WORRY.search(first["text"])):
                flag("emotion_return", f"{roles[first['character']]}在第 {i-1} 幕结尾已有转机，"
                     f"第 {i} 幕开场又显得为难。请确认是刻意掩饰还是需要延续上一幕的反应。",
                     [i-1, i], [previous["id"], first["id"]])
        previous = rows[-1]
        if off and any("lips remain completely closed" in line for line in prompt):
            eating = [e["id"] for e in actions if _EATING.search(e["text"])]
            if eating:
                flag("mouth", "画外发声要求闭嘴，画内还有吃喝动作，请区分咀嚼和说话口型。", [i], eating)
        if not lines:
            counts = [e["id"] for e in actions if _COUNT.search(e["text"])]
            if counts:
                flag("count", "仅靠动作描述难以保证次数，请逐次核对动作、声音和反应。", [i], counts)
        if (len(lines) >= 4 and any(e["character"] in act["offscreen_speakers"] for e in lines)
                and any(e["character"] in act["present"] for e in lines)
                and sum(a["character"] != b["character"] for a, b in zip(lines, lines[1:])) >= 3):
            flag("alternation", "这段有多轮画内外对话，优先保留完整问答，逐句核对声线、开口者和尾音。",
                 [i], [e["id"] for e in lines])
        if (i > 1 and lines and lines[0]["character"] in act["offscreen_speakers"]
                and sum(c.isalnum() for c in lines[0]["text"]) <= 4
                and any(e["character"] in act["present"] for e in lines[1:])):
            flag("offscreen_opening", "本段由简短画外对白开场，画内人物可能代说。请核对口型，能合并时保留前一轮对话。",
                 [i], [lines[0]["id"]])
        for sid in act["shot_ids"]:
            shot = shots[sid]
            dialogue = [e for e in shot["events"] if e["type"] == "dialogue"]
            if not dialogue and len(shot["events"]) >= 3 and not shot.get("camera_cuts"):
                flag("silent_beats", "多个无对白动作挤在一个镜头里，请确认观众能看清关键道具和反应。", [i],
                     [e["id"] for e in shot["events"]])
    if spoken_blocking:
        flag("blocking", "中文站位进入了模型的人物描述，存在误读风险。请在应用时核对，保留剧本中的中文站位。",
             spoken_blocking)
    guidance = report["guidance"] = []
    short = []
    for item in findings:
        if item["code"] == "shared_light":
            item["level"] = "info"
            guidance.append("多个场景共用灯光设置。如果各场景光线应该不同，预览时请留意换场效果。")
        elif item["code"] == "frame_range" and plan[item["acts"][0]-1]["length"] < MIN_SAMPLE_FRAMES:
            item["level"] = "info"
            short.extend(item["acts"])
    if short:
        guidance.append("第 " + "、".join(map(str, short)) + " 幕较短，预览时留意台词和动作是否完整。")
    if offer_choices and len(short) >= 2 and all(item.get("level") == "info" for item in findings):
        if option := _merge_short_pair(draft, plan, slow_events):
            report["merge"] = option
    return report
