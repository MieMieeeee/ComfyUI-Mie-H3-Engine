"""Server-owned Tela H3 Image, Z-Image Turbo and Qwen voice design graphs."""
import json

from webapp.services import comfy, workflow_config


_IMAGE_GRAPH = workflow_config.IMAGE_GRAPH


def _node(name, **inputs):
    return dict(class_type=name, inputs=inputs)


def z_image(info, kind):
    graph = json.loads(workflow_config.Z_IMAGE_GRAPH.read_text("utf8"))
    workflow_config.apply("image", graph, info, backend=workflow_config.Z_IMAGE)
    graph["9"]["inputs"]["filename_prefix"] = "H3/preparation/" + kind
    if kind != "portrait":
        graph["13"]["inputs"].update(width=1344, height=768)
    return dict(graph=graph, prompt=["6","text"], seed=["3","seed"], images=[], output="9",
                backend=workflow_config.Z_IMAGE, captions=[], prefix="")


def image(info, kind, labels):
    if not labels and workflow_config.image_backend() == workflow_config.Z_IMAGE:
        return z_image(info, kind)
    if "MieTelaImage" not in info or "SaveImage" not in info:
        return None
    # Converted from Tela H3 Image.json. Each submission gets its own graph.
    graph = json.loads(_IMAGE_GRAPH.read_text("utf8"))
    inputs = graph["1"]["inputs"]
    limit = workflow_config.reference_limit(info)
    if len(labels) > limit:
        if not limit:
            raise ValueError("本机缺少 Tela 参考图输入或 LoadImage，请检查 Tela 版本并重启 ComfyUI")
        raise ValueError(f"本次共 {len(labels)} 张图，Tela 最多支持 {limit} 张，请减少参考图")
    workflow_config.apply("edit" if labels else "image", graph, info, backend="tela_h3_image")
    from .visual_options import image_dimensions, DEFAULT_SIZE
    inputs["width"], inputs["height"] = image_dimensions("576x768" if kind=="portrait" else DEFAULT_SIZE)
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


def voice(info, *, text="窗外的阳光照进来，我把刚买的书放在桌上。", language="Chinese", required=False):
    graph = {
        "1":_node(workflow_config.VOICE_NODE,text=text,
                  instruct="",device="auto",precision="bf16",language=language,
                  seed=0,attention="sdpa",unload_model_after_generate=True),
        "2":_node("SaveAudio",audio=["1",0],filename_prefix="H3/preparation/voice"),
    }
    try:
        workflow_config.apply("voice", graph, info)
    except ValueError:
        if required:
            raise
        return None
    return dict(graph=graph,prompt=["1","instruct"],seed=["1","seed"],output="2",
                prefix="自然、清晰地朗读，从第一个字直接开始，句尾自然收声")


def defaults(kind, labels=()):
    info = comfy.object_info()
    if kind == "voice":
        return voice(info)
    result = image(info,kind,labels)
    if not result:
        flow = "edit" if labels else "image"
        raise ValueError("尚未配置图像工作流。" + workflow_config.describe(flow, info)["issue"])
    return result
