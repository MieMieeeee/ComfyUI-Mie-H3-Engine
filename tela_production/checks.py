"""Production JSON checks shared by the application compiler and the node."""
from __future__ import annotations

import re

LIMITS = {"pictures": 9, "voices": 3, "videos": 1}
AV_MODES = ("masked_av", "audio_feathered_av")
SEGMENT_MODES = ("video_only", "audio_only", "audio_video")
DRIFT_MODES = ("off", "anchor", "dynamic", "dynamic_anchor")


def video_history(shot):
    """The common trim includes sound-only lead-in, which is never picture history."""
    return 0 if shot.get("continuation_mode") == "audio_only" else shot["context_length"]


def parent_index(shots, i):
    """History defaults to the playback predecessor. Explicit edges point backwards."""
    shot = shots[i]
    if "continue_from" not in shot:
        return i - 1
    source = shot["continue_from"]
    for j in range(i):
        if shots[j]["id"] == source:
            return j
    raise ValueError(f"{shot['id']}.continue_from: expected an earlier shot")


def anchor_index(shots, i):
    while i > 0 and video_history(shots[i]):
        i = parent_index(shots, i)
    return i


TAG = re.compile(r"<(Picture|Audio|Video|Subject)\s+([+-]?\d+)\s*>|\(S(\d+)\)", re.I)


def logical_id(value, label):
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or any(c in value for c in "/\\\0\r\n") or re.match(r"^[A-Za-z]:", value)):
        raise ValueError(f"{label}: expected a logical ID, got {value!r}")
    return value


def references(refs, scene):
    if not isinstance(refs, dict) or set(refs) != set(LIMITS):
        raise ValueError(f"{scene}.references requires exactly pictures, voices and videos")
    result = {}
    for kind, limit in LIMITS.items():
        path = f"{scene}.references.{kind}"
        ids = refs[kind]
        if not isinstance(ids, list) or len(ids) > limit:
            raise ValueError(f"{path}: expected an array of at most {limit} IDs")
        result[kind] = []
        for i, key in enumerate(ids):
            logical_id(key, f"{path}[{i}]")
            if key in result[kind]:
                raise ValueError(f"{path}[{i}]: duplicate ID {key!r}")
            result[kind].append(key)
    if refs["voices"] and not (refs["pictures"] or refs["videos"]):
        raise ValueError(f"{scene}.references.voices: Ref2VA needs a picture or visual video")
    return result


def _text(value, label):
    if isinstance(value, list) and all(isinstance(line, str) for line in value):
        value = "\n".join(value)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must contain text")
    return value


def check_prompt(scene, prompt, refs):
    """Check slots, not the semantics of free prose. Role ownership comes from events."""
    if re.search(r"(<Subject \d+>)\s+\1", prompt):
        raise ValueError(f"{scene}.prompt: duplicate subject")
    if "subject_definitions:" in prompt or "retention_analysis:" in prompt:
        from .reference_prompt import HEADERS
        headers = [x.strip() for x in prompt.splitlines() if x.strip() in HEADERS]
        if headers != list(HEADERS):
            raise ValueError(f"{scene}.prompt: invalid Ref2VA section order")
    found = {k: set() for k in ("Picture", "Video", "Audio", "S")}
    for key, number, speaker in TAG.findall(prompt):
        key = key.title()
        if key != "Subject":
            found[key or "S"].add(int(number or speaker))
    for name, kind in (("Picture", "pictures"), ("Audio", "voices"), ("Video", "videos")):
        expected = set(range(1, len(refs[kind]) + 1))
        if found[name] != expected:
            raise ValueError(f"{scene}.references.{kind}: {name} slots {sorted(found[name])} "
                             f"do not match {sorted(expected)}")
    lines = re.findall(r"<d>(.+?)</d>", prompt, re.S)
    if len(lines) != prompt.count("<d>") or len(lines) != prompt.count("</d>"):
        raise ValueError(f"{scene}.prompt: malformed dialogue")
    if "subject_definitions:" in prompt:
        from .speech import check_bindings
        check_bindings(scene, prompt, len(refs["voices"]))
        return
    if not lines and refs["voices"]:
        raise ValueError(f"{scene}.references.voices: no dialogue")
    # Only inspect explicit bindings. A single-actor prompt can omit Subject,
    # and a speaker can reuse a declared Audio slot across several sentences.
    owners = dict(re.findall(r"<Audio (\d+)> is the voice timbre for <Subject (\d+)>", prompt))
    for subject, speaker, audio in re.findall(r"(?:(?:<Subject (\d+)>) )?\(S(\d+)\) using <Audio (\d+)>", prompt):
        if subject and audio in owners and owners[audio] != subject:
            raise ValueError(f"{scene}.prompt: Audio {audio} belongs to Subject {owners[audio]}, not Subject {subject}")
    for subject, audio in re.findall(r"<Subject (\d+)> speaks aloud using <Audio (\d+)>", prompt):
        if audio in owners and owners[audio] != subject:
            raise ValueError(f"{scene}.prompt: Audio {audio} belongs to Subject {owners[audio]}, "
                             f"not Subject {subject}")


def validate_plan(plan, *, capabilities=None):
    """None validates an interchange draft. An explicit capability set gates submission."""
    shots = plan.get("shots") if isinstance(plan, dict) else None
    if not isinstance(shots, list) or not 1 <= len(shots) <= 100:
        raise ValueError("Tela requires 1..100 shots")
    prefix = _text(plan["prompt_prefix"], "prompt_prefix") if "prompt_prefix" in plan else ""
    seen = set()
    for i, shot in enumerate(shots):
        if not isinstance(shot, dict):
            raise ValueError(f"shots[{i}] must be an object")
        scene = logical_id(shot.get("id"), f"shots[{i}].id")
        if scene in seen or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}", scene):
            raise ValueError(f"shots[{i}].id: duplicate or unstable {scene!r}")
        seen.add(scene)
        prompt = _text(shot.get("prompt"), f"{scene}.prompt")
        for key in ("seed", "length", "context_length", "audio_context_length", "video_blend_frames"):
            if type(shot.get(key)) is not int or shot[key] < 0:
                raise ValueError(f"{scene}.{key}: expected a nonnegative integer")
        if shot["seed"] >= 2**64:
            raise ValueError(f"{scene}.seed exceeds uint64")
        length, context, audio = shot["length"], shot["context_length"], shot["audio_context_length"]
        if not 5 <= length <= 3592 or length % 17 != 5:
            raise ValueError(f"{scene}.length: {length} must be 5 + 17k, at most 3592")
        previous = 0
        if "continue_from" in shot:
            if not video_history(shot) or shot["video_blend_frames"]:
                raise ValueError(f"{scene}.continue_from: expected picture history without crossfade")
            if capabilities is not None and "continue_from" not in capabilities:
                raise ValueError("当前渲染入口不支持跨幕续接")
        if context and i:
            parent = shots[parent_index(shots, i)]
            previous = parent["length"] - parent["context_length"]
        if context and (context >= length or context > min(previous, 243) or context % 17 != 5):
            raise ValueError(f"{scene}.context_length: invalid previous tail {context}")
        if shot["video_blend_frames"] > video_history(shot):
            raise ValueError(f"{scene}.video_blend_frames exceeds context_length")
        mode = shot.get("continuation_mode")
        if mode in SEGMENT_MODES:
            if not context or audio != (0 if mode == "video_only" else context):
                raise ValueError(f"{scene}: inconsistent history for {mode}")
            if capabilities is not None and mode not in capabilities:
                raise ValueError(f"{scene}.continuation_mode: renderer lacks {mode}")
        elif audio:
            if audio != context or audio not in (39, 90, 141, 192) or mode not in AV_MODES:
                raise ValueError(f"{scene}.audio_context_length / continuation_mode: "
                                 "requires an explicit supported AV pair, re-export from source")
            if capabilities is not None and mode not in capabilities:
                raise ValueError(f"{scene}.continuation_mode: renderer lacks {mode}")
        elif mode is not None and not (context and mode == "masked_av"):
            raise ValueError(f"{scene}.continuation_mode: invalid for this cut")
        drift = shot.get("drift_control", "off")
        strength = shot.get("anchor_strength", 0.25)
        if (drift not in DRIFT_MODES or (drift != "off" and not video_history(shot))
                or type(strength) not in (float, int) or not 0 <= strength <= 1
                or ("anchor_strength" in shot and drift not in ("anchor", "dynamic_anchor"))):
            raise ValueError(f"{scene}: invalid drift control or anchor strength")
        if "anchor" in drift and context >= shots[anchor_index(shots, i)]["length"]:
            raise ValueError(f"{scene}: overlap must be shorter than the anchor shot")
        if "frame_locks" in shot:
            locks = shot["frame_locks"]
            if ("references" not in shot or not isinstance(locks, dict) or not locks
                    or locks.keys() - {"first_frame", "last_frame"}):
                raise ValueError(f"{scene}.frame_locks: expected first_frame or last_frame")
            if capabilities is not None and "frame_locks" not in capabilities:
                raise ValueError(f"{scene}: 此渲染入口不支持首尾帧，请使用 H3 单段调度")
            for key, value in locks.items():
                logical_id(value, f"{scene}.{key}")
        if "references" in shot:
            if capabilities is not None and "references" not in capabilities:
                raise ValueError(f"{scene}.references: Tela 缺少 V1 asset_collection，请升级并重启 ComfyUI。")
            refs = references(shot["references"], scene)
            if mode == "audio_video" and drift in ("dynamic", "dynamic_anchor") and refs["voices"]:
                raise ValueError(
                    f"第 {i+1} 幕（{scene}）音画续接时，动态遮罩与独立角色音色冲突。"
                    "请关闭实验性遮罩（off），或只启用色调与纹理校正（anchor）。")
            if TAG.search(prefix) or "<d>" in prefix:
                raise ValueError(f"{scene}.prompt_prefix: keep numbered references and dialogue local")
            check_prompt(scene, prompt, refs)
