"""Optional composition metadata alongside the portable Craft board."""

RULE = ('同场交谈对象切换且方向不清时，可在转头动作前或完整节拍边界切双人景。'
        '只在 two_shot 切点可附 pair，例 {"left":"左侧人物原名","right":"右侧人物原名","behind":"left"}。'
        '两人必须已同场入画。behind 指稍靠后的一侧，限 left 或 right，前后不明确时省略。')


def clean(board, pairs):
    """Discard a binding when its cut or either of its subjects disappears."""
    from .script_application import _locations, _replay_visibility
    if not pairs or not isinstance(pairs, dict):
        return {}
    cuts = {c["before_event"] for s in board["shots"] for c in s.get("camera_cuts", [])
            if c["framing"] == "two_shot"}
    names = {r["name"]: r["id"] for r in board["roles"]}
    before = _replay_visibility(board)
    result = {}
    for _, event, place, _, real in _locations(board):
        key = event["id"]
        item = pairs.get(key)
        if key not in cuts or not isinstance(item, dict) or place.get("split"):
            continue
        people = set(before[key])
        if place is not real:
            people = {names.get(n) for n in place.get("blocking", {})}
        left, right = item.get("left"), item.get("right")
        if (isinstance(left, str) and isinstance(right, str) and left != right
                and left in people and right in people and item.get("behind", "") in ("", "left", "right")):
            result[key] = dict(left=left, right=right)
            if item.get("behind"):
                result[key]["behind"] = item["behind"]
    return result


def compose(board, plan, prior=None, target="", *, manual=False):
    """Pass only the portable part of each cut to Craft. Never accept new story events."""
    from . import director
    changes = {}
    if isinstance(plan, dict) and isinstance(plan.get("cuts"), list):
        cuts = []
        for cut in plan["cuts"]:
            if isinstance(cut, dict) and "pair" in cut:
                cut = dict(cut)
                pair = cut.pop("pair")
                if cut.get("framing") == "two_shot" and type(cut.get("event")) is int:
                    changes[cut["event"]] = pair
            cuts.append(cut)
        plan = dict(plan, cuts=cuts)
    edit = director.apply if manual else director.apply_suggestion
    updated = edit(board, plan, target, allow_unchanged=bool(changes))
    pairs = clean(updated, prior)
    ids = [e["id"] for s in board["shots"] for e in s["events"]]
    names = {r["name"]: r["id"] for r in board["roles"]}
    requested = {}
    for index, pair in changes.items():
        key = ids[index-1]
        if pair is None:
            pairs.pop(key, None)
        elif isinstance(pair, dict):
            item = dict(pair)
            if not manual:
                for side in ("left", "right"):
                    name = item.get(side)
                    if isinstance(name, str):
                        item[side] = names.get(name, name)
            requested[key] = item
    valid = clean(updated, requested)
    if manual and len(valid) != sum(p is not None for p in changes.values()):
        raise ValueError("双人景请选两位不同的在场人物，也可以沿用普通双人景。")
    return updated, {**pairs, **valid}
