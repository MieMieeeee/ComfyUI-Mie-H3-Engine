"""The task list: what it says, and what survives a restart.

A render that fails must not sit in the list as "running" forever - the
page used to snapshot the list at submit time and never look again, so
a job that died half a second later kept claiming to be alive.
"""

from __future__ import annotations

import json

import pytest

from webapp import config
from webapp.services import runner


@pytest.fixture()
def clean_jobs(plugin_root):
    """The job table is module-level; every test starts empty.

    ``plugin_root`` is what redirects JOBS_FILE into the temp dir -
    without it a test would write into the user's real job log.
    """
    runner._jobs.clear()
    yield
    runner._jobs.clear()


def _record(job_id="job-1", **extra):
    record = {
        "job_id": job_id, "number": 1, "script": "股神",
        "run_name": "sb_web_001e24bb", "role_assets": {},
        "submitted_at": 1.0, "status": "queued", "error": "", "nodes": 34,
    }
    record.update(extra)
    return record


def test_a_job_comfyui_has_forgotten_is_not_running(clean_jobs, monkeypatch):
    """No history entry and not in the queue: the prompt is gone."""
    runner._jobs["job-1"] = _record()
    monkeypatch.setattr(runner.comfy, "history", lambda pid: {})
    monkeypatch.setattr(runner.comfy, "queue_ids", lambda: (set(), set()))
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])

    job = runner.job("job-1")
    assert job["status"] != "interrupted" and job["missing_since"]
    runner._jobs["job-1"]["missing_since"] -= 11
    job = runner.job("job-1")
    assert job["status"] == "interrupted"
    assert job["error"], "a dead job must say why"


def test_a_job_still_in_the_queue_is_running(clean_jobs, monkeypatch):
    runner._jobs["job-1"] = _record()
    monkeypatch.setattr(runner.comfy, "history", lambda pid: {})
    monkeypatch.setattr(runner.comfy, "queue_ids", lambda: ({"job-1"}, set()))
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])

    assert runner.job("job-1")["status"] == "running"


def test_a_job_waiting_in_the_queue_is_not_running(clean_jobs, monkeypatch):
    """ComfyUI's pending queue is not the running one: a job that is
    waiting must say so instead of claiming to be rendering."""
    runner._jobs["job-1"] = _record()
    monkeypatch.setattr(runner.comfy, "history", lambda pid: {})
    monkeypatch.setattr(runner.comfy, "queue_ids", lambda: (set(), {"job-1"}))
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])

    assert runner.job("job-1")["status"] == "queued"


def test_a_failed_run_reports_the_error_comfyui_gave(clean_jobs, monkeypatch):
    runner._jobs["job-1"] = _record()
    monkeypatch.setattr(runner.comfy, "history", lambda pid: {
        "status": {"status_str": "error", "messages": [
            ["execution_error", {"exception_message": "H3 run_name must be ..."}]]},
        "outputs": {},
    })
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])

    job = runner.job("job-1")
    assert job["status"] == "error"
    assert "run_name" in job["error"]


def test_an_interrupted_run_is_not_reported_as_an_error(clean_jobs, monkeypatch):
    """ComfyUI files an interrupted run as status_str "error" with no
    exception - it was stopped, not broken. Reporting it as a failure
    with an empty reason is wrong in both halves."""
    runner._jobs["job-1"] = _record()
    monkeypatch.setattr(runner.comfy, "history", lambda pid: {
        "status": {"status_str": "error", "completed": False, "messages": [
            ["execution_start", {"prompt_id": "job-1"}],
            ["execution_interrupted", {"node_id": "13"}]]},
        "outputs": {},
    })
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])

    job = runner.job("job-1")
    assert job["status"] == "interrupted"
    assert "中断" in job["error"]
    assert job["error"].strip(), "an interrupted run still has to say why"


def test_a_failure_without_a_reason_still_says_something(clean_jobs, monkeypatch):
    """An error with no message is still an error - but the list must not
    show a blank reason."""
    runner._jobs["job-1"] = _record()
    monkeypatch.setattr(runner.comfy, "history", lambda pid: {
        "status": {"status_str": "error", "messages": []}, "outputs": {},
    })
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])

    job = runner.job("job-1")
    assert job["status"] == "error"
    assert job["error"].strip()


def test_the_jobs_survive_a_restart(clean_jobs, plugin_root):
    """A failed render must not vanish when the web app restarts."""
    runner._jobs["job-1"] = _record(status="error", error="提交后立刻失败")
    runner._save_jobs()

    runner._jobs.clear()          # what a restart does to the memory
    restored = runner._load_jobs()
    assert "job-1" in restored
    assert restored["job-1"]["status"] == "error"
    assert restored["job-1"]["error"] == "提交后立刻失败"


def test_the_saved_jobs_are_readable_json(clean_jobs, plugin_root):
    runner._jobs["job-1"] = _record()
    runner._save_jobs()
    data = json.loads(config.JOBS_FILE.read_text(encoding="utf-8"))
    assert data["jobs"][0]["run_name"] == "sb_web_001e24bb"
    # The heavy fields are re-read from ComfyUI; they are not stored.
    assert "artifacts" not in data["jobs"][0]


def test_clips_without_a_final_video_are_not_called_running(plugin_root, tmp_path,
                                                             monkeypatch):
    """A folder with segments but no final video was interrupted. Files on
    disk prove there were results, not that something is executing."""
    from webapp.services import comfy
    chains = tmp_path / "output" / "h3_chains" / "sb_old"
    (chains / "segments").mkdir(parents=True)
    (chains / "segments" / "clip_01.mp4").write_bytes(b"x")
    monkeypatch.setattr(comfy.config, "COMFYUI_ROOT", tmp_path)
    runs = comfy.recent_runs()
    assert runs and runs[0]["status"] == "partial"
    assert runs[0]["status"] != "running"


def test_a_second_run_of_the_same_name_is_refused(clean_jobs, plugin_root):
    """Two runs with one name write one folder, and the second one
    overwrites the first one's segments while it is still running."""
    runner._jobs["job-1"] = _record(status="running")
    with pytest.raises(ValueError) as caught:
        runner._refuse_a_duplicate("sb_web_001e24bb", "股神")
    assert "已经在跑" in str(caught.value)
    # A finished run does not block a new one.
    runner._jobs["job-1"] = _record(status="success")
    runner._refuse_a_duplicate("sb_web_001e24bb", "股神")


def test_the_page_shows_a_dead_job_as_an_error(clean_jobs, client, monkeypatch):
    runner._jobs["job-1"] = _record()
    monkeypatch.setattr(runner.comfy, "history", lambda pid: {})
    monkeypatch.setattr(runner.comfy, "queue_ids", lambda: (set(), set()))
    monkeypatch.setattr(runner.comfy, "recent_runs", lambda limit=20: [])
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])

    runner._jobs["job-1"]["missing_since"] = 1
    payload = client.get("/api/render/jobs").get_json()
    job = next(j for j in payload["items"] if j["job_id"] == "job-1")
    assert job["status"] == "interrupted"


def test_late_history_recovers_take_after_restart(clean_jobs, monkeypatch):
    runner._jobs["job-1"] = _record(status="interrupted", missing_since=1,
                                   params=dict(backend="segment-v1", quality="preview"))
    runner._save_jobs()
    runner._jobs.clear()
    runner._restore_jobs()
    monkeypatch.setattr(runner.comfy, "collect_artifacts", lambda *args: [])
    monkeypatch.setattr(runner.comfy, "history", lambda _: {
        "status": {"status_str": "success"}, "outputs": {"53": {"text": ["take-id"]}}})
    job = runner.job("job-1")
    assert job["status"] == "success" and not job.get("missing_since")
    assert runner._load_jobs()["job-1"]["params"]["first_take"] == "take-id"


def test_segment_delivery_follows_the_prompt_across_restart(clean_jobs, monkeypatch):
    folder = "h3_chains/sb_web_1225_v1/final/"
    files = [dict(relpath=folder + name, role="deliverable", kind="video", name=name)
             for name in ("preview_00001_.mp4", "preview_00002_.mp4")]
    monkeypatch.setattr(runner.comfy, "collect_artifacts", lambda *args: list(files))
    output = {"filename": files[1]["name"], "subfolder": folder[:-1].replace("/", "\\"), "type": "output"}
    entry = {"status": {"status_str": "success", "completed": True},
             "outputs": {"91": {"images": [output]}}}
    monkeypatch.setattr(runner.comfy, "history", lambda job_id: entry)
    rec = _record(run_name="sb_web_1225_v1", params={"backend": "segment-v1", "quality": "preview"})
    runner._remember(rec)
    assert runner.job(rec["job_id"])["deliverable"] == files[1]
    runner._jobs.clear()
    runner._jobs.update(runner._load_jobs())
    monkeypatch.setattr(runner.comfy, "history", lambda job_id: pytest.fail("read cached output"))
    assert runner.job(rec["job_id"])["deliverable"] == files[1]
    files.pop()
    assert runner.job(rec["job_id"])["deliverable"] is None


def test_legacy_segment_collision_requires_exact_history(clean_jobs, monkeypatch):
    folder = "h3_chains/sb_web_1225_v1/final"
    films = [dict(relpath=f"{folder}/{name}.mp4", role="deliverable", kind="video")
             for name in ("preview_00001_", "preview_00002_")]
    rec = _record(run_name="sb_web_1225_v1", status="success", params={"backend": "segment-v1"})
    runner._remember(rec)
    monkeypatch.setattr(runner.comfy, "collect_artifacts", lambda *args: list(films))
    monkeypatch.setattr(runner.comfy, "history", lambda job_id: {})
    assert runner.job(rec["job_id"])["deliverable"] is None
    output = {"type": "output", "filename": "preview_00002_.mp4", "subfolder": folder}
    monkeypatch.setattr(runner.comfy, "history", lambda job_id: {"outputs": {"91": {"images": [output]}}})
    assert runner.job(rec["job_id"])["deliverable"] == films[1]
    assert runner._load_jobs()[rec["job_id"]]["video_output"] == films[1]["relpath"]


def test_exact_script_history_filters_before_paging_and_plan_search(client, monkeypatch):
    script = "鱼 & 海 + #1"
    records = [
        _record("other", script=script + "续", status="running", submitted_at=3, run_name="other"),
        _record("standard", script=script, status="success", submitted_at=2, run_name="standard",
                params=dict(backend="segment-v1", application_title="深海版", quality="standard")),
        _record("preview", script=script, status="success", submitted_at=1, run_name="preview",
                params=dict(backend="segment-v1", application_title="方案 1", quality="preview")),
    ]
    monkeypatch.setattr(runner, "all_records", lambda *, include_disk: records)
    monkeypatch.setattr(runner.comfy, "scan_output", lambda: [])
    monkeypatch.setattr(runner.comfy, "run_manifest", lambda _: {})

    def history(**query):
        return client.get("/api/render/jobs", query_string=dict(
            source="tasks", script=script, per_page=1, **query)).get_json()

    first = history(grouped=1)
    assert (first["total"], first["attempts"], first["pages"], first["active"]) == (2, 2, 2, 1)
    assert first["groups"][0]["job_id"] == "standard"
    assert history(grouped=1, page=2)["groups"][0]["job_id"] == "preview"
    assert history(page=2)["items"][0]["job_id"] == "preview"
    assert history(grouped=1, q="方案 1")["groups"][0]["job_id"] == "preview"
    assert history(grouped=1, status="running")["total"] == 0


def test_group_film_tracks_the_delivering_job_instead_of_latest_attempt(clean_jobs, monkeypatch):
    folder = "h3_chains/shared/final/"
    files = [dict(relpath=folder + name, name=name, size=1, role="deliverable", kind="video",
                  parts=("shared", "final", name)) for name in ("preview.mp4", "standard.mp4")]
    monkeypatch.setattr(runner.comfy, "scan_output", lambda: files)
    monkeypatch.setattr(runner.comfy, "run_manifest", lambda _: {})
    params = dict(backend="segment-v1", application_title="方案 1")
    records = [
        _record("preview", run_name="shared", status="success", submitted_at=1,
                video_output=files[0]["relpath"], params=dict(params, quality="preview")),
        _record("standard", run_name="shared", status="success", submitted_at=2,
                video_output=files[1]["relpath"], params=dict(params, quality="standard")),
        _record("retry", run_name="shared", status="error", submitted_at=3,
                video_output=files[0]["relpath"], params=params),
    ]
    group = runner._jobs_grouped(records, 1, 10, 0, "")["groups"][0]
    assert group["job_id"] == "retry" and group["film_job_id"] == "standard"
    assert group["film"] == files[1]["relpath"]
    failed, standard, preview = group["attempts"]
    assert failed["deliverable"] is None
    assert standard["deliverable"]["relpath"] == files[1]["relpath"]
    assert preview["deliverable"]["relpath"] == files[0]["relpath"]


def test_filtered_out_sibling_can_own_the_only_remaining_film(clean_jobs, monkeypatch):
    folder = "h3_chains/shared/final/"
    file = dict(relpath=folder + "one.mp4", name="one.mp4", size=1, role="deliverable",
                kind="video", parts=("shared", "final", "one.mp4"))
    params = dict(backend="segment-v1", application_title="方案 1")
    records = [
        _record("a", run_name="shared", script="海", status="success", params=params),
        _record("b", run_name="shared", script="海边", status="success", params=params,
                video_output=file["relpath"]),
    ]
    for record in records:
        runner._remember(record)
    monkeypatch.setattr(runner, "all_records", lambda: records)
    monkeypatch.setattr(runner.comfy, "scan_output", lambda: [file])
    monkeypatch.setattr(runner.comfy, "run_manifest", lambda _: {})
    monkeypatch.setattr(runner.comfy, "history", lambda _: pytest.fail("list queried ComfyUI"))
    assert runner.jobs(script="海", grouped=True)["groups"][0]["film"] == ""
    assert runner.jobs(script="海")["items"][0]["deliverable"] is None
    assert runner.jobs(script="海边", grouped=True)["groups"][0]["film"] == file["relpath"]
    monkeypatch.setattr(runner.comfy, "history", lambda _: {})
    assert runner.job("a", index=[file])["deliverable"] is None
