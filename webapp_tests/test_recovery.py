"""Regression checks for version-bound editing and delivery."""
import json
from pathlib import Path

import pytest

from webapp.services import library, runner, versions, script_application as application


def board():
    path = Path(__file__).parents[1] / "webapp/examples/red_bean.application.json"
    data = json.loads(path.read_text(encoding="utf-8"))["script"]
    data["name"] = "sample"
    return data


def change(data):
    event = data["shots"][0]["events"][0]
    new = "低下头，盯着脚尖。"
    data["source_script"] = data["source_script"].replace(event["text"], new)
    event["text"] = new


def test_old_tab_cannot_overwrite_or_confirm(client):
    data = board()
    saved = library.save_storyboard(data)
    revision = saved["revision"]
    change(data)
    library.save_storyboard(data)
    stale = dict(expected_revision=revision)
    assert client.post("/api/scripts", json=dict(stale, json=board())).status_code == 409
    assert client.post("/api/scripts/sample/confirm_execution", json=stale).status_code == 409
    assert client.post("/api/scripts/sample/confirm_execution").status_code == 409
    assert library.get_storyboard("sample")["json"]["shots"][0]["events"][0]["text"].startswith("低下头")


@pytest.mark.parametrize("confirmed", [True, False])
def test_stale_execution_never_confirmed(client, confirmed):
    data = board()
    library.save_storyboard(data)
    if confirmed:
        library.confirm_execution("sample", library.get_storyboard("sample")["json"])
    change(data)
    library.save_storyboard(data)
    d = application.application("sample", "demo")
    with pytest.raises(ValueError, match="动作"):
        application.application("sample", "demo", dict(action="confirm", board_hash=d["board_hash"],
                                revision=d["revision"], expected_input_hash=d["input_hash"]))
    assert not d["confirmed"]
    assert "event_001" in str(d["execution_changes"])


def test_repair_interrupted_index_on_read_and_retry(client, monkeypatch):
    data = board()
    library.save_storyboard(data)
    change(data)
    write = versions._write_json

    def fail_index(path, obj):
        if path == versions.index_path("sample"):
            raise OSError("fault")
        write(path, obj)

    with monkeypatch.context() as m:
        m.setattr(versions, "_write_json", fail_index)
        with pytest.raises(OSError):
            library.save_storyboard(data)
    assert versions.list_versions("sample")["current"] == 2
    assert library.save_storyboard(data)["content_version"] == 2
    assert versions.count_versions("sample") == 2


def test_history_race_recovers_original_audio_take(monkeypatch):
    record = dict(job_id="sample", status="running", params=dict(backend="segment-v1", quality="preview"))
    results = iter([{}, {"status": {"status_str": "success"}, "outputs": {"53": {"text": ["take"]}}}])
    monkeypatch.setattr(runner.comfy, "history", lambda _: next(results))
    runner._apply_status(record, (set(), set()))
    assert record["status"] == "success"
    assert record["params"]["first_take"] == "take"


@pytest.mark.parametrize("field", ["setting", "roles", "execution"])
def test_changed_mirror_inputs_block_until_explicit_review(client, field, monkeypatch):
    from webapp.services import application_render
    data = board()
    library.save_storyboard(data)
    if field == "setting":
        data["setting"] = "门口"
    elif field == "roles":
        data["roles"][0]["position"] = "left"
    else:
        data["execution"]["look"] = "A blue watercolor painting."
    saved = library.save_storyboard(data)
    assert saved["execution_changes"]
    monkeypatch.setattr(application_render.comfy, "object_info", lambda: pytest.fail("contacted ComfyUI"))
    with pytest.raises(application.Conflict):
        application_render.submit("sample", "demo", {})
    assert client.post("/api/scripts/sample/confirm_execution",
                       json={"expected_revision": saved["revision"]}).status_code == 200
    d = application.application("sample", "demo")
    assert not d["execution_changes"]
    confirmed = application.application("sample", "demo", dict(action="confirm", board_hash=d["board_hash"],
                                        revision=d["revision"], expected_input_hash=d["input_hash"]))
    assert confirmed["confirmed"]


def test_timing_and_title_do_not_require_translation(client):
    data = board()
    library.save_storyboard(data)
    data["shots"][0]["duration_seconds"] += .5
    data["target_duration_seconds"] += .5
    assert not library.save_storyboard(data)["execution_changes"]
    data["name"] = "new-title"
    assert not library.save_storyboard(data)["execution_changes"]


def test_interruption_before_live_write_does_not_commit_snapshot(client, monkeypatch):
    data = board()
    library.save_storyboard(data)
    change(data)
    def fail(*args, **kwargs):
        raise OSError("fault")
    with monkeypatch.context() as m:
        m.setattr(versions._script_asset, "save_storyboard", fail)
        with pytest.raises(OSError):
            library.save_storyboard(data)
    assert versions.list_versions("sample")["current"] == 1
    assert versions.count_versions("sample") == 1
    assert library.save_storyboard(data)["content_version"] == 3


@pytest.mark.parametrize("code,output", [
    (2, ""), (0, ""), (0, "PASS a"), (1, "PASS a\nSUMMARY: 1 passed; 0 failed"),
    (0, "FAIL a\nSUMMARY: 0 passed; 1 failed"),
    (0, "PASS b\nSUMMARY: 1 passed; 0 failed"),
    (0, "PASS a\nPASS a\nSUMMARY: 2 passed; 0 failed"),
])
def test_gate_rejects_incomplete_results(code, output):
    from types import SimpleNamespace
    from tools.ci_gate import validate_run
    with pytest.raises(RuntimeError):
        validate_run(SimpleNamespace(returncode=code, stdout=output), {"a"})


def test_decode_budget_counts_actual_video_runs_and_lead_in():
    from tela_production.timeline import decode_budget
    def shot(context=0, mode="video_only", blend=0):
        return dict(length=141, context_length=context, continuation_mode=mode, video_blend_frames=blend)
    shots = [shot(), shot(22), shot(39, "audio_only"), shot(39, "audio_video"), shot(22, blend=5)]
    assert decode_budget(shots) == {"largest_run_frames": 260, "run_count": 3}
    assert decode_budget(shots[2:])["largest_run_frames"] == 243
