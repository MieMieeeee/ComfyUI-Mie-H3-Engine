"""Submit the exact confirmed application as one H3-managed production."""
import json
import re
import time
import uuid

from webapp import config
from webapp.services.visual_options import DEFAULT_SIZE, dimensions
from webapp.services import jsonfile, comfy, library, progress, runner, runname, history, workflow_config
from webapp.services import script_application as applications
from tela_production import compile_application, validate_for_segments
from tela_production.preflight import WEB_SEED, assess


def _acceptance(draft, document, report):
    """Freeze the checks for this take, independently of render success."""
    items = []

    def add(kind, text):
        items.append(dict(kind=kind, text=text, status="pending"))

    add("cast", "人物外貌、身份与台词中的称谓一致，跨幕没有换人。")
    add("speech", "逐句核对台词、口型、音色和发言人。")
    add("acting", "关键动作、视线和对白对象符合剧情。")
    names = {r["id"]:r["name"] for r in document["script"]["roles"]}
    descriptions = {}
    for row in draft.get("identities", []):
        if row.get("source") == "script" and row.get("identity_en"):
            descriptions.setdefault(row["identity_en"].strip(" .").casefold(), set()).add(names[row["role_id"]])
    for group in descriptions.values():
        if len(group) > 1:
            add("cast", "、".join(sorted(group)) + "使用同一外貌描述，检查人物是否混淆。")
    speakers = {e["id"]:names[e["character"]] for s in document["script"]["shots"]
                for e in s["events"] if e["type"] == "dialogue"}
    for i, act in enumerate(document["acts"], 1):
        for j, eid in enumerate(act["event_ids"], 1):
            target = act.get("listeners", {}).get(eid)
            if target:
                add("listener", f"第 {i} 幕第 {j} 条，{speakers[eid]}对{names[target]}说。")
    for gap in draft.get("profile_gaps", []):
        acts = "、".join(map(str, gap["acts"]))
        field = "声线" if gap["kind"] == "voice" else "外貌"
        add("profile", f"第 {acts} 幕，{gap['name']}未指定{field}，核对实际表现。")
    for text in draft.get("review_notes", []):
        add("review", text)
    for check in report.get("checks", []):
        add("preflight", f"第 {check['act']} 幕，{check['message']}")
    return dict(plan_sha256=report["plan_sha256"], items=items)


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
    if any("continue_from" in s for s in result.plan["shots"]):
        stages = ([] if take_id else ["MieH3SegmentFirstPass"]) + (
            ["MieH3SegmentSecondPass"] if quality == "standard" else [])
        if any("continue_from_v1" not in (info[node].get("description") or "") for node in stages):
            raise ValueError("跨幕续接需要新版 H3 节点。请更新并重启 ComfyUI，或在逐幕设置中改为硬切。")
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


class Unconfirmed(RuntimeError):
    """A submission may have reached Comfy, but we have no prompt id yet."""


def _receipt(key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("无效的制作请求编号")
    return config.JOBS_FILE.parent / "pending-renders" / (key + ".json")


def _check(record, name, title, data=None):
    p = record["params"]
    if record["script"] != name or p["application_title"] != title or (data and (
            p["application_revision"] != data.get("revision") or p["input_hash"] != data.get("input_hash")
            or p["quality"] != data.get("quality", "preview") or p.get("preview_job") != data.get("preview_job")
            or p["plan_sha256"] != data.get("plan_sha256", p["plan_sha256"])
            or p.get("board_hash") != data.get("board_hash"))):
        raise applications.Conflict("此制作编号已用于其他方案或版本，请先核对制作历史。")
    return record


def _accepted(record, client, prompt_id, number=None):
    record.update(job_id=prompt_id, number=number)
    shots, classes = record.pop("_shots"), record.pop("_classes")
    path = _receipt(record["params"]["request_id"])
    persisted = runner._remember(record)
    if not persisted:
        # Even when jobs.json is unavailable, return the live job to the caller.
        # A failed receipt update leaves the original client id intact.
        try:
            pending = json.loads(path.read_text("utf8"))
            jsonfile.write_json(path, dict(pending, prompt_id=prompt_id, number=number))
        except (OSError, ValueError):
            pass
    progress.register(prompt_id, client, run_name=record["run_name"], script=record["script"],
                      title=record["title"], shot_total=shots, nodes=classes)
    if persisted:
        path.unlink(missing_ok=True)
    return record


def _prune_dismissed():
    cutoff = time.time() - 7 * 86400
    for path in (config.JOBS_FILE.parent / "pending-renders").glob("*.json"):
        try:
            if path.stat().st_mtime >= cutoff or not re.fullmatch("[0-9a-f]{32}", path.stem):
                continue
            entry = json.loads(path.read_text("utf8"))
            if entry["dismissed"] is True and entry["record"]["params"]["request_id"] == path.stem:
                path.unlink()
        except (OSError, ValueError, KeyError, TypeError):
            continue


def pending_request(name, title):
    """Discover an unresolved submission even when the browser lost its key."""
    for path in (config.JOBS_FILE.parent / "pending-renders").glob("*.json"):
        try:
            pending = json.loads(path.read_text("utf8"))
            record = pending["record"]
            if (not pending.get("dismissed") and record["script"] == name and
                    record["params"]["application_title"] == title and
                    record["params"]["request_id"] == path.stem and not runner.submission_record(path.stem)):
                return path.stem
        except (OSError, ValueError, KeyError, TypeError):
            continue


def _recover(name, title, key):
    path = _receipt(key)
    accepted = runner.submission_record(key)
    if accepted:
        return _check(accepted, name, title)
    if path.exists():
        pending = json.loads(path.read_text("utf8"))
        record = _check(pending["record"], name, title)
        if pending["server"] == comfy.base_url():
            found = pending.get("prompt_id") or comfy.find_submission(pending["client"])
            if found:
                return _accepted(record, pending["client"], found, pending.get("number"))
    return {"status": "unconfirmed"}


def reconcile(name, title, key, dismiss=False):
    with runner._submit_lock:
        path = _receipt(key)
        if dismiss and path.exists():
            pending = json.loads(path.read_text("utf8"))
            _check(pending["record"], name, title)
            jsonfile.write_json(path, dict(pending, dismissed=True))
            _prune_dismissed()
            return {"status": "dismissed"}
        return _recover(name, title, key) if not dismiss else {"status": "dismissed"}


def submit(name, title, data):
    key = data.get("request_id", uuid.uuid4().hex)
    path = _receipt(key)
    with runner._submit_lock:
        accepted = runner.submission_record(key)
        if accepted:
            return _check(accepted, name, title, data)
        if path.exists():
            raise Unconfirmed("正在核对上一次提交，请勿重复制作。")
        previous = pending_request(name, title)
        if previous:
            try:
                recovered = _recover(name, title, previous)
            except (RuntimeError, OSError, ValueError) as exc:
                raise applications.Conflict("上次制作还没有回执，请刷新后查询原任务。") from exc
            if recovered.get("job_id"):
                return _check(recovered, name, title, data)
            raise applications.Conflict("上次制作还没有回执，请刷新后查询原任务。")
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
        client = "mie-web-"+uuid.uuid4().hex
        record = dict(script=name, _shots=len(document["acts"]),
                      _classes={k:v["class_type"] for k,v in graph.items()},
                      title=runname.work_title(name,attempt),run_name=effective,attempt=attempt,
                      submitted_at=runner._now(),status="queued",error="",nodes=len(graph),
                      role_assets={b["role_id"]:b["source"]["name"] for b in document["bindings"]
                                   if b["kind"]=="portrait" and b.get("source",{}).get("name")},
                      scene_asset="",snapshot_dir="",continued=False,
                      params=dict(request_id=key, board_hash=draft["board_hash"], width=width, height=height, steps=6,
                                  workflow="tela_h3", workflow_models=workflow_config.video_models(graph),
                                  visual_style=document["script"].get("look", ""),
                                  refine_steps=3 if quality=="standard" else 0, quality=quality,
                                  preview_job=data.get("preview_job"), input_hash=draft["input_hash"], application_title=title,
                                  plan_sha256=report["plan_sha256"], preflight=report,
                                  accepted_review=report["review_id"],
                                  profile_gaps=draft.get("profile_gaps", []),
                                  review_notes=draft.get("review_notes", []),
                                  acceptance=_acceptance(draft, document, report),
                                  image_reviews=draft.get("image_reviews", {}),
                                  application_revision=draft["revision"],backend="segment-v1"))
        history.claim_attempt(name, attempt)
        _prune_dismissed()
        jsonfile.write_json(path, dict(client=client, server=comfy.base_url(), record=record))
        try:
            result = comfy.submit(graph, client_id=client)
        except comfy.PromptRejected:
            path.unlink(missing_ok=True)
            raise
        except (RuntimeError, OSError) as exc:
            raise Unconfirmed("未收到制作回执，请先查询原任务。") from exc
        try:
            return _accepted(record, client, result["prompt_id"], result.get("number"))
        except (RuntimeError, OSError, ValueError) as exc:
            raise Unconfirmed("任务已提交，正在核对制作记录。") from exc
