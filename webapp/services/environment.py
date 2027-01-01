"""Environment checks for the built-in workflows. No model or render submissions."""
import json
import re
import time
from importlib import metadata

from tela_production.segments import SAMPLER, validate_sampler
from webapp import config
from webapp.services import comfy, llm, settings, workflow_config as workflows

ENGINE = "https://github.com/MieMieeeee/ComfyUI-Mie-H3-Engine"
TELA = "https://github.com/MieMieeeee/ComfyUI-Mie-Tela"
TTS = "https://github.com/flybirdxx/ComfyUI-Qwen-TTS"
RUNTIME_HELP = "在 ComfyUI 中打开 Tela Check Runtime，检查运行时安装、GPU 和驱动。"
FOLDERS = {"checkpoint":"diffusion_models", "unet_name":"diffusion_models", "lora":"loras",
           "text_encoder":"text_encoders", "clip_name":"text_encoders", "model_name":"latent_upscale_models"}


def _row(key, label, state, detail, **extra):
    return dict(key=key, label=label, state=state, detail=detail, **extra)


def _runtime_key(address=None):
    return f"workflows.{workflows.server_id(address)}.runtime"


def _last_runtime():
    saved = settings.get(_runtime_key())
    if (isinstance(saved, dict) and saved.get("state") in ("ok", "warn", "unknown")
            and isinstance(saved.get("detail"), str) and type(saved.get("checked_at")) is int):
        row = _row("runtime", "Tela 运行时", saved["state"], saved["detail"], checked_at=saved["checked_at"])
        if row["state"] != "ok":
            row["url"] = TELA
        return row
    return _row("runtime", "Tela 运行时", "unknown", "点击「重新检查」验证运行时及 CUDA，不会提交渲染。")


def runtime(address):
    # Bind the request and its saved verdict to the same server even if settings
    # change while CUDA initializes. Never persist the plugin's raw response.
    result = _probe_runtime(address)
    result["checked_at"] = int(time.time())
    try:
        settings.set_value(_runtime_key(address), {key: result[key] for key in ("state", "detail", "checked_at")})
    except OSError:
        result["detail"] += "（无法保存本次结果）"
    return result


def _probe_runtime(address):
    """The Tela check returns newline-delimited events. Never request install or update."""
    try:
        raw = comfy._request(address+"/mie/tela/check-runtime", {}, method="POST", timeout=35)
        for line in raw.splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if not isinstance(event, dict) or event.get("event") != "result":
                continue
            if event.get("runtime_ready") is False:
                return _row("runtime", "Tela 运行时", "warn", "运行时自检未通过。"+RUNTIME_HELP, url=TELA)
            if event.get("runtime_ready") is True:
                status = str(event.get("status", ""))
                version = re.search(r"Tela v?(\d+\.\d+\.\d+)", status)
                detail = ("Tela v"+version[1]+" · " if version else "")+"运行时自检通过"
                return _row("runtime", "Tela 运行时", "ok", detail)
    except (ValueError, comfy.ComfyUnavailable):
        pass
    return _row("runtime", "Tela 运行时", "unknown", "未取得检查结果。"+RUNTIME_HELP, url=TELA)


def _python():
    from webapp.flask_app import script_dependency_error
    issues, installed = [], []
    try:
        from packaging.requirements import Requirement
        for line in (config.REPO_ROOT/"requirements.txt").read_text("utf8").splitlines():
            spec = line.split("#", 1)[0].strip()
            if not spec:
                continue
            req = Requirement(spec)
            try:
                version = metadata.version(req.name)
            except metadata.PackageNotFoundError:
                issues.append("缺少 "+spec)
                continue
            installed.append(f"{req.name} {version}")
            if req.specifier and version not in req.specifier:
                issues.append(f"{spec}（当前 {version}）")
        if script_dependency_error():
            issues.append("Mie-Craft 剧本接口不兼容")
    except (OSError, ImportError, ValueError):
        return _row("python", "工作台 Python 依赖", "unknown", "无法核对 requirements.txt，请在启动器检查依赖。")
    hint = "、".join(issues)+"。在启动器中安装依赖，重启工作台和 ComfyUI。" if issues else "、".join(installed)
    return _row("python", "工作台 Python 依赖", "warn" if issues else "ok", hint, url=ENGINE)


def _authoring():
    try:
        platform = next((p for p in llm.list_platforms() if p["current"]), None)
    except (OSError, ValueError, TypeError, KeyError):
        platform = None
    configured = platform and (platform["host"] or platform["has_key"]) and platform["model"]
    detail = (f'{platform["name"]} · {platform["model"]}，未调用模型。' if configured
              else "请在模型设置中选择平台、模型并配置所需密钥。手动编辑不受影响。")
    return _row("llm", "AI 剧本创作", "ok" if configured else "warn", detail, url="/llm")


def _nodes(info, key, label, required, help_text, url=None):
    missing = sorted(set(required).difference(info))
    text = "缺少 "+"、".join(missing)+"。"+help_text if missing else "节点已加载"
    return _row(key, label, "warn" if missing else "ok", text, url=url)


def _models(selection, key, label, prefix="", **links):
    issues = [selection["issue"]] if not prefix and selection["issue"] else []
    for field in selection["fields"]:
        if not field["key"].startswith(prefix) or "port" not in field:
            continue
        if field["issue"] or (not field["options"] and field["automatic"] != "auto"):
            folder = FOLDERS.get(field["port"], "vae")
            issues.append(f'{field["label"]} · models/{folder}/{field["preferred"]}')
    return _row(key, label, "warn" if issues else "ok", "。".join(issues) or "模型已匹配", **links)

def inspect(info, flows, variants):
    rows = [_row("server", "ComfyUI", "ok" if info else "warn",
                 "已连接，已读取节点列表。" if info else "未能读取节点列表，请启动 ComfyUI 并核对连接地址。"),
            _python(), _authoring()]
    if not info:
        return rows

    # Split the two passes so a missing upscaler never invalidates a preview.
    first = {"MieH3SegmentFirstPass", "MieH3TelaScriptApplication", "MieH3FinishTake",
             "MieH3SegmentInput", "MieH3SegmentStore", "MieH3DecodeTake"}
    native = {"EmptyMiniMaxH3LatentAV", "VAELoader", "CreateVideo", "SaveVideo"}
    engine_help = "请安装或更新 ComfyUI-Mie-H3-Engine 并重启 ComfyUI。"
    native_help = "请更新 ComfyUI 至支持 MiniMax H3 的版本并重启。"
    tela_help = "请安装或更新 ComfyUI-Mie-Tela 并重启 ComfyUI。"
    rows.extend([
        _nodes(info, "engine", "H3 Engine", first, engine_help, ENGINE),
        _nodes(info, "native", "ComfyUI 原生视频节点", native, native_help),
        _nodes(info, "tela", "Mie-Tela 视频节点",
               {"MieTelaH3Models", "MieTelaRuntimeSettings", "MieTelaAddLoRA", SAMPLER}, tela_help, TELA),
    ])
    sampler = rows[-1]
    if sampler["state"] == "ok":
        try:
            validate_sampler(info)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            sampler.update(state="warn", detail="分段采样接口不兼容。"+tela_help)
    rows.extend([
        _last_runtime(),
        _models(flows["video"], "first", "一采模型", "first_", flow="video"),
        _models(flows["video"], "decode", "视频解码", "decode_", flow="video"),
        _nodes(info, "refine", "H3 二采节点", {"MieH3SegmentSecondPass"}, engine_help, ENGINE),
        _nodes(info, "upscale", "ComfyUI 原生放大节点",
               {"MiniMaxH3LatentUpscaleWithModel", "LatentUpscaleModelLoader"}, native_help),
        _models(flows["video"], "second", "二采模型", "second_", flow="video"),
        _models(variants[workflows.Z_IMAGE], "z", "Z-Image Turbo", flow="image", backend=workflows.Z_IMAGE),
        _models(variants["tela_h3_image"], "image", "Tela H3 Image 文生图",
                flow="image", backend="tela_h3_image", url=TELA),
        _models(flows["edit"], "edit", "Tela H3 Image 参考图编辑", flow="edit", url=TELA),
        _models(flows["voice"], "voice", "Qwen3 TTS 音色设计", flow="voice", url=TTS),
    ])
    for row in rows:
        if row["key"] == "z" and "未检测到节点" in row["detail"]:
            row["detail"] += "。这些节点由 ComfyUI 提供，请更新 ComfyUI 并重启。"
        if row["key"] in ("edit", "image") and "MieTelaImage" not in info:
            row["detail"] += "。"+tela_help
    return rows
