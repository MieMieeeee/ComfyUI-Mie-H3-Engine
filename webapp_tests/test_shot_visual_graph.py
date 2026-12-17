import copy
from io import BytesIO

from conftest import PNG_1x1
from test_library import SCRIPT
from webapp.services import library, runner, shot_visual_graph, shot_visuals, workflow


def test_current_shot_selects_its_own_composition_and_delivered_ends():
    graph = workflow.preset()
    sampler = graph["47"]["inputs"]
    old_audio = {k: v for k, v in sampler.items() if k.startswith("ref_audios.")}
    old_pictures = {k: v for k, v in sampler.items() if k.startswith("ref_images.")}
    choices = {"outro": {"composition": "layout.png", "first_frame": "opening.png",
                         "last_frame": "closing.png"}}
    shot_visual_graph.apply(graph, ["intro", "outro"], choices)

    def inputs(link):
        return graph[link[0]]["inputs"]

    switch = inputs(graph["24"]["inputs"]["conditioning"])
    assert switch["on_false"] == ["47", 0]
    assert inputs(switch["switch"]) == {"expression": "a == 2", "values.a": ["15", 1]}
    chosen = inputs(switch["on_true"])
    assert all(chosen[k] == v for k, v in {**old_pictures, **old_audio}.items())
    assert inputs(chosen["ref_images.ref_image_" + str(len(old_pictures))])["image"] == "layout.png"
    assert inputs(chosen["prompt"])["string_b"] == sampler["prompt"]
    guide_switch = inputs(graph["16"]["inputs"]["conditioning"])
    assert guide_switch["on_false"] == ["24", 0]
    last = inputs(guide_switch["on_true"])
    first = inputs(last["positive"])
    assert last["frame_idx"] == -1 and first["frame_idx"] == ["24", 1]
    assert first["positive"] == ["24", 0]
    assert first["latent"] == last["latent"] == ["24", 3]
    assert inputs(last["image"])["image"] == "closing.png"
    assert inputs(first["image"])["image"] == "opening.png"


def test_optional_images_leave_other_inputs_and_unselected_graph_unchanged():
    graph = workflow.preset()
    old = copy.deepcopy(graph)
    shot_visual_graph.apply(graph, ["solo"], {})
    assert graph == old
    shot_visual_graph.apply(graph, ["solo"], {"solo": {"last_frame": "out.png"}})
    assert graph["24"] == old["24"] and graph["47"] == old["47"]
    selected = graph["16"]["inputs"]["conditioning"][0]
    assert graph[selected]["class_type"] == "MiniMaxH3AddGuide"
    assert graph[selected]["inputs"]["frame_idx"] == -1


def test_preview_submit_and_resume_use_the_same_visual_choices(client, monkeypatch):
    monkeypatch.setattr(library, "get_storyboard", lambda name: {
        "json": SCRIPT, "preview": {}, "requirements": {}})
    ref = shot_visuals.import_image(BytesIO(PNG_1x1))
    chosen = {shot_visuals.shot_ids(SCRIPT)[0]: {"last_frame": ref}}
    sent = []
    def enqueue(graph, client_id):
        sent.append(graph)
        return {"prompt_id": f"visual-{len(sent)}", "number": len(sent)}
    monkeypatch.setattr(runner.comfy, "submit", enqueue)
    data = {"script": "测试", "role_assets": {}, "shot_visuals": chosen,
            "shot_visuals_board_hash": shot_visuals.board_hash(SCRIPT)}
    stale = client.post("/api/render/submit", json=dict(data, shot_visuals_board_hash="old"))
    assert stale.status_code == 400 and not sent
    preview = client.post("/api/scripts/测试/plan", json=data).get_json()
    assert preview["shot_visuals"] == chosen
    job = client.post("/api/render/submit", json=data).get_json()
    assert job["params"]["shot_visuals"] == chosen
    runner._jobs[job["job_id"]]["status"] = "error"
    continued = client.post("/api/render/submit", json=dict(data, shot_visuals={},
                            continue_run=True, continue_from=job["job_id"])).get_json()
    assert continued["params"]["shot_visuals"] == chosen
    for graph in sent:
        assert any(n["class_type"] == "MiniMaxH3AddGuide" for n in graph.values())
