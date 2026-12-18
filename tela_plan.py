"""Export a resolved H3_CHAIN_PLAN as a linear Tela Production Plan."""

from __future__ import annotations

import json

from . import chain_nodes as chain
from .tela_production import ASSET_COLLECTION_TYPE, compile_application, validate_plan
from .tela_production.checks import AV_MODES, references
from .tela_production.media import asset_collection


def _incoming(plan: dict, index: int) -> tuple[int, int, int]:
    """Read the receiving cut, after Chain Plan has normalized source windows."""
    cfg = plan["compatibility"]
    shot = plan["shots"][index - 1]
    label = f"Tela scene {shot['id']}"
    if index == 1:
        if cfg.get("external_context_hash") or shot.get("external_context_frames"):
            raise ValueError(f"{label}: external_context requires a predecessor.")
        return 0, 0, 0

    context = chain._shot_context_length(shot, cfg["context_length"])
    if context:
        chain._validate_h3_length(context, f"{label}: context_length")

    # Chain Plan removes explicit default tail offsets. Any offset left here
    # selects a different window, which a linear head overlap cannot express.
    for field in ("context_take", "visual_context_lead_source", "audio_context_lead_source",
                  "visual_context_start_frame", "audio_context_start_frame"):
        if field in shot:
            raise ValueError(f"{label}: {field} cannot be represented by the preceding tail.")
    blocks = shot.get("visual_context_blocks")
    if blocks is not None and (len(blocks) != 1 or "start_frame" in blocks[0]
                               or "weaken_mask" in blocks[0]):
        raise ValueError(f"{label}: visual_context_blocks requires a single unmodified tail.")

    sources = chain._resume_context_predecessors(plan, index)
    previous = plan["shots"][index - 2]
    for kind in ("visual", "audio"):
        if sources[kind] not in (None, index - 1):
            field = ("visual_context_blocks" if kind == "visual" and blocks
                     else f"{kind}_context_source")
            raise ValueError(f"{label}: {field} must use the preceding scene {previous['id']}.")

    audio = 0
    if sources["audio"] is not None:
        audio = chain._shot_audio_context_length(shot, cfg["audio_context_length"], context)
        mode = shot.get("continuation_mode", cfg.get("continuation_mode", "guide"))
        if mode in chain.MASKED_CONTINUATION_MODES:
            # In preserved-prefix AV modes positive audio uses the picture span.
            audio = context

    for field, frames in (("context_length", context), ("audio_context_length", audio)):
        if frames > previous["delivered_frames"]:
            raise ValueError(f"{label}: {field} exceeds the delivered tail of {previous['id']}.")
    blend = chain._shot_video_blend_frames(shot, cfg["video_blend_frames"], context)
    return context, audio, blend


def production_plan(plan: dict) -> dict:
    """Freeze resolved prompts, seeds and cuts without changing the native plan."""
    if not isinstance(plan, dict) or not plan.get("compatibility") or not plan.get("shots"):
        raise ValueError("Tela requires the resolved plan output of H3 Chain Plan.")
    cfg = plan["compatibility"]
    source = plan["shots"]
    if len(source) > 100:
        raise ValueError("Tela requires 1..100 shots")
    if cfg["fps"] != 24:
        raise ValueError(f"Tela scene {source[0]['id']}: fps must be 24.")
    if cfg["anchor_mode"] != "head":
        # Report the first affected join, even when the film opens with cuts.
        target = next((s for s in source[1:] if chain._shot_context_length(
            s, cfg["context_length"])), source[0])
        raise ValueError(f"Tela scene {target['id']}: anchor_mode={cfg['anchor_mode']} "
                         "is unsupported, use head.")

    shots = []
    for index, shot in enumerate(source, 1):
        label = f"Tela scene {shot['id']}"
        context, audio, blend = _incoming(plan, index)
        length = chain._validate_h3_length(shot["raw_frames"], f"{label}: length")
        if length <= context or length - context != shot["delivered_frames"]:
            raise ValueError(f"{label}: length and context_length disagree with the H3 timeline.")
        shots.append({
            "id": shot["id"],
            # shot["prompt"] already includes the prefix. Tela joins it once.
            "prompt": shot["scene_prompt"].split("\n"),
            "length": length,
            "seed": shot["seed"],
            "context_length": context,
            "audio_context_length": audio,
            "video_blend_frames": blend,
        })
        mode = shot.get("continuation_mode", cfg.get("continuation_mode"))
        if audio and mode in AV_MODES:
            shots[-1]["continuation_mode"] = mode
        if "references" in shot:
            shots[-1]["references"] = references(shot["references"], shot["id"])

    result = {}
    if plan.get("prompt_prefix"):
        result["prompt_prefix"] = plan["prompt_prefix"].split("\n")
    result["shots"] = shots
    if any("references" in shot for shot in shots):
        validate_plan(result)
    return result


class MieH3TelaProductionPlan:
    """A string socket for Tela Loop, independent of the installed renderer."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"plan": (chain.PLAN_TYPE,)}}

    CATEGORY = "conditioning/minimax/context_loop"
    FUNCTION = "export"
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("plan_json",)
    DESCRIPTION = (
        "Export a resolved H3 Chain Plan as one ordered Production JSON for Tela Loop. "
        "Use Independent scenes for all cuts, or author per-scene head overlaps. "
        "Wire references by scene ID in the render workflow."
    )

    def export(self, plan):
        return (json.dumps(production_plan(plan), ensure_ascii=False, indent=2),)


def _beat_capability():
    # ComfyUI can load a different Craft installation from the authoring process.
    try:
        from mie_craft.script.beats import validate
    except ImportError:
        return ""
    from mie_craft.script import contract
    caps = getattr(contract, "SCRIPT_CAPABILITIES", ())
    if callable(validate) and {"character_refs_v1","scene_shift_v1","net_v1"}.issubset(caps):
        return " (including net_v1 beats, character_refs_v1, scene_shift_v1)"
    return " (including net_v1 beats)" if callable(validate) else ""


class MieH3TelaScriptApplication:
    """Direct, two-socket handoff. No intermediate plan with global reference numbering."""

    CATEGORY = MieH3TelaProductionPlan.CATEGORY
    FUNCTION = "build"
    RETURN_TYPES = ("STRING", ASSET_COLLECTION_TYPE)
    RETURN_NAMES = ("plan_json", "asset_collection")
    DESCRIPTION = (
        f"Compile a confirmed mie.h3.script-application.v1{_beat_capability()} and load its selected media. "
        "Connect both outputs to Segment First Pass. Use Ref2VA for bound assets. h3_origin_v1 media_hash_v1"
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "application_json": ("STRING", {"multiline": True, "dynamicPrompts": False, "default": "{}"}),
            "base_seed": ("INT", {"default": 0, "min": 0, "max": 2**64 - 1}),
        }, "optional": {"library_dir": ("STRING", {"default": ""})}}

    @staticmethod
    def _prepare(application_json, base_seed, library_dir, fingerprint):
        import folder_paths
        from .mie_nodes import _decode_reference_audio, _library_dir

        production = compile_application(json.loads(application_json), base_seed=base_seed)
        media = asset_collection(production, _library_dir(library_dir),
                                 folder_paths.get_input_directory(), _decode_reference_audio,
                                 fingerprint=fingerprint)
        return production, media

    @classmethod
    def IS_CHANGED(cls, application_json, base_seed, library_dir=""):
        return cls._prepare(application_json, base_seed, library_dir, True)[1]

    def build(self, application_json, base_seed, library_dir=""):
        import logging
        from .tela_production.preflight import assess, origin
        production, media = self._prepare(application_json, base_seed, library_dir, False)
        media["h3_origin"] = origin(production.plan)
        report = assess(json.loads(application_json), production.plan)
        for risk in report["checks"]:
            level = logging.INFO if risk["code"] == "entry" else logging.WARNING
            logging.getLogger(__name__).log(level, "H3 第 %s 幕 · %s", risk["act"], risk["message"])
        return json.dumps(production.plan, ensure_ascii=False, indent=2), media
