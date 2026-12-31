"""H3-owned Production JSON scheduling. Depends only on public ComfyUI node IDs."""
from dataclasses import asdict, is_dataclass
import json
from pathlib import Path

from . import takes
from .checks import validate_plan, video_history, parent_index, anchor_index, _text

SAMPLER = "MieTelaSegmentSamplerV1"
MODEL = "MIE_TELA_MODEL"
OPTIONS = "MIE_TELA_OPTIONS"
BATCH = "MIE_H3_SEGMENTS_V1"
CATEGORY = "Mie/H3/Production"


def validate_sampler(object_info):
    """Check the loaded Tela node signature without requiring a script or sampling."""
    node = object_info.get(SAMPLER, {})
    inputs = node.get("input", {})
    required = inputs.get("required", {})
    optional = inputs.get("optional", {})
    if (list(node.get("output", ())) != ["LATENT", "AUDIO", "LATENT", "INT"]
            or list(node.get("output_name", ())) != ["video_latent", "audio", "av_latent", "render_calls"]
            or not optional.get("references")
            or "MIE_TELA_REF2VA_REFERENCES" not in str(optional["references"][0]).split(",")
            or any(not ports.get(name) or ports[name][0] != kind for ports, name, kind in (
                (required, "mode", "COMBO"), (required, "start_from", "COMBO"), (required, "sampler", "COMBO"),
                (required, "steps", "INT"), (required, "denoise", "FLOAT"), (required, "seed", "INT"),
                (optional, "scheduler", "COMBO"), (optional, "video_shift", "FLOAT"),
                (optional, "audio_shift", "FLOAT"),
                (optional, "options", OPTIONS), (optional, "history_frames", "INT"),
                (required, "samples", "LATENT"), (required, "model", MODEL), (required, "prompt", "STRING"),
                (optional, "previous", "LATENT"), (optional, "original_audio", "AUDIO")))):
        raise ValueError(f"ComfyUI 缺少兼容的 {SAMPLER}，请检查 Tela 版本并重启对应实例。")
    return optional


def validate_for_segments(plan, object_info):
    optional = validate_sampler(object_info)
    def choices(name):
        spec = optional.get(name, ())
        return spec[1].get("options", ()) if len(spec) > 1 and isinstance(spec[1], dict) else ()

    validate_plan(plan, capabilities={"references", "frame_locks", "video_only", "continue_from", *choices("continuation_mode")})
    for shot in plan["shots"]:
        drift = shot.get("drift_control", "off")
        if drift != "off" and (drift not in choices("drift_control") or
                ("anchor" in drift and not {"anchor_latent", "anchor_strength"} <= optional.keys())):
            raise ValueError(f"{shot['id']}: 当前 Tela 未加载对应的漂移控制")


def check_runtime(plan, config):
    """Validate the installed instance before expanding any GPU work."""
    import nodes
    sampler = nodes.NODE_CLASS_MAPPINGS.get(SAMPLER)
    describe = getattr(sampler, "GET_NODE_INFO_V1", None)
    spec = describe() if describe else {}
    validate_for_segments(plan, {SAMPLER: spec})
    for section, name in (("required", "sampler"), ("optional", "scheduler")):
        choices = spec["input"][section][name][1].get("options", ())
        if config[name] not in choices:
            raise ValueError(f"{SAMPLER}: unsupported {name} {config[name]!r}, expected one of {choices}")


def fingerprint(x):
    if is_dataclass(x):
        return fingerprint(asdict(x))
    if isinstance(x, Path):
        stat = x.stat()
        return [str(x), stat.st_size, stat.st_mtime_ns]
    if isinstance(x, dict):
        return {k: fingerprint(v) for k, v in x.items()}
    if isinstance(x, (tuple, list)):
        return [fingerprint(v) for v in x]
    if hasattr(x, "detach"):
        return takes.tensor_id(x)
    return x


def weights(model):
    import folder_paths
    result = fingerprint(model)
    for key, category in (("checkpoint", "diffusion_models"), ("text_encoder", "text_encoders"),
                          ("video_vae", "vae"), ("audio_vae", "vae")):
        filename = folder_paths.get_full_path(category, model[key])
        if filename:
            result[key] = fingerprint(Path(filename))
    return result


def group_for(shot, collection):
    refs = shot.get("references")
    if refs is None:
        if collection is not None:
            raise ValueError(f"{shot['id']}: explicit references required with an asset collection")
        return {}
    import torch
    selected = {}
    if collection is not None and (not isinstance(collection, dict)
            or type(collection.get("version")) is not int or collection["version"] != 1
            or not all(isinstance(collection.get(k), dict) for k in refs)):
        raise ValueError(f"{shot['id']}: invalid V1 asset collection")
    for kind, keys in refs.items():
        values = selected[kind] = []
        for key in keys:
            if not collection or key not in collection[kind]:
                raise ValueError(f"{shot['id']}: missing {kind}.{key}")
            item = collection[kind][key]
            if kind == "voices":
                wave = item.get("waveform") if isinstance(item, dict) else None
                if (not isinstance(wave, torch.Tensor) or not wave.is_floating_point() or wave.ndim != 3
                        or wave.shape[0] != 1 or wave.shape[1] not in (1, 2) or wave.shape[2] < 1
                        or type(item.get("sample_rate")) is not int or item["sample_rate"] <= 0):
                    raise ValueError(f"{shot['id']}: invalid voice {key}")
            elif (not isinstance(item, torch.Tensor) or not item.is_floating_point() or item.ndim != 4
                    or min(item.shape) < 1 or item.shape[-1] != 3 or (kind == "pictures" and len(item) != 1)
                    or (kind == "videos" and len(item) < 5)):
                raise ValueError(f"{shot['id']}: invalid visual reference {key}")
            values.append(item)
    group = {}
    if shot.get("frame_locks"):
        frames = []
        for key in ("first_frame", "last_frame"):
            asset = shot["frame_locks"].get(key)
            image = (collection or {}).get("pictures", {}).get(asset)
            if asset and (not isinstance(image, torch.Tensor) or image.ndim != 4 or
                          image.shape[0] != 1 or image.shape[-1] != 3 or not image.is_floating_point()):
                raise ValueError(f"{shot['id']}: missing or invalid {key} {asset}")
            frames.append(image)
        group["frame_locks"] = tuple(frames)
    if selected["pictures"]:
        group["reference_images"] = {f"ref_image_{i}": v for i, v in enumerate(selected["pictures"])}
    if selected["videos"]:
        group["reference_video"] = selected["videos"][0]
    voices = selected["voices"]
    if voices:
        group["reference_audio"] = voices[0]
        if len(voices) > 1:
            group["additional_reference_audio"] = {f"audio_{i}": v for i, v in enumerate(voices[1:])}
    return group


class SegmentInput:
    CATEGORY = CATEGORY
    FUNCTION = "run"
    RETURN_TYPES = ("LATENT", "AUDIO")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {}, "optional": {"canvas": ("LATENT",), "source": ("STRING",), "order": (BATCH,)}}

    def run(self, canvas=None, source=None, order=None):
        if source:
            return takes.load(**json.loads(source))
        return canvas, None


def _bind_parent(record, field, entry):
    record[field] = entry["key"]
    record[field + "_artifact"] = takes.digest(entry)


class SegmentStore:
    CATEGORY = CATEGORY
    FUNCTION = "run"
    RETURN_TYPES = ("LATENT", BATCH)

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"metadata": ("STRING",)}, "optional": {
            "av": ("LATENT",), "audio": ("AUDIO",), "batch": (BATCH,), "cached": ("STRING",)}}

    def run(self, metadata, av=None, audio=None, batch=None, cached=None):
        record = json.loads(metadata)
        # The graph cannot know the identity of an unsampled parent.
        # Resolve it against the actual batch before publishing or loading.
        if record.get("previous"):
            shots = [it["record"]["shot"] for it in batch] + [record["shot"]]
            _bind_parent(record, "previous", batch[parent_index(shots, len(batch))]["entry"])
            if record.get("anchor"):
                _bind_parent(record, "anchor", batch[anchor_index(shots, len(batch))]["entry"])
        if cached:
            entry = json.loads(cached)
            av, track = takes.load(record, entry)
            av["_mie_tela_pcm"] = track
        else:
            if "original_pcm" in record and (record["original_pcm"] != takes.tensor_id(audio["waveform"])
                                             or record["original_rate"] != audio["sample_rate"]):
                raise ValueError("Second pass changed source audio")
            entry = takes.save(record, av, audio)
        return av, [*(batch or ()), dict(record=record, entry=entry)]


class FinishTake:
    CATEGORY = CATEGORY
    FUNCTION = "run"
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("take_id",)
    OUTPUT_NODE = True

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"batch": (BATCH,)}}

    def run(self, batch):
        version = takes.complete(batch)
        return {"ui": {"text": [version]}, "result": (version,)}


class FirstPass:
    CATEGORY = CATEGORY
    FUNCTION = "run"
    RETURN_TYPES = (BATCH,)
    RETURN_NAMES = ("segments",)
    DESCRIPTION = "Generate or reuse each shot (continue_from_v1). Connect to Mie H3 Finish Take to publish the saved version."

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float("nan")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"plan_json": ("STRING", {"multiline": True}), "model": (MODEL,),
                **settings(False)}, "optional": {"asset_collection": ("MIE_TELA_ASSET_COLLECTION_V1",),
                "options": (OPTIONS,),
                "require_origin": ("BOOLEAN", {"default": False}),
                "use_frame_locks": ("BOOLEAN", {"default": True})}}

    def run(self, plan_json, model, asset_collection=None, options=None,
            use_frame_locks=True, require_origin=False, **config):
        from .preflight import check_origin
        plan = json.loads(plan_json)
        if not check_origin(plan, asset_collection, require_origin) and asset_collection is not None:
            import logging
            logging.getLogger(__name__).warning("旧版手工素材集合，计划来源未校验")
        check_runtime(plan, config)
        if not use_frame_locks and any(s.get("frame_locks") for s in plan["shots"]):
            raise ValueError("当前方案包含首尾帧，请启用 use_frame_locks 或取消绑定。")
        prefix = _text(plan["prompt_prefix"], "prompt_prefix").strip() if "prompt_prefix" in plan else ""
        groups = [group_for(s, asset_collection) for s in plan["shots"]]
        return build(plan["shots"], model, options, config, groups=groups, prefix=prefix)


class SecondPass(FirstPass):
    DESCRIPTION = "Restore a saved first-pass version (continue_from_v1), upscale and refine it without re-running generation."
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"take_id": ("STRING", {"default": ""}), "model": (MODEL,),
                "upscale_model": ("LATENT_UPSCALE_MODEL",), **settings(True)},
                "optional": {"options": (OPTIONS,), "expected_plan_sha256": ("STRING", {"default": ""})}}

    def run(self, take_id, model, upscale_model, options=None, expected_plan_sha256="", **config):
        items = takes.read(take_id)
        shots = [item["record"]["shot"] for item in items]
        if expected_plan_sha256 and takes.digest({"shots": shots}) != expected_plan_sha256:
            raise ValueError("一采存档内的分幕计划与确认版本不一致，请重新选择预览。")
        check_runtime({"shots": shots}, config)
        for item in items:
            if item["record"]["stage"] != "first":
                raise ValueError("Select a first-pass H3 take")
            takes.verify(item["entry"])
        # Fingerprint the actual upscaler weights, not an ephemeral model object ID.
        upscale_key = takes.digest(fingerprint(upscale_model.model.state_dict()))
        return build(shots, model, options, config, sources=items,
                     upscaler=upscale_model, upscale_key=upscale_key)


class DecodeTake:
    CATEGORY = CATEGORY
    FUNCTION = "run"
    RETURN_TYPES = ("IMAGE", "AUDIO")
    DESCRIPTION = "Decode a saved version at 24 fps, respecting hard cuts and overlap boundaries."

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"take_id": ("STRING", {"default": ""}), "vae": ("VAE",)}}

    def run(self, take_id, vae):
        from .timeline import assemble
        return assemble(takes.read(take_id), vae)


def settings(refine):
    return {"width": ("INT", {"default": 1920 if refine else 960, "min": 32, "step": 32}),
            "height": ("INT", {"default": 1088 if refine else 544, "min": 32, "step": 32}),
            "sampler": ("STRING", {"default": "euler" if refine else "pika_6"}),
            "steps": ("INT", {"default": 3 if refine else 6, "min": 1, "max": 100}),
            "denoise": ("FLOAT", {"default": 0.2 if refine else 1.0, "min": 0.0, "max": 1.0}),
            "scheduler": ("STRING", {"default": "default"}),
            "video_shift": ("FLOAT", {"default": 12.0}), "audio_shift": ("FLOAT", {"default": 3.0}),
            "revision": ("STRING", {"default": "v1"})}


def build(shots, model, options, config, *, groups=None, prefix="",
          sources=None, upscaler=None, upscale_key=None):
    from comfy_execution.graph_utils import GraphBuilder
    graph = GraphBuilder()
    width, height = config.pop("width"), config.pop("height")
    if min(width, height) < 32 or width % 32 or height % 32:
        raise ValueError("H3 canvas dimensions must be multiples of 32")
    refine = sources is not None
    if config.keys() - settings(refine).keys():
        raise ValueError("H3 仅接受当前节点声明的采样参数，续接沿用一采模型。")
    base = dict(format=takes.FORMAT, stage="refine" if refine else "first", width=width, height=height,
                model=weights(model), options=fingerprint(options), revision=config.pop("revision"),
                sampling=config)
    batch = None
    outputs = []
    for i, shot in enumerate(shots):
        name = f"segment_{i+1}"
        # Audio-only cuts use the prior AV for first-pass sound, never for refinement.
        history = video_history(shot) if refine else shot["context_length"]
        previous, prior_key, prior_entry = outputs[parent_index(shots, i)] if history else (None, None, None)
        prompt = (sources[i]["record"]["prompt"] if refine else
                  "\n\n".join(filter(None, (prefix, _text(shot["prompt"], "prompt").strip()))))
        record = dict(base, shot=shot, prompt=prompt, previous=prior_key if history else None)
        params = dict(model=model, options=options, seed=shot["seed"], prompt=prompt,
                      history_frames=history, **config)
        if history:
            params["previous"] = previous
        if refine:
            src = sources[i]["entry"]
            record.update(source=src, upscaler=upscale_key, original_pcm=src["pcm"], original_rate=src["rate"])
        else:
            record["references"] = fingerprint(groups[i])
            if groups[i]:
                params["references"] = groups[i]
            if shot["audio_context_length"]:
                params["continuation_mode"] = shot["continuation_mode"]
            drift = shot.get("drift_control", "off")
            if drift != "off":
                params["drift_control"] = drift
                if "dynamic" in drift:
                    if params["steps"] < 2 or params["denoise"] != 1:
                        raise ValueError("动态遮罩要求一采至少两步且 denoise 为 1")
                    params["sampler"] = "euler"
                    record["sampling"] = dict(config, sampler="euler")
                if "anchor" in drift:
                    anchor, anchor_key, anchor_entry = outputs[anchor_index(shots, i)]
                    params.update(anchor_latent=anchor, anchor_strength=shot.get("anchor_strength", 0.25))
                    record["anchor"] = anchor_key
        can_reuse = not history or prior_entry is not None
        if history and prior_entry:
            _bind_parent(record, "previous", prior_entry)
        if record.get("anchor"):
            can_reuse = can_reuse and anchor_entry is not None
            if anchor_entry:
                _bind_parent(record, "anchor", anchor_entry)
        prior_key = takes.digest(record)
        entry = takes.lookup(record) if can_reuse else None
        store = dict(metadata=takes.encode(record), batch=batch)
        if entry:
            store["cached"] = takes.encode(entry)
        else:
            if refine:
                source = graph.node("MieH3SegmentInput", name+"_load", order=batch,
                                    source=takes.encode(sources[i]))
                scaled = graph.node("MiniMaxH3LatentUpscaleWithModel", name+"_scale", model=upscaler,
                                    samples=source.out(0), width=width, height=height)
                params.update(mode="FL2VA", start_from="input latent", samples=scaled.out(0),
                              original_audio=source.out(1))
            else:
                canvas = graph.node("EmptyMiniMaxH3LatentAV", name+"_canvas", width=width,
                                    height=height, length=shot["length"])
                gate = graph.node("MieH3SegmentInput", name+"_order", canvas=canvas.out(0), order=batch)
                params.update(mode="Ref2VA", start_from="empty latent", samples=gate.out(0))
            sampled = graph.node(SAMPLER, name+"_sample", **params)
            store.update(av=sampled.out(2), audio=sampled.out(1))
        saved = graph.node("MieH3SegmentStore", name+"_store", **store)
        batch = saved.out(1)
        outputs.append((saved.out(0), prior_key, entry))
    return {"result": (batch,), "expand": graph.finalize()}


NODES = {"MieH3SegmentInput": SegmentInput, "MieH3SegmentStore": SegmentStore,
         "MieH3SegmentSecondPass": SecondPass, "MieH3DecodeTake": DecodeTake,
         "MieH3FinishTake": FinishTake, "MieH3SegmentFirstPass": FirstPass}

DISPLAY_NAMES = {"MieH3SegmentFirstPass": "Mie H3 Production · 1. First Pass",
                 "MieH3SegmentSecondPass": "Mie H3 Production · 2. Refine Saved Take",
                 "MieH3FinishTake": "Mie H3 Finish Take",
                 "MieH3DecodeTake": "Mie H3 Decode Take"}
