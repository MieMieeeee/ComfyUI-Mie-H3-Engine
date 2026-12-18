"""Defaults for the Tela H3 Image workflow and Qwen voice design."""
import json
from pathlib import Path

from webapp import config
from webapp.services import comfy


_IMAGE_GRAPH = Path(__file__).resolve().parents[1] / "examples" / "tela_h3_image.api.json"


def _node(name, **inputs):
    return dict(class_type=name, inputs=inputs)


def _model(required, field, filename):
    spec = required.get(field, [])
    if not spec:
        return None
    options = spec[0] if isinstance(spec[0], list) else spec[1].get("options", []) if len(spec)>1 else []
    if filename in options:
        return filename
    basename = filename.replace("\\", "/").split("/")[-1]
    matches = [v for v in options if v.replace("\\", "/").split("/")[-1] == basename]
    return matches[0] if len(matches) == 1 else None


def reference_limit(info):
    if "LoadImage" not in info:
        return 0
    spec = info.get("MieTelaImage", {}).get("input", {}).get("optional", {}).get("reference_images")
    if not spec or len(spec) < 2 or spec[0] != "COMFY_AUTOGROW_V3":
        return 0
    template = spec[1].get("template", {})
    if template.get("prefix") != "ref_image_":
        return 0
    return min(9, int(template.get("max", 9)))


def image(info, kind, labels):
    if "MieTelaImage" not in info or "SaveImage" not in info:
        return None
    # Converted from Tela H3 Image.json. Each submission gets its own graph.
    graph = json.loads(_IMAGE_GRAPH.read_text("utf8"))
    inputs = graph["1"]["inputs"]
    required = info["MieTelaImage"].get("input", {}).get("required", {})
    for field in ("checkpoint", "text_encoder", "image_vae"):
        name = _model(required, field, inputs[field])
        if not name:
            return None
        inputs[field] = name
    limit = reference_limit(info)
    if len(labels) > limit:
        if not limit:
            raise ValueError("本机缺少 Tela 参考图输入或 LoadImage，请检查 Tela 版本并重启 ComfyUI")
        raise ValueError(f"本次共 {len(labels)} 张图，Tela 最多支持 {limit} 张，请减少参考图")
    if kind == "portrait":
        inputs["width"] = 1536
    else:
        inputs["height"] = 1152
    graph["2"]["inputs"]["filename_prefix"] = "H3/preparation/" + kind
    targets = []
    for i in range(len(labels)):
        key = str(i+3)
        graph[key] = _node("LoadImage", image="")
        inputs[f"reference_images.ref_image_{i}"] = [key, 0]
        targets.append([key, "image"])
    captions = [f"<Picture {i+1}> 是{label}" for i,label in enumerate(labels)]
    return dict(graph=graph, prompt=["1","prompt"], seed=["1","seed"], images=targets, output="2",
                captions=captions, prefix="。".join(captions))


def voice(info):
    weights = config.COMFYUI_ROOT/"models"/"qwen-tts"/"Qwen3-TTS-12Hz-1.7B-VoiceDesign"
    if ("FB_Qwen3TTSVoiceDesign" not in info or "SaveAudio" not in info
            or not (weights/"model.safetensors").is_file()):
        return None
    graph = {
        "1":_node("FB_Qwen3TTSVoiceDesign",text="窗外的阳光照进来，我把刚买的书放在桌上。",
                  instruct="",model_choice="1.7B",device="auto",precision="bf16",language="Chinese",
                  seed=0,attention="sdpa",unload_model_after_generate=True),
        "2":_node("SaveAudio",audio=["1",0],filename_prefix="H3/preparation/voice"),
    }
    return dict(graph=graph,prompt=["1","instruct"],seed=["1","seed"],output="2",
                prefix="自然、清晰地朗读，从第一个字直接开始，句尾自然收声")


def defaults(kind, labels=()):
    info = comfy.object_info()
    return voice(info) if kind=="voice" else image(info,kind,labels)
