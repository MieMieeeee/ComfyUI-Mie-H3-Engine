"""Bind versioned production stills to the standard recursive Ref2VA graph."""
import hashlib
import json


def apply(graph: dict, shot_ids: list[str], selections: dict) -> None:
    if not selections:
        return
    try:
        ids = {n["class_type"]: key for key, n in graph.items()}
        current = ids["MiniMaxH3ChainCurrent|MieH3"]
        encoder = ids["MiniMaxH3ReferenceToVideo"]
        context = ids["MiniMaxH3ChainContext|MieH3"]
        guider = ids["BasicGuider"]
        plan = graph[ids["MiniMaxH3ChainPlanModern|MieH3"]]["inputs"]
    except KeyError as exc:
        raise ValueError("逐镜画面需要标准 Ref2VA Context Loop 工作流") from exc
    context_inputs = graph[context]["inputs"]
    guide_inputs = graph[guider]["inputs"]
    if (context_inputs.get("conditioning") != [encoder, 0]
            or context_inputs.get("latent") != [encoder, 1]
            or guide_inputs.get("conditioning") != [context, 0]):
        raise ValueError("自定义工作流的条件接线与逐镜画面不兼容")

    images = {}
    next_id = max((int(key) for key in graph if key.isdecimal()), default=0)

    def add(kind, **inputs):
        nonlocal next_id
        next_id += 1
        key = str(next_id)
        graph[key] = {"class_type": kind, "inputs": inputs}
        return [key, 0]

    def load_image(filename):
        if filename not in images:
            images[filename] = add("LoadImage", image=filename)
        return images[filename]

    def select(condition, selected, fallback):
        if condition is None:  # One-shot boards don't need a switch.
            return selected
        return add("ComfySwitchNode", switch=condition, on_true=selected, on_false=fallback)

    original = graph[encoder]["inputs"]
    picture_slot = sum(key.startswith("ref_images.ref_image_") for key in original)
    for index, shot_id in enumerate(shot_ids, 1):
        bindings = selections.get(shot_id)
        if not bindings:
            continue
        condition = None
        if len(shot_ids) > 1:
            condition = add("ComfyMathExpression", expression=f"a == {index}", **{"values.a": [current, 1]})
            condition[1] = 2  # Boolean output
        if "composition" in bindings:
            if picture_slot >= 9:
                raise ValueError("该镜头的九个图像参考槽已满，请减少参考图")
            inputs = dict(original)
            inputs[f"ref_images.ref_image_{picture_slot}"] = load_image(bindings["composition"])
            inputs["prompt"] = add(
                "StringConcatenate", string_b=original["prompt"], delimiter="\n",
                string_a=f"<Picture {picture_slot + 1}> guides the composition, blocking, relative scale "
                         "and sightlines of this shot. Follow the scripted actions and dialogue.")
            branch = add("MiniMaxH3ReferenceToVideo", **inputs)
            for port, socket in enumerate(("conditioning", "latent")):
                context_inputs[socket] = select(condition, [branch[0], port], context_inputs[socket])

        # Apply anchors to Chain Context's output. The overlap at the head of a
        # continuation is discarded by Loop Trim, so the first DELIVERED frame
        # starts at trim_frames. The latent's final frame survives that cut.
        positive = [context, 0]
        for purpose, frame_idx in (("first_frame", [context, 1]), ("last_frame", -1)):
            if purpose in bindings:
                positive = add("MiniMaxH3AddGuide", positive=positive, latent=[context, 3],
                               vae=original["vae"], frame_idx=frame_idx, image=load_image(bindings[purpose]))
        if positive != [context, 0]:
            guide_inputs["conditioning"] = select(condition, positive, guide_inputs["conditioning"])

    digest = hashlib.sha256(json.dumps(selections, sort_keys=True).encode()).hexdigest()
    plan["generation_fingerprint"] = f"{plan.get('generation_fingerprint', '')}/shot-visuals-v1/{digest}"
