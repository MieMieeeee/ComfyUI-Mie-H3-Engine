"""Submit the exact confirmed application as one H3-managed production."""
import json
import re
import uuid

from webapp import config
from webapp.services.visual_options import DEFAULT_SIZE, dimensions
from webapp.services import comfy, library, progress, runner, runname, history, workflow_config
from webapp.services import script_application as applications
from tela_production import compile_application, validate_for_segments
from tela_production.preflight import WEB_SEED, assess


def graph_for(document, name, info, seed=WEB_SEED, *, quality="preview", take_id=None, accepted_review=None):
    if not info:
        raise ValueError("未连接 ComfyUI。请启动服务并检查工作台连接地址。")
    if quality not in ("preview", "standard") or (take_id and quality != "standard"):
        raise ValueError("请选择快速预览或标准成片")
    result = compile_application(document, base_seed=seed)
    report = assess(document, result.plan)
    if accepted_review is not None and report["review_id"] != accepted_review:
        raise applications.Conflict("计划或预检结果已变化，请重新确认。")
    validate_for_segments(result.plan, info)
    def template(stage):
        path = config.REPO_ROOT / "examples" / f"tela_segment_{stage}.api.json"
        return json.loads(path.read_text("utf8"))
    graph = template("first")
    export = template("second")
    size = document.get("video_size", DEFAULT_SIZE)
    for stage, refined in ((graph, False), (export, True)):
        width, height = dimensions(size, refined)
        stage["50"]["inputs"].update(width=width, height=height)
    if take_id:
        if not re.fullmatch("[a-f0-9]{64}", take_id):
            raise ValueError("一采存档编号无效")
        graph = export
        graph["50"]["inputs"]["take_id"] = take_id
    else:
        graph.update({key:export[key] for key in ("52","90","91","115")})
        if quality == "standard":
            # Publish both takes in one DAG. Decode only the refined one.
            graph.update({key:export[key] for key in ("120","121","122","123")})
            graph["60"] = export["50"]
            graph["60"]["inputs"]["take_id"] = ["53",0]
            graph["63"] = export["53"]
            graph["63"]["inputs"]["batch"] = ["60",0]
            graph["52"]["inputs"]["take_id"] = ["63",0]
    needed = {n["class_type"] for n in graph.values()}
    if not take_id:
        needed.add("EmptyMiniMaxH3LatentAV")
    if quality == "standard":
        needed.add("MiniMaxH3LatentUpscaleWithModel")
    missing = needed - info.keys()
    if missing:
        raise ValueError("缺少节点，请更新 H3 Engine 后重启 ComfyUI · " + "、".join(sorted(missing)))
    if take_id:
        if "expected_plan_sha256" not in info["MieH3SegmentSecondPass"].get("input", {}).get("optional", {}):
            raise ValueError("独立二采需要校验一采存档，请更新 H3 Engine 并重启 ComfyUI。")
        graph["50"]["inputs"]["expected_plan_sha256"] = report["plan_sha256"]
    ports = info.get("MieH3SegmentFirstPass", {}).get("input", {}).get("optional", {})
    if "continuation_model" in ports and any(
            a["transition"] not in ("start", "hard_cut") or "seed" in a for a in document["acts"]):
        raise ValueError("ComfyUI 仍在使用旧版 H3 调度节点，请更新 H3 Engine 后重启 ComfyUI。")
    if not take_id:
        if (document["script"].get("timing_mode") == "net_v1"
                and "net_v1" not in (info["MieH3TelaScriptApplication"].get("description") or "")):
            raise ValueError("ComfyUI 尚未加载支持节拍的 H3 Engine。请更新 H3 Engine 和 Mie Craft 并重启 ComfyUI。")
        script = document["script"]
        capabilities = info["MieH3TelaScriptApplication"].get("description") or ""
        if (any("during" in e or "delivery" in e for shot in script["shots"] for e in shot["events"])
                or "<Character " in json.dumps(script.get("execution", {}))
                or any("scene_shift_en" in s for s in script.get("thought_staging", {}).values())):
            if not all(key in capabilities for key in ("character_refs_v1", "scene_shift_v1")):
                raise ValueError("ComfyUI 仍在使用旧版剧本接口。请同步更新 H3 Engine 和 Mie-Craft，并重启 ComfyUI。")
        if any(shot.get("frame_locks") for shot in result.plan["shots"]):
            if "use_frame_locks" not in ports:
                raise ValueError("当前 ComfyUI 尚未加载首尾帧支持。请更新 H3 Engine 并重启 ComfyUI，或取消首尾帧。")
            graph["50"]["inputs"]["use_frame_locks"] = True
        if "h3_origin_v1" not in capabilities or "require_origin" not in ports:
            raise ValueError("当前 ComfyUI 不支持计划与素材同源校验，请更新 H3 Engine 并重启 ComfyUI。")
        if any("media_sha256" in b for b in document["bindings"]) and "media_hash_v1" not in capabilities:
            raise ValueError("ComfyUI 尚未支持素材内容校验，请更新 H3 Engine 并重启 ComfyUI。")
        graph["50"]["inputs"]["require_origin"] = True
        graph["42"]["inputs"].update(application_json=json.dumps(document,ensure_ascii=False),
                                     base_seed=seed, library_dir=str(library.library_dir()))
        # Use exactly the locally reviewed production plan even across plugin updates.
        graph["50"]["inputs"]["plan_json"] = json.dumps(result.plan, ensure_ascii=False)
    graph["91"]["inputs"]["filename_prefix"] = "h3_chains/"+name+"/final/"+quality
    workflow_config.apply("video", graph, info)
    return graph


def submit(name, title, data):
    with runner._submit_lock:
        draft = applications.application(name, title)
        if draft.get("execution_changes"):
            raise applications.Conflict("剧本有改动，请先核对英文执行描述。变动项为" + "、".join(draft["execution_changes"]))
        if not draft["confirmed"] or any(data.get(k)!=draft[k] for k in ("revision","board_hash","input_hash")):
            raise applications.Conflict("剧本、素材或方案已变动，请刷新后核对。")
        document = applications.handoff(draft)
        if data.get("plan_sha256", draft["preflight"]["plan_sha256"]) != draft["preflight"]["plan_sha256"]:
            raise applications.Conflict("已确认的计划发生变化，请重新检查。")
        attempt = runner.next_attempt(name)
        effective = runner._effective_run_name(name, "", attempt)
        runner._refuse_a_duplicate(effective, name)
        quality = data.get("quality", "preview")
        size = document.get("video_size", DEFAULT_SIZE)
        width, height = dimensions(size, quality=="standard")
        info = comfy.object_info()
        take_id = None
        if data.get("preview_job"):
            source = runner.find_record(data["preview_job"])
            params = source.get("params") or {}
            if (source.get("status") != "success" or source.get("script") != name
                    or params.get("quality") != "preview" or params.get("application_title") != title
                    or (params.get("width",960), params.get("height",544)) != dimensions(size)
                    or params.get("application_revision") != draft["revision"]
                    or params.get("input_hash") != draft["input_hash"]):
                raise applications.Conflict("一采与当前方案不一致，请使用标准成片重新检查各幕缓存。")
            take_id = params.get("first_take") or source.get("texts", {}).get("53")
            if not take_id:
                raise ValueError("没有可用的一采存档，请重新制作。")
        report = draft["preflight"]
        if take_id and params.get("plan_sha256") != report["plan_sha256"]:
            raise applications.Conflict("一采计划已变化，无法直接复用。")
        graph = graph_for(document, effective, info, quality=quality, take_id=take_id,
                          accepted_review=report["review_id"])
        client = "mie-web-"+uuid.uuid4().hex[:12]
        history.claim_attempt(name, attempt)
        result = comfy.submit(graph, client_id=client)
        record = dict(job_id=result["prompt_id"],number=result.get("number"),script=name,
                      title=runname.work_title(name,attempt),run_name=effective,attempt=attempt,
                      submitted_at=runner._now(),status="queued",error="",nodes=len(graph),
                      role_assets={b["role_id"]:b["source"]["name"] for b in document["bindings"]
                                   if b["kind"]=="portrait" and b.get("source",{}).get("name")},
                      scene_asset="",snapshot_dir="",continued=False,
                      params=dict(width=width, height=height, steps=6,
                                  workflow="tela_h3", workflow_models=workflow_config.video_models(graph),
                                  visual_style=document["script"].get("look", ""),
                                  refine_steps=3 if quality=="standard" else 0, quality=quality,
                                  preview_job=data.get("preview_job"), input_hash=draft["input_hash"], application_title=title,
                                  plan_sha256=report["plan_sha256"], preflight=report,
                                  accepted_review=report["review_id"],
                                  image_reviews=draft.get("image_reviews", {}),
                                  application_revision=draft["revision"],backend="segment-v1"))
        runner._remember(record)
        progress.register(record["job_id"],client,run_name=effective,script=name,title=record["title"],
                          shot_total=len(document["acts"]),nodes={k:v["class_type"] for k,v in graph.items()})
        return record
