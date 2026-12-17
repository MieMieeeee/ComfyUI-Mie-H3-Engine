"""The workflow builder and the LLM platform settings."""

from __future__ import annotations

import pytest

from webapp.services import llm, library, workflow

from conftest import PNG_1x1, WAV_1S
from test_library import SCRIPT


# --------------------------------------------------------------------------- #
# the workflow builder
# --------------------------------------------------------------------------- #

def _native_windows_registry(graph):
    registry = {node["class_type"]: {} for node in graph.values()}
    registry.update({name: {} for name in (
        "MiniMaxH3SelectWindowSample|MieH3", "ManualSigmas", "VAEDecodeTiled")})
    registry["MiniMaxH3ContextWindows"] = {"input": {"required": {
        key: ["INT", {}] for key in ("sequential_steps", "carry_frames")}}}
    registry["LoraLoaderModelOnly"] = {"input": {"required": {"lora_name": [[
        "community/pika_h3_flex_ref2va_v1_bf16.safetensors"]]}}}
    return registry


def test_long_script_gets_window_sampling_through_the_normal_chain(plugin_root):
    long_script = json_copy(SCRIPT)
    long_script["shots"][0]["duration_seconds"] = 14
    graph = workflow.build("测试剧本", long_script, {})
    preset = workflow.configure_native_windows(graph, long_script,
                                               _native_windows_registry(graph))
    assert preset["window_frames"] == 243
    by_type = {n["class_type"]: (key, n["inputs"]) for key, n in graph.items()}
    select_id, select = by_type["MiniMaxH3SelectWindowSample|MieH3"]
    assert select["length"] == ["15", 6]
    assert select["continuation"] == ["24", 2]
    assert select["standard_latent"] == ["13", 0]
    assert select["standard_images"] == ["12", 0]
    assert graph["23"]["inputs"]["images"] == [select_id, 1]
    assert graph["25"]["inputs"]["sampled_latent"] == [select_id, 0]
    assert graph["11"]["inputs"]["samples"] == [select_id, 0]
    assert by_type["MiniMaxH3ContextWindows"][1]["sequential_steps"] == 4
    assert len(by_type["ManualSigmas"][1]["sigmas"].split(",")) == 7
    assert graph["3"]["inputs"]["generation_fingerprint"] != "v1"


def test_windows_keep_existing_graph_for_short_referenced_and_old_core(plugin_root):
    long_script = json_copy(SCRIPT)
    long_script["shots"][0]["duration_seconds"] = 14
    for board, roles, old_core in ((SCRIPT, {}, False),
                                  (long_script, {"character_1": "甲"}, False),
                                  (long_script, {}, True)):
        graph = workflow.build("测试剧本", board, roles)
        previous = json_copy(graph)
        registry = _native_windows_registry(graph)
        if old_core:
            del registry["MiniMaxH3ContextWindows"]["input"]["required"]["carry_frames"]
        assert workflow.configure_native_windows(graph, board, registry) is None
        assert graph == previous


def test_submit_pins_native_windows_and_refuses_to_switch_when_resuming(client, monkeypatch):
    from webapp.services import runner

    long_script = json_copy(SCRIPT)
    long_script["shots"][0]["duration_seconds"] = 14
    monkeypatch.setattr(library, "get_storyboard", lambda name: {"json": long_script})
    registry = _native_windows_registry(workflow.preset())
    monkeypatch.setattr(runner.comfy, "object_info", lambda: registry)
    queued = []

    def submit(graph, **kwargs):
        queued.append(graph)
        return {"prompt_id": "window-job", "number": 1}

    monkeypatch.setattr(runner.comfy, "submit", submit)
    args = {"script": "测试剧本", "role_assets": {}}
    response = client.post("/api/render/submit", json=args)
    assert response.status_code == 200
    first = response.get_json()
    assert first["params"]["native_windows"]["window_frames"] == 243
    assert any(n["class_type"] == "MiniMaxH3ContextWindows" for n in queued[0].values())
    runner._jobs[first["job_id"]]["status"] = "error"
    del registry["MiniMaxH3ContextWindows"]
    response = client.post("/api/render/submit", json={
        **args, "continue_run": True, "continue_from": first["job_id"],
    })
    assert response.status_code == 400
    assert "原生窗口采样" in response.get_json()["error"]
    assert len(queued) == 1


def test_the_slots_follow_the_scripts_roles(plugin_root):
    graph = workflow.build("测试剧本", SCRIPT,
                           {"character_1": "甲"}, run_name="run")
    plan = graph["901"]
    assert plan["class_type"] == "MieH3ScriptToPlan"
    assert plan["inputs"]["storyboard"] == ["900", 0]
    assert plan["inputs"]["character_1"] == ["910", 5]
    assert "character_2" not in plan["inputs"]


def test_generated_roles_do_not_require_asset_loaders(plugin_root):
    graph = workflow.build("测试剧本", SCRIPT, {})
    assert graph["901"]["inputs"] == {"storyboard": ["900", 0]}
    assert not any(n["class_type"] == "MieH3LoadAsset" for n in graph.values())
    assert not any(key.startswith("ref_images.") for key in graph["47"]["inputs"])


def test_a_selected_reference_keeps_its_original_role_slot(plugin_root):
    library.save_character("乙", "一个测试角色", "female voice", image_raw=PNG_1x1)
    two = json_copy(SCRIPT)
    two["roles"].append(dict(two["roles"][0], id="character_2", name="乙"))
    graph = workflow.build("测试剧本", two, {"character_2": "乙"})
    assert graph["901"]["inputs"] == {"storyboard": ["900", 0], "character_2": ["911", 5]}
    assert graph["47"]["inputs"]["ref_images.ref_image_0"] == ["902", 1]
    assert "ref_images.ref_image_1" not in graph["47"]["inputs"]


def test_the_plan_node_takes_the_assembled_plan(plugin_root):
    graph = workflow.build("测试剧本", SCRIPT, {"character_1": "甲"},
                           run_name="run")
    plan_node = graph["3"]
    assert plan_node["inputs"]["plan_json_input"] == ["901", 0]
    assert plan_node["inputs"]["run_name"] == "run"


def test_pictures_count_the_on_screen_roles_only(plugin_root):
    # Real characters: a voice slot is only wired for an asset that
    # really carries a sample - a name alone carries nothing.
    library.save_character("甲", "一个测试角色", "male voice",
                           image_raw=PNG_1x1, audio_raw=WAV_1S)
    library.save_character("乙", "一个测试角色", "female voice",
                           image_raw=PNG_1x1, audio_raw=WAV_1S)
    two = json_copy(SCRIPT)
    two["roles"].append({
        "id": "character_2", "name": "乙", "presence": "off_screen",
        "initially_visible": False, "position": "none", "voice": "female voice",
    })
    graph = workflow.build("测试剧本", two,
                           {"character_1": "甲", "character_2": "乙"})
    sampler = graph["47"]
    # one picture (甲 is on screen), two voices (both roles speak)
    assert sampler["inputs"]["ref_images.ref_image_0"] == ["902", 1]
    assert "ref_images.ref_image_1" not in sampler["inputs"]
    assert sampler["inputs"]["ref_audios.ref_audio_0"] == ["902", 11]
    assert sampler["inputs"]["ref_audios.ref_audio_1"] == ["902", 12]


def test_the_finished_file_is_named_after_the_run(plugin_root):
    """The Assemble node's filename must follow the run name, or the file
    lands under one name while the run lives under another."""
    graph = workflow.build("测试剧本", SCRIPT, {"character_1": "甲"},
                           run_name="sb_web_20261107")
    assembler = next(n for n in graph.values()
                     if n["class_type"].endswith("ChainAssemble|MieH3"))
    assert assembler["inputs"]["filename"].startswith("sb_web_20261107")


def test_the_preset_is_not_mutated_between_builds(plugin_root):
    workflow.build("测试剧本", SCRIPT, {"character_1": "甲"})
    second = workflow.build("测试剧本", SCRIPT, {"character_1": "乙"})
    assert second["910"]["inputs"]["name"] == "乙"


def test_no_link_points_at_a_node_the_build_replaced(plugin_root):
    """The build replaces the preset's asset section, so the links that
    pointed at the old nodes have to follow their replacements. A
    dangling link is not a warning: ComfyUI rejects that node when it
    validates the prompt, and the submission comes back with a
    validation error for it."""
    graph = workflow.build("测试剧本", SCRIPT, {"character_1": "甲"})
    dangling = []
    for node_id, node in graph.items():
        for key, value in (node.get("inputs") or {}).items():
            if isinstance(value, list) and len(value) == 2 \
                    and isinstance(value[0], str) and value[0] not in graph:
                dangling.append((node_id, key, value))
    assert dangling == [], dangling


def test_legacy_preset_output_follows_the_new_plan_node(plugin_root):
    preset = workflow._preset()
    old_plan = next(key for key, node in preset.items()
                    if node["class_type"] == "MieH3ScriptToPlan")
    preset["50"] = {"class_type": "ShowAndSaveAnything|Mie",
                    "inputs": {"anything": [old_plan, 0]}}
    graph = workflow.build("测试剧本", SCRIPT, {"character_1": "甲"}, workflow=preset)
    assert graph["50"]["inputs"]["anything"] == ["901", 0]


def json_copy(value):
    import json
    return json.loads(json.dumps(value))


# --------------------------------------------------------------------------- #
# the LLM platforms
# --------------------------------------------------------------------------- #

def test_every_platform_is_listed(plugin_root):
    rows = llm.list_platforms()
    assert len(rows) >= 20
    keys = {row["key"] for row in rows}
    assert {"minimax", "siliconflow", "openai", "anthropic", "ollama"} <= keys
    for row in rows:
        assert "name" in row and "connector" in row
        assert row["has_key"] is False, "a fresh install has no keys"


def test_a_key_is_written_to_the_plugins_file(plugin_root):
    llm.set_key("minimax", "sk-test-123")
    raw = (plugin_root / "mie_llm_keys.json").read_text(encoding="utf-8")
    assert "sk-test-123" in raw
    assert llm.read_keys()["minimax"] == "sk-test-123"
    row = next(r for r in llm.list_platforms() if r["key"] == "minimax")
    assert row["has_key"] is True
    assert "sk-test-123" not in row["key_masked"], "the key must not be shown whole"


def test_the_model_and_the_current_platform_are_stored(plugin_root):
    llm.set_model("minimax", "MiniMax-M3")
    llm.set_current("minimax")
    assert llm.model_for("minimax") == "MiniMax-M3"
    assert llm.current_platform() == "minimax"
    row = next(r for r in llm.list_platforms() if r["key"] == "minimax")
    assert row["model"] == "MiniMax-M3"
    assert row["current"] is True


def test_a_platform_falls_back_to_its_own_default_model(plugin_root):
    row = next(r for r in llm.list_platforms() if r["key"] == "kimi")
    assert llm.model_for("kimi") == row["default_model"]


def test_a_token_is_masked(plugin_root):
    assert llm.mask("") == ""
    assert llm.mask("short") == "*****"
    masked = llm.mask("abcdefghijklmnop")
    assert masked.startswith("abcdef") and masked.endswith("(16)")


def test_default_render_has_no_mienodes_requirement(plugin_root):
    graph = workflow.build("测试剧本", SCRIPT, {"character_1": "甲"}, scene_asset="客厅")
    assert graph["910"]["class_type"] == "MieH3LoadAsset"
    assert graph["908"]["class_type"] == "MieH3LoadAsset"
    assert graph["902"]["class_type"] == "MieH3AssetToSlots"
    assert not any(node["class_type"].endswith("|Mie") for node in graph.values())


def test_workbench_readiness_checks_missing_node_and_model_options(monkeypatch):
    from webapp.services import comfy, models

    graph = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3.safetensors"}},
             "2": {"class_type": "ModelAttentionBackend", "inputs": {"attention": "pytorch attention"}}}
    registry = {"UNETLoader": {"input": {"required": {"unet_name": [["other.safetensors"]]}}}}
    monkeypatch.setattr(comfy, "object_info", lambda: registry)
    failed = models.readiness(graph)
    assert not failed["ok"]
    assert any("ModelAttentionBackend" in error for error in failed["errors"])
    assert any("h3.safetensors" in error for error in failed["errors"])
    registry["UNETLoader"]["input"]["required"]["unet_name"][0].append("h3.safetensors")
    registry["ModelAttentionBackend"] = {"input": {"required": {
        "attention": ["COMBO", {"options": ["pytorch attention"]}]}}}
    assert models.readiness(graph) == {"ok": True, "errors": []}


def test_render_preflight_names_missing_nodes_without_submitting(monkeypatch):
    from webapp.services import comfy

    def request(url):
        assert url.endswith("/object_info")
        return {"ExistingNode": {}}

    monkeypatch.setattr(comfy, "_json", request)
    with pytest.raises(comfy.ComfyUnavailable, match="MissingNode"):
        comfy.submit({"1": {"class_type": "MissingNode"}})
