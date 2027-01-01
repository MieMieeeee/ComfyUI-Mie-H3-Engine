"""Only the active ComfyUI registry may supply a model to a built-in graph."""
import pytest

from webapp.services import application_presets, comfy, settings


@pytest.fixture
def images(monkeypatch):
    info = {"LoadImage": {}, "SaveImage": {}, "MieTelaImage": {"input": {
        "required": {
            "checkpoint": ["COMBO", {"options": ["other.safetensors", "MiniMax-H3/tela-minimax-h3-image-int4.safetensors"]}],
            "text_encoder": [["(select a text encoder file)", "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"]],
            "image_vae": [["(select a VAE file)", "minimax_h3_video_vae_fp16.safetensors"]]},
        "optional": {"video_vae": [["auto", "minimax_h3_video_vae_fp16.safetensors"]],
                     "reference_images": ["COMFY_AUTOGROW_V3", {"template":{"prefix":"ref_image_", "max":9}}]}}}}
    monkeypatch.setattr(comfy, "object_info", lambda: info)
    return info


def save(client, flow, models):
    backend = "tela_h3" if flow == "video" else "tela_h3_image"
    return client.post("/api/workflows", json=dict(flow=flow, backend=backend, models=models))


def test_environment_offline_keeps_authoring_private_and_never_calls_models(client, monkeypatch):
    from webapp.services import llm, environment
    monkeypatch.setattr(comfy, "object_info", lambda: {})
    monkeypatch.setattr(comfy, "_request", lambda *a, **kw: pytest.fail("unexpected request"))
    monkeypatch.setattr(llm, "list_platforms", lambda: [dict(
        current=True, host=False, has_key=True, name="Provider", model="Demo", key_masked="private")])
    original = environment.metadata.version
    monkeypatch.setattr(environment.metadata, "version", lambda n: "0.1" if n=="comfyui-mie-llm" else original(n))
    response = client.get("/api/workflows")
    rows = {r["key"]:r for r in response.json["environment"]}
    assert set(rows) == {"server", "python", "llm"}
    assert rows["server"]["state"] == "warn" and rows["llm"]["state"] == "ok"
    assert "private" not in response.get_data(as_text=True)
    assert "comfyui-mie-llm>=0.3.0" in rows["python"]["detail"]


def test_environment_reports_sampler_signature_and_independent_missing_models(client, images):
    from webapp.services import workflow_config as wf
    for _, node, field, _ in wf.VIDEO_FIELDS:
        n = wf._template(True)[node]
        model = n["inputs"][field]
        inputs = images.setdefault(n["class_type"], {"input":{"required":{}}})["input"]["required"]
        inputs.setdefault(field, [[]])[0].append(model)
    images.update(MieTelaRuntimeSettings={}, MieTelaSegmentSamplerV1={})
    del images["LatentUpscaleModelLoader"]
    rows = {r["key"]:r for r in client.get("/api/workflows").json["environment"]}
    assert rows["first"]["state"] == rows["decode"]["state"] == "ok"
    assert "latent_upscale_models" in rows["second"]["detail"]
    assert "接口不兼容" in rows["tela"]["detail"]
    assert "EmptyMiniMaxH3LatentAV" in rows["native"]["detail"]
    assert "MieH3SegmentFirstPass" in rows["engine"]["detail"]
    assert "models/vae/" in rows["edit"]["detail"]
    assert rows["runtime"]["state"] == "unknown"
    assert "qwen3-tts-comfyui" in rows["voice"]["detail"]


def test_runtime_probe_is_explicit_no_update_and_no_leaked_paths(client, images, monkeypatch):
    events = []
    def request(url, payload, method, timeout):
        assert url == comfy.base_url()+"/mie/tela/check-runtime" and payload == {} and method == "POST"
        events.append(url)
        return b'{"event":"progress"}\n{"event":"result","runtime_ready":true,"status":"secret/path Tela v0.6.1"}\n'
    monkeypatch.setattr(comfy, "_request", request)
    server = client.get("/api/workflows").json["server_id"]
    path = "/api/workflows/check-runtime"
    assert client.post(path, json={"server_id":"other"}).status_code == 409 and not events
    result = client.post(path, json={"server_id":server}).json
    assert len(events)==1 and result["state"]=="ok" and "v0.6.1" in result["detail"]
    assert "secret" not in result["detail"]
    assert "secret/path" not in str(settings.read())
    def current():
        snapshot = client.get("/api/workflows").json
        return next(row for row in snapshot["environment"] if row["key"]=="runtime")
    assert current()==result and result["checked_at"] > 0
    original = comfy.base_url()
    settings.set_value("comfyui_url","http://other-server:8188")
    assert current()["state"]=="unknown"
    settings.set_value("comfyui_url",original)
    assert current()==result and len(events)==1
    for raw, state in [(b'{"event":"result","runtime_ready":false}', "warn"), (b"bad", "unknown")]:
        monkeypatch.setattr(comfy, "_request", lambda *a, **kw: raw)
        assert client.post(path, json={"server_id":server}).json["state"] == state
        assert current()["state"] == state


def test_voice_design_requires_installed_model_and_returns_playable_sample(client, monkeypatch, tmp_path):
    import soundfile
    from webapp import config
    from webapp.services.workflow_config import VOICE_NODE

    monkeypatch.setattr(config, "COMFYUI_ROOT", tmp_path)
    info = {VOICE_NODE: {"input": {"required": {
        "model_choice": [["0.6B", "1.7B"]], "language": [["Auto", "Chinese"]]
    }}}, "SaveAudio": {}}
    monkeypatch.setattr(comfy, "object_info", lambda: info)
    submissions = []
    def submit(graph, client_id):
        submissions.append(graph)
        return {"prompt_id": "voice-1"}
    monkeypatch.setattr(comfy, "submit", submit)
    api = "/api/assets/voice-design"
    data = {"description": "温暖清亮的女声", "text": "你要一起去吗？"}
    assert "VoiceDesign" in client.post(api, json=data).json["error"]
    weights = tmp_path / "models/qwen-tts/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
    weights.mkdir(parents=True)
    (weights / "model.safetensors").touch()
    flow = client.get("/api/workflows").json["flows"]["voice"]
    assert flow["fields"][0]["options"] == ["1.7B"]
    for size, status in (("0.6B", 400), ("1.7B", 200)):
        response = client.post("/api/workflows", json=dict(
            flow="voice", backend="qwen3_tts", models={"model_choice": size}))
        assert response.status_code == status
    for invalid in ({"description": " "}, {"description": "长"*201}, {"text": ""}, {"text": "长"*161}):
        assert client.post(api, json={**data, **invalid}).status_code == 400
    assert not submissions
    response = client.post(api, json=data)
    assert response.status_code == 202
    inputs = submissions[0]["1"]["inputs"]
    assert inputs["instruct"] == data["description"] and inputs["text"] == data["text"]
    assert inputs["model_choice"] == "1.7B" and inputs["language"] == "Auto"
    assert submissions[0]["2"]["inputs"]["audio"] == ["1", 0]
    path = api + "/" + response.json["ticket"]
    history = {}
    monkeypatch.setattr(comfy, "history", lambda key: history[key])
    assert client.get(path + "bad").status_code == 400
    history["voice-1"] = {}
    assert client.get(path).status_code == 202
    (tmp_path / "output").mkdir()
    soundfile.write(tmp_path / "output/voice.flac", [0.1]*24000, 24000)
    history["voice-1"] = {"outputs":{"2":{"audio":[{"type":"output","filename":"voice.flac"}]}}}
    result = client.get(path).json
    assert result["state"] == "ready"
    assert client.get(result["url"]).data.startswith(b"RIFF")


def test_z_image_design_and_profiles_are_separate_from_tela(client, images, monkeypatch, tmp_path):
    from webapp import config
    from PIL import Image
    monkeypatch.setattr(config, "COMFYUI_ROOT", tmp_path)
    images.update({kind:{} for kind in ("CLIPTextEncode","EmptySD3LatentImage","VAEDecode","KSampler")})
    model = "local/z_image_turbo_bf16.safetensors"
    for node, field, options in (
        ("UNETLoader", "unet_name", [model,"z-image-turbo-fp8-aio.safetensors","h3.safetensors"]),
        ("CLIPLoader", "clip_name", ["Qwen/qwen_3_4b.safetensors","qwen3vl_32b.safetensors"]),
        ("VAELoader", "vae_name", ["Flux/ae.safetensors","flux2-vae.safetensors"]),
    ):
        images[node] = {"input":{"required":{field:[options]}}}
    assert save(client,"image",{"checkpoint":"other.safetensors"}).status_code == 200
    z = {"flow":"image","backend":"z_image_turbo","models":{"unet":model}}
    assert client.post("/api/workflows",json={**z,"flow":"edit"}).status_code == 400
    assert client.post("/api/workflows",json={**z,"models":{"unet":"h3.safetensors"}}).status_code == 400
    flow=client.post("/api/workflows", json=z).json["flows"]["image"]
    assert not flow["issue"] and all(len(f["options"])==1 for f in flow["fields"])
    assert client.get("/api/application-presets").json["image_engine"]=="Z-Image Turbo"
    assert client.get("/api/workflows").json["image_variants"]["tela_h3_image"]["models"] == {"checkpoint":"other.safetensors"}
    assert save(client,"image",{}).json["image_variants"]["z_image_turbo"]["models"] == z["models"]
    api = "/api/assets/image-design"
    data = dict(kind="character",description="短发主持人")
    calls=[]
    monkeypatch.setattr(comfy,"submit",lambda graph,client_id:calls.append(graph) or {"prompt_id":"123"})
    assert client.post(api,json={**data,"kind":"other"}).status_code == 400
    assert client.post(api,json={**data,"description":" "}).status_code == 400
    assert not calls
    response=client.post(api,json={**data,"graph":{"6":{}}})
    assert response.status_code==202
    graph=calls[0]
    assert graph["16"]["inputs"]["unet_name"]==model
    assert graph["6"]["inputs"]["text"].endswith(data["description"])
    assert graph["13"]["inputs"]["width"]==832 and graph["3"]["inputs"]["steps"]==9
    ticket=response.json["ticket"]
    assert client.get("/api/assets/voice-design/"+ticket).status_code==400
    (tmp_path/"output").mkdir()
    Image.new("RGB",(64,96),"green").save(tmp_path/"output/result.png")
    monkeypatch.setattr(comfy,"history",lambda key:{"outputs":{"9":{"images":[{"type":"output","filename":"result.png"}]}}})
    result=client.get(api+"/"+ticket).json
    assert result["state"]=="ready" and client.get(result["url"]).mimetype=="image/png"
    del images["KSampler"]
    assert "KSampler" in client.post(api,json=data).json["error"] and len(calls)==1


def test_lan_image_int4_resolves_but_missing_2d_vae_has_specific_guidance(client, images):
    response = client.get("/api/workflows")
    assert response.status_code == 200
    image = response.json["flows"]["image"]
    fields = {f["key"]:f for f in image["fields"]}
    assert fields["checkpoint"]["automatic"].endswith("image-int4.safetensors")
    assert fields["image_vae"]["options"] == []
    caps = client.get("/api/application-presets").json
    assert caps["connected"] and caps["reference_limit"] == 9
    assert "图片 VAE" in caps["issues"]["edit"] and "主模型" not in caps["issues"]["edit"]
    assert "composition" not in caps["presets"]
    with pytest.raises(ValueError, match="图片 VAE"):
        application_presets.defaults("composition", ["场景", "顾客"])
    images["MieTelaImage"]["input"]["required"]["image_vae"][0].append("models/minimax_h3_image_vae_fp16.safetensors")
    spec = application_presets.defaults("composition", ["柜台", "甲", "乙", "丙"])
    assert len(spec["images"]) == 4 and spec["graph"]["1"]["inputs"]["checkpoint"].endswith("image-int4.safetensors")


def test_four_reference_edit_passes_registered_video_encoder_even_with_auto_default(client, images):
    node = images["MieTelaImage"]["input"]
    image = "minimax_h3_image_vae_fp16.safetensors"
    fp16 = r"MiniMax-H3\minimax_h3_video_vae_fp16.safetensors"
    int8 = "MiniMax-H3/minimax_h3_video_vae_int8_convrot.safetensors"
    options = ["auto", image, "taeh3.safetensors", int8, fp16]
    node["required"]["image_vae"] = ["COMBO", {"options": options}]
    node["optional"]["video_vae"] = ["COMBO", {"default":"auto", "options":options}]

    def edit():
        return application_presets.defaults("composition", ["柜台", "甲", "乙", "丙"])["graph"]["1"]["inputs"]

    assert edit().get("video_vae") == fp16 and edit()["image_vae"] == image
    assert "video_vae" not in application_presets.defaults("scene")["graph"]["1"]["inputs"]
    field = next(f for f in client.get("/api/workflows").json["flows"]["edit"]["fields"] if f["key"] == "video_vae")
    assert field["automatic"] == fp16
    assert save(client, "edit", {"video_vae":int8}).status_code == 200
    assert edit()["video_vae"] == int8
    assert save(client, "edit", {}).status_code == 200
    options.remove(fp16)
    assert edit()["video_vae"] == int8
    options.remove(int8)
    assert "video_vae" not in edit()  # No known full encoder. Keep Tela's own search.


def test_separate_generation_and_editing_use_only_registered_models(client, images):
    settings.write({"unrelated": True})
    opts = images["MieTelaImage"]["input"]["required"]["image_vae"][0]
    opts.extend(["image-a.safetensors", "image-b.safetensors"])
    assert save(client, "image", {"image_vae":"image-a.safetensors"}).status_code == 200
    assert save(client, "edit", {"checkpoint":"other.safetensors", "image_vae":"image-b.safetensors",
                                 "video_vae":"minimax_h3_video_vae_fp16.safetensors"}).status_code == 200
    assert settings.get("unrelated") is True
    plain = application_presets.defaults("scene")["graph"]["1"]["inputs"]
    edit = application_presets.defaults("scene", ["原图"])["graph"]["1"]["inputs"]
    assert plain["image_vae"] == "image-a.safetensors" and "video_vae" not in plain
    assert edit["image_vae"] == "image-b.safetensors" and edit["checkpoint"] == "other.safetensors"
    assert edit["video_vae"] == "minimax_h3_video_vae_fp16.safetensors"
    opts.remove("image-b.safetensors")
    with pytest.raises(ValueError, match="image-b"):
        application_presets.defaults("scene", ["原图"])
    assert application_presets.defaults("scene")["graph"]["1"]["inputs"] == plain
    assert save(client, "edit", {}).status_code == 200
    assert not client.get("/api/workflows").json["flows"]["edit"]["models"]


def test_workflow_config_cannot_supply_graphs_paths_or_unavailable_models(client, images):
    images["MieTelaImage"]["input"]["required"]["checkpoint"][1]["options"].append("tela-minimax-h3-ref2va-int4.safetensors")
    for models in [{"prompt": "anything"}, {"graph":{}}, {"image_vae": "../secret"},
                   {"checkpoint":"tela-minimax-h3-ref2va-int4.safetensors"},
                   {"checkpoint":12}, {"text_encoder":"(select a text encoder file)"},
                   {"image_vae":"minimax_h3_video_vae_fp16.safetensors"}]:
        assert save(client, "image", models).status_code == 400
    assert save(client,"tts",{}).status_code == 400
    assert client.post("/api/workflows",json=dict(flow="video",backend="unknown",models={})).status_code == 400


def test_workflow_choices_and_registry_follow_server_and_refresh(client, monkeypatch):
    monkeypatch.setattr(comfy, "_registry_cache", {"at":0.0, "value":{}})
    calls = []
    def registry(url):
        calls.append(url)
        return {"MieTelaImage":{"input":{"required":{"checkpoint":[["test.safetensors"]]}}}}
    monkeypatch.setattr(comfy, "_json", registry)
    assert save(client, "edit", {"checkpoint":"test.safetensors"}).status_code == 200
    assert client.get("/api/workflows").json["flows"]["edit"]["models"]
    assert len(calls)==1
    settings.set_value("comfyui_url","http://second.invalid:8188")
    assert not client.get("/api/workflows").json["flows"]["edit"]["models"]
    assert calls[-1]=="http://second.invalid:8188/object_info"
    client.get("/api/workflows?refresh=1")
    assert len(calls)==3
    settings.set_value("comfyui_url","")
    assert client.get("/api/workflows").json["flows"]["edit"]["models"]=={"checkpoint":"test.safetensors"}
