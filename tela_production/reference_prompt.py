"""Ref2VA writing contract. Keep speaker slots independent from visual identities."""
from __future__ import annotations

import re

HEADERS = ("subject_definitions:", "summary:", "retention_analysis:",
           "detailed_description:", "overall_soundscape:", "non_diegetic_music:")
VOCAL = re.compile(r"压低声音|提高音量|笑着说|放低嗓音|\b(?:lower|raise)s? (?:their|her|his|the) voice\b", re.I)
ANIMAL = re.compile(r"\b(?:cat|kitten|dog|puppy|lamb|sheep|goat|rabbit|bunny|wolf|lion|cheetah|bear|fox|panda)\b", re.I)


def animal_cast(cards, present):
    return bool(present) and all(
        ANIMAL.search(cards.get(role, {}).get("identity_en", ""))
        and not re.search(r"\b(?:human|man|woman|boy|girl|costume|mask)\b",
                          cards[role]["identity_en"], re.I) for role in present)


_OCCUPATION = r"(?:customer|worker|clerk|cashier|shopkeeper|vendor|waiter|waitress|assistant)s?"


def cast_location(text, subjects=()):
    """Remove redundant cast clauses, never guess which actor has a job."""
    text = re.sub(r"\s+and (?:both|the two|all the) " + _OCCUPATION + r"\b", "", text, flags=re.I)
    # A second clause describing people belongs to the per-role blocking.
    text = re.sub(r";\s*(?:the )?" + _OCCUPATION + r"\s+(?:stand|sit|work|wait|face)s?\b[^;.]*", "", text, flags=re.I)
    text = re.sub(r"(?<=[.;])\s*(?:the )?"+_OCCUPATION+r"\s+and (?:the |an? |older |younger )*(?:woman|man|"+
                  _OCCUPATION+r")\s+(?:outside|inside|behind|at|in front)\b[^;.]*[.;]?", " ", text, flags=re.I)
    text = re.sub(r"\bcustomer side\b", "front side", text, flags=re.I)
    # Old scene summaries may append a second sentence of role positions.
    # The per-role opening positions remain authoritative.
    text = re.sub(r"(?<=[.;])\s*(?:the )?" + _OCCUPATION +
                  r"\b[^.;]*\b(?:inside|outside|behind|in front)\b[^;.]*[.;]?", " ", text, flags=re.I).strip()
    if len(subjects) == 1:
        text = re.sub(r"\b(?:the |an? |AI )" + _OCCUPATION + r"\b(?=\s+(?:stands|sits|faces|is|alone|remains|centered|in|on)\b)",
                      next(iter(subjects)), text, flags=re.I)
    return re.sub(r"\b(?:men|women|boys|girls|man|woman|boy|girl)\b",
                  lambda m: "characters" if m[0].lower() in ("men","women","boys","girls") else "character",
                  text, flags=re.I)


def animal_blocking(text, notes, role):
    text = re.sub(r"\bcustomer side\b", "front side", text, flags=re.I)
    if re.search(r"\boutside (?:the )?(?:cart|stall)\b", text, re.I):
        notes.append(f"{role} 标为摊位外侧，请核对与操作台、炉灶及服务方向的关系。")
    if re.search(r"\bfacing (?:the )?" + _OCCUPATION + r"\b", text, re.I):
        notes.append(f"{role} 站位引用未绑定的职业称谓，请核对朝向、柜台内外与实际工作位置。")
        text = re.sub(r"\bfacing (?:the )?" + _OCCUPATION + r"\b", "facing the service area", text, flags=re.I)
    if re.search(r"\b" + _OCCUPATION + r"\b", text, re.I):
        notes.append(f"{role} 站位仍以职业指代其他角色，请核对所指人物。")
        text = re.sub(r"\b" + _OCCUPATION + r"\b",
                      lambda m: "characters" if m[0].endswith("s") else "character", text, flags=re.I)
    return text


def scoped_light(board, scene, cue):
    """Pair explicit bilingual lists only when all locations match uniquely."""
    if scene.get("kind") == "fantasy" or not cue:
        return ""
    names = {p["name"] for p in board.get("event_locations", {}).values()
             if p.get("name") and p.get("kind", "reality") == "reality"}
    zh = re.split(r"[；;。]\s*", board.get("light_text", "").rstrip("。；; "))
    en = re.split(r";\s*|(?<!a\.m)(?<!p\.m)\.\s+(?=[A-Z])", cue)
    if len(zh) != len(en) or len(zh) != len(names) or len(names) < 2:
        return ""
    matches = [[n for n in names if n in clause] for clause in zh]
    if any(len(m) != 1 for m in matches) or {m[0] for m in matches} != names:
        return ""
    return dict(zip((m[0] for m in matches), en))[scene["name"]] if scene["name"] in names else ""


def asset_profile(kind, metadata):
    """Prefer the saved portrait card. Legacy extraction never writes to disk."""
    if kind == "portrait":
        from mie_craft.assets.identity import portrait_identity
        profile = portrait_identity(metadata)
        return {"identity_en": profile} if profile else {}
    value = metadata.get("voice")
    if kind != "voice" or metadata.get("voice_description_pending") or not isinstance(value, str):
        return {}
    value = re.split(r"[\n.!?;]", value.strip(), maxsplit=1)[0].strip()
    if len(value)>180 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9,' /-]{2,}", value):
        return {}
    return {"timbre_en": value}


def sentence(s):
    s = s.strip()
    return s if s.endswith(("!", "?")) else s.rstrip(".") + "."


def effective_identity(script, role, portrait=None, layout=None):
    """Resolve the visible role once from verified bindings. Empty can be intentional."""
    portrait, layout = portrait or {}, layout or {}
    if portrait.get("mode", "h3") != "h3":
        if portrait.get("status") != "ready":
            return "", "pending"
        value = portrait.get("identity_en", "")
        if portrait.get("media_only") in (True, "yes"):
            return "", "media"
        if not value:
            return "", "unverified" if portrait.get("unverified") else "image"
        return value, portrait.get("desc_source") or ("manual" if portrait.get("mode") == "text" else "library")
    if layout.get("status") == "ready" and role in layout.get("figures", {}):
        return layout.get("figure_appearances", {}).get(role, ""), "figure"
    default = script.get("execution", {}).get("character_designs", {}).get(role, "")
    return default, "script" if default else "free"


def actor_cards(bindings, refs, portraits, voices):
    cards = {}
    for kind, media, mapping, key in (("portrait","pictures",portraits,"identity_en"),
                                       ("voice","voices",voices,"timbre_en")):
        for role, slot in mapping.items():
            asset = refs[media][slot-1]
            items = [b for b in bindings if b["kind"] == kind and b.get("role_id") == role
                     and b.get("asset_id") == asset and b.get("status") == "ready"]
            values = {b[key] for b in items if b.get(key) and isinstance(b[key], str)}
            if len(values) > 1 or any(key in b and not isinstance(b[key], str) for b in items):
                raise ValueError(f"{role}: {key} 资产描述冲突或格式错误")
            if values:
                cards.setdefault(role, {})[key] = values.pop()
    return cards


def appearance_name(design, index):
    """A cast member without a visual source has a name, not a preservation token."""
    head = re.split(r"[,.;:\n]|\s+(?:wearing|with|holding|standing|sitting|in front of)\s+",
                    design.strip(), maxsplit=1, flags=re.I)[0]
    head = re.sub(r"^(?:an?|the)\s+", "", head, flags=re.I)
    if re.fullmatch(r"[a-zA-Z][a-zA-Z '\-]{1,62}", head) and not head.lower().startswith("character "):
        return "the " + head
    return f"Character {index}"


def retention(subjects, voices, scenery, video, entering, speakers, figures=()):
    rows = []
    for role, sub in subjects.items():
        if not sub.startswith("<Subject "):
            continue
        when = "after entry" if role in entering else "when visible"
        rows.append(f"{sub} ({when}): fully_preserved - consistent identity and proportions.")
    for kind, slot in scenery.items():
        if kind == "composition" and figures:
            cast = " and ".join(subjects[r] for r in figures)
            rows.append(f"<Picture {slot}> (composition): partially_preserved - retain framing, "
                        f"relative scale, starting positions and the appearance of {cast}. Allow natural movement.")
            continue
        use = "environment" if kind == "scene" else "framing and spatial layout"
        rows.append(f"<Picture {slot}> (scene): attribute_transfer - {use} only.")
    if video:
        rows.append("<Video 1> (motion): attribute_transfer - movement only.")
    for role, slot in voices.items():
        rows.append(f"<Audio {slot}>: reference - timbre only for {speakers[role]}, no recorded words.")
    return rows


def check_compiled(prompt, label, events, lines, subjects, voices, speaker_map):
    """Validate emitted text against the event table before submitting a plan."""
    text = "\n".join(prompt)
    if [row for row in prompt if row in HEADERS] != list(HEADERS):
        raise ValueError(f"{label}: invalid Ref2VA section order")
    detail = prompt[prompt.index(HEADERS[3])+1:prompt.index(HEADERS[4])]
    if not detail or detail[0].startswith("[Shot "):
        raise ValueError(f"{label}: missing style before first shot")
    for row in detail:
        refs = re.findall(r"<Subject \d+>", row)
        if set(refs) - set(subjects.values()):
            raise ValueError(f"{label}: unknown subject")
    spoken = [row for row in detail if "<d>" in row]
    expected = [event for event in events if event["type"] == "dialogue"]
    if len(spoken) != len(expected) or text.count("<d>") != len(expected):
        raise ValueError(f"{label}: dialogue count mismatch")
    for event, line, row in zip(expected, lines, spoken, strict=True):
        role = event["character"]
        owner = row.split("<d>", 1)[0]
        slot = voices.get(role)
        if (line["event_id"] != event["id"] or line["role_id"] != role
                or f"] {event['text']}</d>" not in row
                or re.findall(r"\(S(\d+)\)", owner) != [str(speaker_map[role])]
                or re.findall(r"<Audio (\d+)>", owner) != ([str(slot)] if slot else [])
                or line["audio"] != slot or line["speaker"] != speaker_map[role]
                or (not line["offscreen"] and not re.match(
                    r"^(?:Next, |At the same time, )?" + re.escape(subjects[role]), owner))):
            raise ValueError(f"{label}.{event['id']}: 发声人、声样或原文与剧本不符")


MIN_SAMPLE_FRAMES, MAX_SAMPLE_FRAMES = 124, 362


def frame_advice(length):
    if length < MIN_SAMPLE_FRAMES:
        return (f"采样 {length} 帧，短于约 124 帧的训练范围下限。请回听整句并核对开口者。"
                "换场或明确指定切点时保留边界，发音完整无需为凑帧数加停顿。")
    if length > MAX_SAMPLE_FRAMES:
        return f"采样 {length} 帧，超过约 362 帧的训练范围上限。请在完整节拍之间拆镜，复核两段的声样和时长。"
    return ""


def split_hint(events, script, timing):
    """Propose, never apply, a hard cut on a complete beat near the target split."""
    if timing["length"] <= MAX_SAMPLE_FRAMES or len(events) < 2:
        return ""
    from mie_craft.script.contract import estimate_shot_seconds

    ids = [e["id"] for e in events]
    beats = script.get("event_beats", {})
    spans = script.get("sustained_actions", {})
    blocked = set()
    for start, end in spans.items():
        if start in ids or end in ids:
            a = ids.index(start) if start in ids else 0
            b = ids.index(end) if end in ids else len(ids)-1
            blocked.update(range(a+1, b+1))
    def budget(rows):
        return estimate_shot_seconds(dict(events=rows), 5.5, 1.2, 2, asset=script) * 24
    candidates = []
    for i in range(1, len(events)):
        key = beats.get(ids[i])
        if i in blocked or (key and key == beats.get(ids[i-1])):
            continue
        left = budget(events[:i]) + timing["context_length"]
        right = budget(events[i:])
        if max(left, right) <= MAX_SAMPLE_FRAMES:
            candidates.append((abs(left - right), i))
    if candidates:
        i = min(candidates)[1]
        return f" 可先试在本幕第 {i} 条后硬切，再重新估时。"
    return " 未找到兼顾节拍与估时的单一切点，请人工拆分。"
