"""Server-owned workflows. Settings can only override model COMBO inputs."""
import hashlib
import json
from functools import lru_cache
from pathlib import Path

from webapp import config
from webapp.services import comfy, models, settings

IMAGE_GRAPH = Path(__file__).resolve().parents[1] / "examples" / "tela_h3_image.api.json"
BACKENDS = {"video": "tela_h3", "image": "tela_h3_image", "edit": "tela_h3_image", "voice":"qwen3_tts"}
LABELS = {"video":"视频生成", "image":"图像生成", "edit":"图像编辑", "voice":"音色设计"}
VOICE_NODE = "FB_Qwen3TTSVoiceDesign"
VOICE_MODEL = "1.7B"
IMAGE_FIELDS = (
    ("checkpoint", "1", "checkpoint", "图像主模型"),
    ("text_encoder", "1", "text_encoder", "文本编码器"),
    ("image_vae", "1", "image_vae", "图片 VAE（2D）"),
)
# Bind the existing templates, including the decoder used even for a preview.
VIDEO_FIELDS = (
    ("first_checkpoint", "77", "checkpoint", "一采主模型 · Ref2VA"),
    ("first_lora", "6", "lora", "一采 LoRA"),
    ("first_text_encoder", "77", "text_encoder", "文本编码器"),
    ("first_audio_vae", "77", "audio_vae", "音频 VAE"),
    ("first_video_vae", "77", "video_vae", "视频 VAE"),
    ("second_checkpoint", "122", "checkpoint", "二采主模型 · FL2VA"),
    ("second_lora", "121", "lora", "二采 LoRA"),
    ("second_text_encoder", "122", "text_encoder", "文本编码器"),
    ("second_audio_vae", "122", "audio_vae", "音频 VAE"),
    ("second_video_vae", "122", "video_vae", "视频 VAE"),
    ("second_upscaler", "120", "model_name", "潜空间放大模型"),
    ("decode_vae", "115", "vae_name", "成片解码 VAE"),
)
ALTERNATIVES = {
    # Reference editing encodes with a full video VAE. Tela's own search
    # cannot see all custom model roots registered by ComfyUI.
    "video_vae": ("minimax_h3_video_vae_fp16.safetensors", "minimax_h3_video_vae_int8_convrot.safetensors"),
    "checkpoint": ("tela-minimax-h3-image-int4.safetensors",),
    "text_encoder": ("tela-qwen3vl_32b_minimax_h3_int4.safetensors",),
    "second_upscaler": ("minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors",),
}


def _fields(flow, info):
    if flow == "voice":
        return (("model_choice", "1", "model_choice", "VoiceDesign 模型"),)
    if flow == "video":
        return VIDEO_FIELDS
    if flow == "edit" and models._input_spec(info, "MieTelaImage", "video_vae"):
        return IMAGE_FIELDS + (("video_vae", "1", "video_vae", "参考图编码 · 视频 VAE"),)
    return IMAGE_FIELDS


@lru_cache(maxsize=2)
def _template(video):
    if not video:
        return json.loads(IMAGE_GRAPH.read_text("utf8"))
    folder = config.REPO_ROOT / "examples"
    return {k:v for step in ("first","second") for k,v in
            json.loads((folder / f"tela_segment_{step}.api.json").read_text("utf8")).items()
            if any(k == node for _,node,_,_ in VIDEO_FIELDS)}


def _key(flow):
    # Two servers may offer completely different model libraries.
    server = hashlib.sha256(comfy.base_url().encode()).hexdigest()[:20]
    return f"workflows.{server}.{flow}"


def _basename(path):
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def _automatic(key, preferred, options):
    for name in (preferred, *ALTERNATIVES.get(key, ())):
        if name in options:
            return name
        matches = [v for v in options if _basename(v).casefold() == _basename(name).casefold()]
        if len(matches) == 1:
            return matches[0]
    return ""


def _allowed(value, key, field):
    # Some ComfyUI pickers return placeholders or the entire VAE directory.
    if not value or value.startswith("(") or value == "auto":
        return False
    name = _basename(value).lower().replace("-", "_")
    if field == "checkpoint":
        use = {"checkpoint":"h3_image", "first_checkpoint":"ref2va", "second_checkpoint":"fl2va"}[key]
        return not any(tag in name for tag in ("h3_image","ref2va","fl2va") if tag != use)
    if field in ("image_vae", "audio_vae", "video_vae", "vae_name"):
        use = "video_vae" if field == "vae_name" else field
        return not any(kind in name for kind in ("image_vae","video_vae","audio_vae") if kind != use)
    return True


def reference_limit(info):
    spec = models._input_spec(info, "MieTelaImage", "reference_images")
    if "LoadImage" not in info or not spec or len(spec) < 2 or spec[0] != "COMFY_AUTOGROW_V3":
        return 0
    template = spec[1].get("template", {})
    if template.get("prefix") != "ref_image_":
        return 0
    return min(9, int(template.get("max", 9)))


def _voice_flow(info, selected):
    # The node advertises 0.6B for other tasks but refuses it for VoiceDesign.
    weights = config.COMFYUI_ROOT/"models"/"qwen-tts"/f"Qwen3-TTS-12Hz-{VOICE_MODEL}-VoiceDesign"
    missing = [name for name in (VOICE_NODE, "SaveAudio") if name not in info]
    sizes = models._options(info, VOICE_NODE, "model_choice")
    issue = ""
    if not info:
        issue = "未连接 ComfyUI，请检查服务与连接地址"
    elif missing:
        issue = "未检测到节点 " + "、".join(missing) + "，请检查 qwen3-tts-comfyui 并重启 ComfyUI"
    elif sizes and VOICE_MODEL not in sizes:
        issue = "当前节点不支持 VoiceDesign 1.7B"
    elif not (weights/"model.safetensors").is_file():
        issue = f"请将完整音色设计模型放入 ComfyUI/models/qwen-tts/{weights.name}"
    options = [] if issue else [VOICE_MODEL]
    if not issue and selected.get("model_choice", VOICE_MODEL) not in options:
        issue = "音色模型已不可用，请恢复自动选择"
    key, _, _, label = _fields("voice", info)[0]
    field = dict(key=key, label=label, options=options, preferred=VOICE_MODEL,
                 automatic=VOICE_MODEL if options else "")
    return dict(backend=BACKENDS["voice"], label=LABELS["voice"], models=selected, fields=[field], issue=issue)


def describe(flow, info, *, graph=None):
    selected = settings.get(_key(flow), {}).get("models", {})
    if flow == "voice":
        return _voice_flow(info, selected)
    video = flow == "video"
    template = _template(video)
    fields, problems = [], []
    missing = set()
    if not info:
        problems.append("未连接 ComfyUI，请检查服务与连接地址")
    if not video and "SaveImage" not in info:
        missing.add("SaveImage")
    for key, node, field, label in _fields(flow, info):
        if graph is not None and node not in graph:
            continue  # An independent second pass never loads the first pass models.
        kind = template[node]["class_type"]
        if kind not in info:
            missing.add(kind)
        preferred = template[node]["inputs"].get(field, "auto")
        options = [v for v in models._options(info, kind, field) if _allowed(v, key, field)]
        # Put named H3 weights first while still allowing locally renamed models.
        options.sort(key=lambda v: "h3" not in v.lower())
        automatic = _automatic(key, preferred, options)
        if not automatic and preferred == "auto":
            automatic = "auto"  # No known match, leave the optional input to Tela.
        value = selected.get(key, "")
        issue = ""
        if value and value not in options:
            issue = f"{label} 已不可用，原选择为 {value}"
        elif not value and not automatic:
            # Old wrappers can omit combo metadata. Preserve the original video template.
            if video and not info.get(kind, {}).get("input", {}).get("required"):
                automatic = preferred
            elif field == "image_vae":
                issue = "未匹配到 H3 图片 VAE（2D），请检查模型文件"
            else:
                issue = f"请选择{label}" if options else f"缺少{label}"
        if issue and kind in info:
            problems.append(issue)
        fields.append(dict(key=key, label=label, options=options, automatic=automatic, preferred=_basename(preferred)))
    if info and missing:
        problems.insert(0, "未检测到节点 " + "、".join(sorted(missing)))
    if flow == "edit" and not missing and not reference_limit(info):
        problems.append("请检查 Tela 参考图输入和 LoadImage 节点")
    if flow == "edit" and "video_vae" in selected and len(fields) == len(IMAGE_FIELDS):
        problems.append("当前 Tela 不支持指定参考图编码器，请更新节点或恢复默认")
    return dict(backend=BACKENDS[flow], label=LABELS[flow], models=selected, fields=fields,
                issue="，".join(dict.fromkeys(problems)))


def save(data, info):
    if not isinstance(data, dict) or not isinstance(data.get("flow"), str) or data["flow"] not in BACKENDS:
        raise ValueError("请选择可用的工作流")
    flow, choices = data["flow"], data.get("models")
    if data.get("backend") != BACKENDS[flow] or not isinstance(choices, dict):
        raise ValueError("请检查工作流类型和模型选项")
    fields = {f["key"]:f for f in describe(flow, info)["fields"]}
    for key, value in choices.items():
        if key not in fields or not isinstance(value, str) or value not in fields[key]["options"]:
            raise ValueError("所选模型不在当前 ComfyUI 的可用列表中，请刷新模型列表后重选")
    settings.set_value(_key(flow), dict(backend=BACKENDS[flow], models=choices))


def apply(flow, graph, info):
    """Resolve only connected inputs, before a prompt can enter the queue."""
    selection = describe(flow, info, graph=graph)
    if selection["issue"]:
        raise ValueError(f"请检查工作流配置中的{LABELS[flow]}。{selection['issue']}")
    values = {f["key"]:selection["models"].get(f["key"], f["automatic"]) for f in selection["fields"]}
    for key, node, field, _ in _fields(flow, info):
        if key in values and values[key] != "auto":
            graph[node]["inputs"][field] = values[key]


def video_models(graph):
    """Snapshot the models in the submitted graph, independent of future settings."""
    return {key:graph[node]["inputs"][field] for key,node,field,_ in VIDEO_FIELDS if node in graph}
