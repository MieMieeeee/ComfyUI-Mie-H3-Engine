"""Direct a confirmed V2 story through camera, shot connections and timing."""

import math
from copy import deepcopy

from mie_craft.script import contract
from tela_production.preflight import estimate as review_estimate
from . import shot_pairs

CONNECTION_RULES = """
分镜连接规则：首镜直接开场。同一场景的连续表演优先完整保留，尤其是画外提问与画内回答。轮流说话、换语言、切景别都不要求另起采样段。
同场只换景别或切向说话人，用镜内切点。同场多个分镜默认省略 connection，应用阶段会在时长允许时合并采样。不要按固定秒数、台词数或发言人机械拆段。
时长应容纳原话、动作和已声明的停顿。末字接近片尾但发音完整、听感自然即可，不强加片尾留白，不凭感叹号推断喊叫或延时。
必须拆段时，优先选自然停顿，保留完整节拍和问答，避免让很短的画外追问单独带着最后一句回答起段。
只在确实需要独立采样的边界指定 connection。只和紧邻的上一镜比较，分别判断画面动作是否接着演、原声是否需要跨过切点。
硬切 hard_cut：两者都重新开始。换时空、明确要求独立重拍、进入幻想及切回现实通常硬切。回到旧场景不能继承刚结束的幻想画面。
画面续接 video_only：同一机位下动作或运镜连续，声音另起。例如手刚推门，下一镜继续推开门，声音换成室内声。
声音续接 audio_only：画面另起，旁白、电话声音或环境声确实要跨切点。例如从出租屋切到早餐摊，上一句旁白仍在继续。
音画续接 audio_video：同一连续表演的动作和原声都延续。例如跟拍人物边走边说，跨镜不停步也不断句。
先判断原声，再判断画面。仅当作者指定声音跨切，或具体台词、电话声、环境声在切点仍未结束时续接声音。两句独立旁白之间换时空默认硬切，要求留白或重新起声时也硬切。
相同角色、音色或地点本身不构成续接理由。已确定必须独立采样且没有连续性依据时硬切。
独立连接点要另起分镜。说明具体接住哪段动作或声音，或为什么换场，不填帧数、模型、参数，不把规则写进剧情或执行提示词。
"""

PLANNER_CONNECTIONS = CONNECTION_RULES + """
V2 分镜扩展：首镜及允许合并采样的同场分镜省略 connection。独立采样的后续镜头增加 connection 对象，含 mode 和 reason。
例如 {"mode":"audio_only","reason":"画面切到清晨的早餐摊，出租屋那句旁白还在继续。"}。reason 用简短中文，最多 120 字。
"""


def complete_connections(board):
    """Fill omissions only on new drafts. Preserve the director's explicit decisions."""
    from webapp.services.script_application import _locations
    shots = board.get("shots", [])
    if all("connection" in s for s in shots[1:]):
        return board
    places = {e["id"]: (p.get("kind", "reality"), p["name"], p.get("id")) for _, e, p, _, _ in _locations(board)}
    for prev, shot in zip(shots, shots[1:]):
        if "connection" in shot:
            continue
        a, b = prev["events"][-1], shot["events"][0]
        left, right = places[a["id"]], places[b["id"]]
        if left == right:
            continue
        mode, reason = "hard_cut", "切换到另一处场景，前一场的声画在此结束。"
        if left[0] != right[0]:
            reason = "切入主观幻想，现场声画在此停下。" if right[0] == "fantasy" else "结束幻想，回到现实的画面和声音。"
        shot["connection"] = dict(mode=mode, reason=reason)
    return board

PERFORMANCE_RULE = "新增、删除或改变角色的动作、表情、台词属于修改剧情，即使是无声的小动作。只调整已有表演的拍法或留白才属于分镜。"

SYSTEM = """你负责已确认剧本的分镜。剧情已锁定，人物、实际地点、表演、对白和顺序沿用。画面可以裁切，单人画面与分屏可以互换，包括把全程分屏改为末尾才分屏。这是可执行的拍法，禁止因此返回 blocked。
按用户最新指令和已采纳的讨论给出最小拍法差异。只返回 JSON，省略无关项，禁止返回剧本或改写文字。
{"camera":{"framing":"medium_shot","movement":"locked","perspective":"observer"},
 "cuts":[{"event":3,"framing":"close_up"}],"timing":[{"shot":1,"seconds":6}]}
camera 是所有镜头的默认拍法。景别 two_shot 双人景、medium_shot 中景、medium_close_up 中近景、close_up 特写、wide_shot 远景。
运镜 locked 固定、gentle_follow 轻跟随。视角 observer 旁观、first_person 第一人称。指定单镜时不能改变其他镜头。
cuts 用原稿的全局事件号（整数），在该条之前切景别，移除用 framing:null。镜内切换从本镜第二条起，首条沿用默认拍法。
同场跟随说话人时，开场景别填 camera.framing，换人时在对应画内对白前用 cuts 切中近景或特写。同一人连说保持镜头，不填 starts。切点不能同时是新镜起点。
timing 用镜号（整数），秒数为该镜总时长，给已有表演留时间。不要增加动作来表达停顿。未要求改时长时省略 timing。
用户明确要求拆分或合并分镜时，另给 starts 数组，列出全剧新镜头起始事件号，首项 1，严格递增。
仅全剧范围可重分镜，不能合并不同地点。timing 此时用新镜号。没有要求重分镜就省略 starts。
优先识别分屏调整。若调整已有两地通话的单人画面/分屏切换时，保持地点、人物和表演不变，单独返回 {"visits":[{"start":1,"name":"甲的客厅","en":"Living room","blocking":{"甲":"坐在沙发上"},"blocking_en":{"甲":"seated on the sofa"}},{"start":2,"name":"两地分屏","en":"Two separate living rooms","blocking":{"甲":"左屏沙发上","乙":"右屏桌旁"},"blocking_en":{"甲":"left panel on the sofa","乙":"right panel by the desk"},"split":{"left":"甲","right":"乙"}}]}。
visits 覆盖全剧，从事件1开始，每次换画面才新建一项，start 为原稿全局事件编号。每个单人画面只列本地可见人物，同一人连续说话合并。仅分屏段有 split，左右人物按实际原名写。最后一幕才分屏时，前面按发言人切单人画面，最后反应或最后一句才开始分屏。严禁用 two_shot 代替两地分屏。绝不另加事件、时长、进出场。地点 en 只写简短英文环境。
若用户要求改剧情或拍法无法表示，只返回 {"blocked":"story"} 或 {"blocked":"camera"}，不要擅自替换为其他修改。"""
SYSTEM += "\n" + shot_pairs.RULE + "\n" + PERFORMANCE_RULE + CONNECTION_RULES + """
修改与上一镜的连接用 connections 数组，例如 {"connections":[{"shot":2,"connection":{"mode":"audio_only","reason":"画面换场，继续上一镜的旁白。"}}]}。
只填要修改的镜号，首镜不能指定。拆合分镜时用新镜号。修改连接不改剧情、时长和镜内景别。"""

LOCKED = "设计拍法时剧情已锁定。要改人物、场景、动作或对白，请点击「返回剧情」修改。"


def _entries(items, key, value, allowed):
    seen = set()
    if not isinstance(items, list):
        raise ValueError("请用列表给出镜头调整。")
    for item in items:
        if not isinstance(item, dict) or set(item) != {key, value}:
            raise ValueError(LOCKED)
        index = item[key]
        if type(index) is not int or index not in allowed or index in seen:
            raise ValueError("请核对镜号、条目编号和当前修改范围，不要重复指定。")
        seen.add(index)
        yield index, item[value]


def _regroup(board, events, starts, boundaries):
    if (not isinstance(starts, list) or not 1 <= len(starts) <= 20
            or any(type(v) is not int or not 1 <= v <= len(events) for v in starts)
            or starts[0] != 1 or starts != sorted(set(starts))):
        raise ValueError("分镜起点需从第 1 条开始，依次递增，最多 20 镜。")
    old = {tuple(e["id"] for e in s["events"]): s["duration_seconds"] for s in board["shots"]}
    links = {s["events"][0]["id"]: s["connection"] for s in board["shots"] if "connection" in s}
    shots = []
    for i, (start, stop) in enumerate(zip(starts, starts[1:] + [len(events) + 1])):
        group = events[start-1:stop-1]
        ids = tuple(e["id"] for e in group)
        if ids not in old and boundaries.intersection(ids[1:]):
            raise ValueError("请在切换场景时保留分镜边界。")
        shot = dict(id=f"scene_{i+1:02d}", events=group)
        if i and ids[0] in links:
            shot["connection"] = links[ids[0]]
        overlap = board["continuation_overlap_frames"] if i and board.get("timing_mode") != "net_v1" else 0
        estimate = contract.estimate_shot_seconds(shot, asset=board)
        if board.get("timing_mode") == "net_v1" and ids not in old:
            estimate = review_estimate(shot, asset=board)
        minimum = max(1, estimate) * 24 + overlap
        frames = math.ceil((minimum - 5) / 17) * 17 + 5
        shot["duration_seconds"] = max(old.get(ids, 0), frames / 24)
        shots.append(shot)
    board["shots"] = shots


def apply_suggestion(base, plan, target="", *, allow_unchanged=False):
    """Resolve duplicate opening/cut instructions only for one continuous shot."""
    from webapp.services.script_application import _locations

    shots = base["shots"]
    if (len(shots) != 1 or not isinstance(plan, dict) or not plan.get("cuts")
            or not isinstance(plan.get("camera", {}), dict)):
        return apply(base, plan, target, allow_unchanged=allow_unchanged)

    events = shots[0]["events"]
    entries = dict(_entries(plan["cuts"], "event", "framing", range(1, len(events)+1)))
    starts = plan.get("starts", [1])
    places = {(p.get("kind"), p["name"], p.get("id")) for _, _, p, _, _ in _locations(base)}
    if len(places) != 1:
        return apply(base, plan, target, allow_unchanged=allow_unchanged)
    # A model may express every internal cut twice. Keep the original timing
    # only when there are no independent shot edits or changes of location.
    if (isinstance(starts, list) and len(starts) > 1 and all(type(i) is int for i in starts)
            and starts == [1] + sorted(i for i, v in entries.items() if i > 1 and v is not None)
            and not plan.get("timing") and not plan.get("connections")):
        plan = {k: v for k, v in plan.items() if k != "starts"}
    if entries.get(1) is not None and plan.get("starts", [1]) == [1]:
        camera = plan.get("camera", {})
        if camera.get("framing", entries[1]) != entries[1]:
            raise ValueError("开场景别不一致，请只用 camera.framing 指定开场景别。")
        plan = dict(plan, camera={**camera, "framing": entries[1]},
                    cuts=[c for c in plan["cuts"] if c["event"] != 1])
    return apply(base, plan, target, allow_unchanged=allow_unchanged)


def apply(base, plan, target="", *, allow_unchanged=False):
    """Only copy events from the validated source. Never consume model-authored events."""
    from webapp.services.script_application import _locations

    if not isinstance(plan, dict) or set(plan) - {"camera", "cuts", "timing", "starts", "connections"}:
        if plan == {"blocked": "camera"}:
            raise ValueError("当前支持全剧默认拍法、镜间连接、镜内切换景别、拆合分镜和时长。请换一种调整方式。")
        raise ValueError(LOCKED)
    board = deepcopy(base)
    shots = board["shots"]
    if target and not any(s["id"] == target for s in shots):
        raise ValueError("请重新选择要修改的镜头。")
    if target and ("starts" in plan or (len(shots) > 1 and plan.get("camera"))):
        raise ValueError("默认拍法和拆合分镜会影响其他镜头，请先切回全剧。")
    camera = plan.get("camera", {})
    if not isinstance(camera, dict) or set(camera) - set(board["camera"]):
        raise ValueError("请只调整景别、运镜或视角。")
    board["camera"].update(camera)
    events = [event for shot in shots for event in shot["events"]]
    # Use the application's own visit rules, including returns from imagined locations.
    boundaries, previous = set(), None
    for _, event, place, _, _ in _locations(board):
        key = (place.get("kind", "reality"), place["name"])
        if key != previous:
            boundaries.add(event["id"])
        previous = key
    cuts = {c["before_event"]: c["framing"] for s in shots for c in s.get("camera_cuts", [])}
    if "starts" in plan:
        _regroup(board, events, plan["starts"], boundaries)
    shots = board["shots"]
    scope = {i for i, s in enumerate(shots, 1) if not target or s["id"] == target}
    for i, connection in _entries(plan.get("connections", []), "shot", "connection", scope - {1}):
        shots[i-1]["connection"] = deepcopy(connection)
    if "starts" in plan:
        complete_connections(board)
    in_scope = {e["id"] for i in scope for e in shots[i-1]["events"]}
    indices = {i for i, e in enumerate(events, 1) if e["id"] in in_scope}
    for i, framing in _entries(plan.get("cuts", []), "event", "framing", indices):
        eid = events[i-1]["id"]
        if framing is None:
            cuts.pop(eid, None)
        elif eid in boundaries:
            raise ValueError("换场首条沿用默认拍法，请在同场内的后续条目切换景别。")
        elif framing in contract.FRAMINGS:
            cuts[eid] = framing
        else:
            raise ValueError("请指定支持的景别。")
    for shot in shots:
        if shot["events"][0]["id"] in cuts:
            first = events.index(shot["events"][0]) + 1
            raise ValueError(f"第 {first} 条同时是分镜开场和镜内切点。只切景别时请保留切点，取消在这里拆镜。"
                             "确需拆镜时请移除该条切点。")
        values = [dict(before_event=e["id"], framing=cuts[e["id"]])
                  for e in shot["events"] if e["id"] in cuts]
        if values or "camera_cuts" in shot:
            shot["camera_cuts"] = values
    for i, seconds in _entries(plan.get("timing", []), "shot", "seconds", scope):
        if type(seconds) not in (float, int) or not 0 < seconds <= 30:
            raise ValueError("每镜时长须在 0 到 30 秒之间。")
        if board.get("timing_mode") == "net_v1":
            from mie_craft.script.beats import grid, history
            shots[i-1]["duration_seconds"] = grid(seconds, history(shots[i-1], i-1), nearest=True) / 24
        else:
            shots[i-1]["duration_seconds"] = (round((seconds * 24 - 5) / 17) * 17 + 5) / 24
    net_change = board.get("timing_mode") == "net_v1" and ("starts" in plan or plan.get("connections"))
    if net_change:
        from mie_craft.script.beats import grid, history, validate
        validate(board)
        for i, shot in enumerate(shots):
            h = history(shot, i)
            shot["duration_seconds"] = grid(shot["duration_seconds"], h) / 24
    if plan.get("timing") or "starts" in plan or net_change:
        frames = [round(s["duration_seconds"] * 24) for s in shots]
        overlap = 0 if board.get("timing_mode") == "net_v1" else board["continuation_overlap_frames"]
        board["target_duration_seconds"] = (sum(frames) - (len(shots)-1)*overlap) / 24
        try:
            if contract.allocate_frames(board) != frames:
                raise ValueError("duration redistribution")
        except ValueError as exc:
            estimates = "、".join(f"第 {i} 镜 {s['duration_seconds']:.2f} 秒（表演估算 {review_estimate(s, asset=board):.2f} 秒）"
                                 for i, s in enumerate(shots, 1) if i in scope)
            raise ValueError(f"这些时长无法分配给当前表演，请核对时长或切点。{estimates}") from exc
    result = contract.validate_v2(board)
    if result == base and not allow_unchanged:
        raise ValueError("拍法没有变化，请指定新的连接方式、景别、切点或时长。")
    return result

def _budget(shot, board, history_frames, slow_events=()):
    """Net frames. Keep speech headroom only where the normal performance fits."""
    from mie_craft.script.beats import grid
    from tela_production.reference_prompt import MAX_SAMPLE_FRAMES
    from tela_production.preflight import performance_seconds
    normal = performance_seconds(board, shot, slow_events)
    slow = review_estimate(shot, asset=board, rate=4.)
    needed = grid(max(1, normal), history_frames)
    preferred = grid((normal + slow) / 2, history_frames, nearest=True)
    limit = MAX_SAMPLE_FRAMES - history_frames
    if needed <= limit:
        preferred = min(preferred, limit)
    return needed, max(needed, preferred)


def _balanced_parts(board, events, slow_events):
    """Fewest feasible samples first, then balance their lengths at whole beats."""
    from tela_production.reference_prompt import MAX_SAMPLE_FRAMES
    beats = board["event_beats"]
    ids = [e["id"] for e in events]
    spans = board.get("sustained_actions", {})
    cuts = [0]
    for i, key in enumerate(ids[1:], 1):
        if beats[key] == beats[ids[i-1]] or any(a < key <= b for a,b in spans.items()):
            continue
        cuts.append(i)
    cuts.append(len(events))
    best = {0: (0, 0, [])}
    for j, start in enumerate(cuts[:-1]):
        count, cost, parts = best[start]
        for end in cuts[j+1:]:
            rows = events[start:end]
            minimum, frames = _budget(dict(events=rows), board, 0, slow_events)
            # Never break up a single long line or an indivisible performance.
            if minimum > MAX_SAMPLE_FRAMES and end != cuts[j+1]:
                break
            option = (count+1, cost+frames**2)
            if end not in best or option < best[end][:2]:
                best[end] = (*option, [*parts, (rows, frames)])
    return best[len(events)][2]


def plan_visits(board, cut_before, slow_events):
    """Build default shots from the same scene visits used by application."""
    from .script_application import _split_visits
    bind_cuts(board, cut_before)
    visits, _ = _split_visits(board)
    shots = []
    for visit in visits["shots"]:
        for i, (events, frames) in enumerate(_balanced_parts(board, visit["events"], slow_events)):
            shot = dict(id=f"scene_{len(shots)+1:02d}", events=events, duration_seconds=frames/24)
            if i:
                shot["connection"] = dict(mode="hard_cut", reason="在完整节拍之间切镜，保留两段表演。")
            elif "connection" in visit:
                shot["connection"] = visit["connection"]
            shots.append(shot)
    board["shots"] = shots
    complete_connections(board)
    board["target_duration_seconds"] = sum(s["duration_seconds"] for s in shots)


def initial_duration(confirmed):
    """Budget the confirmed outline before Craft assigns shots and event IDs."""
    events = [dict(e, id=f"event_{i:03d}") for i, e in enumerate(confirmed["events"], 1)]
    shot = {"events": events}
    board = dict(confirmed, timing_mode="net_v1")
    _, frames = _budget(shot, board, 0, confirmed.get("slow_events"))
    # The planner validates a lone line before attaching the approved beats.
    # Its two-grid slack cap must not reject this provisional header.
    if len(events) == 1 and events[0]["type"] == "dialogue":
        from mie_craft.script.beats import grid
        frames = min(frames, grid(max(1, contract.estimate_shot_seconds(shot)), 0) + 2 * 17)
    return min(600, frames / 24)


def fit_initial_budget(board, *, fixed=False, slow_events=()):
    """Recheck the actual shots, including history. Never truncate a full beat."""
    from mie_craft.script.beats import history
    from tela_production.reference_prompt import MAX_SAMPLE_FRAMES
    if board.get("timing_mode") != "net_v1":
        return []
    notes = []
    durations = []
    for i, shot in enumerate(board["shots"]):
        seconds = shot["duration_seconds"]
        h = history(shot, i)
        frames, preferred = _budget(shot, board, h, slow_events)
        if frames + h > MAX_SAMPLE_FRAMES:
            notes.append(f"第 {i+1} 镜表演预计需 {frames/24:.2f} 秒，超过单段推荐上限，请核对节拍或拆镜。")
        elif fixed:
            if frames > seconds * 24 + 1e-7:
                notes.append(f"第 {i+1} 镜表演预计需 {frames/24:.2f} 秒，总时长已指定，请核对节拍或拆镜。")
        elif seconds * 24 + h > MAX_SAMPLE_FRAMES + 1e-7:
            seconds = preferred / 24
        elif frames > seconds * 24 + 1e-7:
            seconds = frames / 24
        durations.append(seconds)
    if not fixed and durations != [s["duration_seconds"] for s in board["shots"]]:
        if sum(durations) > 600:
            return [*notes,"补足节拍后超过全片时长上限，请拆分剧本。"]
        shots = [dict(s, duration_seconds=t) for s, t in zip(board["shots"], durations, strict=True)]
        try:
            # A single dialogue shot can have a tighter cap than the model limit.
            contract.allocate_frames(dict(board, shots=shots, target_duration_seconds=sum(durations)))
        except ValueError:
            return [*notes, "按表演估时调整后无法分配帧数，已保留原分镜，请核对时长或拆镜。"]
        for shot, seconds in zip(board["shots"], durations, strict=True):
            shot["duration_seconds"] = seconds
        board["target_duration_seconds"] = sum(durations)
    return notes


def bind_cuts(board, cut_before):
    """Materialize author-approved event boundaries, even in one location."""
    if not cut_before:
        return
    shots=[]
    offset=0
    for shot in board["shots"]:
        events=shot["events"]
        starts=[0]+[p-offset-1 for p in sorted(cut_before.values()) if offset+1<p<=offset+len(events)]
        for j,start in enumerate(starts):
            part=events[start:starts[j+1] if j+1<len(starts) else len(events)]
            row=dict(shot,id=f"scene_{len(shots)+1:02d}", events=part)
            if len(starts)>1:
                row["duration_seconds"]=max(1,shot["duration_seconds"]*len(part)/len(events))
                cuts=[c for c in shot.get("camera_cuts",[]) if c["before_event"] in {e["id"] for e in part[1:]}]
                row.pop("camera_cuts",None)
                if cuts:
                    row["camera_cuts"]=cuts
            if offset+start+1 in cut_before.values():
                row["connection"]={"mode":"hard_cut","reason":"按作者确认的分幕直接切换。"}
            shots.append(row)
        offset+=len(events)
    board["shots"]=shots
