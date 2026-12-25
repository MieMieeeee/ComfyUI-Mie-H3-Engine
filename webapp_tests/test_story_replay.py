"""Isolation, record completeness and deterministic replay of the authoring path."""
import json
import sqlite3
from contextlib import closing

import pytest

from webapp.services import autodraft
from tools import story_replay as playback

SESSION = "ab12"*8


@pytest.mark.parametrize("case", sorted(p.name for p in playback.CASE_DIR.glob("*.json")))
def test_private_regression(plugin_root, case):
    """Only explicitly captured cases on this machine. No live database or network."""
    playback.check_case(playback.CASE_DIR / case)


def test_local_and_shared_recording_paths_are_read_only():
    from pathlib import PureWindowsPath
    from tools.story_replay import _readonly_uri
    assert _readonly_uri(PureWindowsPath("//server/share/draft #1.db")) == "file:////server/share/draft%20%231.db?mode=ro"
    assert _readonly_uri(PureWindowsPath("C:/draft.db")) == "file:///C:/draft.db?mode=ro"


def records(tmp_path):
    with closing(sqlite3.connect(tmp_path / "story-replay.sqlite3")) as db:
        return [json.loads(row[0]) for row in db.execute("select payload from replay order by id")]


def test_replay_does_not_require_a_live_model(client, monkeypatch, tmp_path, caplog):
    from tools import story_replay as replay
    from webapp.services import material

    text = "客人：还有座位吗？"
    cue = dict(speaker="客人", text="还有座位吗？")
    raw = dict(lines=[cue], directives=[], question="")
    turn = dict(role="user", content=text, reading=material.merge(raw, [text]), api_key="private-api-key")
    place = dict(name="店内", en="Shop", blocking={"客人":"门口"})
    replies = iter([None, dict(roles=[dict(name="客人")], setting="店内", scenes=[place]),
                    dict(changes=[]), dict(events=[dict(actor="客人", type="dialogue", text=cue["text"])]),
                    dict(issue="")])

    class Model:
        def invoke(self, *args, **kwargs):
            return json.dumps(next(replies))

    monkeypatch.setattr(autodraft, "_connector", Model)
    r = client.post("/api/scripts/chat", json=dict(replay_id=SESSION, mode="synopsis", messages=[turn],
                    api_key="private-api-key"), headers={"Authorization":"Bearer private-api-key"})
    assert r.status_code == 200, r.json
    entry, = records(tmp_path)
    assert entry["result"]["outline"] == r.json["outline"]
    assert entry["request"]["messages"][-1]["content"] == text
    assert entry["answers"][0] == {"stage":"cast", "attempt":1, "data":None}
    assert any("回复格式无效" in line for line in replay.timeline(entry))
    assert [step["stage"] for step in entry["answers"]].count("events") == 2
    assert any(step["event"] == "retry" for step in entry["steps"])
    assert "private-api-key" not in str(entry)
    assert text not in caplog.text
    monkeypatch.setattr(autodraft, "_connector", lambda: pytest.fail("real connector"))
    assert replay.verify(entry)
    monkeypatch.setattr(replay, "CASE_DIR", tmp_path / "private")
    path = replay.freeze("draft-01", [entry])
    assert path.is_file()
    case = path.read_text(encoding="utf-8")
    assert SESSION not in case and "private-api-key" not in case
    assert entry["trace"] not in case and "steps" not in json.loads(case)["cases"][0]
    replay.check_case(path)
    with pytest.raises(FileExistsError):
        replay.freeze("draft-01", [entry])
    with pytest.raises(ValueError):
        replay.freeze("../other", [entry])
    entry["result"]["outline"]["events"][0]["text"] = "错稿"
    assert not replay.verify(entry)
    with pytest.raises(ValueError, match="第 1 步"):
        replay.freeze("incorrect", [entry])
    assert not (path.parent / "incorrect.json").exists()


def test_counter_does_not_start_hidden_audit_or_rewrite(client, monkeypatch, tmp_path):
    from webapp.services import material

    issue = ("事件8已写“转头直视大姐”，事件9又写“回头质问”，形成重复回头且朝向不一致；"
             "可将事件8改为转身后停住，事件9直接对大姐说。事件10、11补演了原文未明确发生的心理结论和“得逞”。")
    cue = dict(speaker="顾客", text="听见没有还有这么多急什么")
    text = "顾客：" + cue["text"]
    turn = dict(role="user", content=text, reading=material.merge(dict(lines=[cue], directives=[], question=""), [text]))
    place = dict(name="餐厅点餐区", en="Restaurant counter", blocking={"顾客":"柜台前"})
    draft = dict(events=[dict(actor="顾客", type="action", text="转头直视大姐"),
                         dict(actor="顾客", type="dialogue", text=cue["text"])])
    replies = iter([dict(roles=[dict(name="顾客")], setting=place["name"], scenes=[place]),
                    draft, dict(issue=issue), draft, dict(issue=issue)])

    class Model:
        def invoke(self, *args, **kwargs):
            return json.dumps(next(replies))

    monkeypatch.setattr(autodraft, "_connector", Model)
    result = client.post("/api/scripts/chat", json=dict(replay_id=SESSION, mode="synopsis", messages=[turn]))
    assert result.status_code == 200, result.json
    assert result.json["outline"]["events"] == draft["events"]
    entry, = records(tmp_path)
    assert [a["stage"] for a in entry["answers"]] == ["cast","events"]
    assert next(replies) == dict(issue=issue)
    assert playback.verify(entry)
    assert "事件8" not in str(result.json)


def test_missing_counter_actor_gets_neutral_opening_without_reroll(client, monkeypatch, tmp_path):
    from webapp.services import material
    text = "大姐窜到我前面。服务员：九十五个。我转头对大姐说：听见没有还有这么多急什么"
    cues = [dict(speaker="服务员", text="九十五个"), dict(speaker="叙述者", text="听见没有还有这么多急什么")]
    turn = dict(role="user", content=text, reading=material.merge(dict(lines=cues, directives=[], question=""), [text]))
    place = dict(name="餐厅点餐区", en="Restaurant counter", blocking={"叙述者":"柜台前，服务员在柜台里"})
    opening = {"叙述者":"柜台前", "服务员":"柜台后"}
    cast = dict(roles=[dict(name=n, presence="on_screen") for n in ["叙述者","大姐","服务员"]],
                setting=place["name"], scenes=[place])
    events = [dict(actor="大姐", type="action", text="窜到叙述者前面"),
              dict(actor="服务员", type="dialogue", text=cues[0]["text"]),
              dict(actor="叙述者", type="action", text="转头直视大姐"),
              dict(actor="叙述者", type="dialogue", text=cues[1]["text"])]
    fixed = events[:2] + [dict(events[2], text="转过身看向大姐后停住"), events[3]]
    replies = iter([cast, dict(events=events), dict(positions={place["name"]:dict(blocking=opening)}),
                    dict(issue="重复回头"), dict(events=fixed), dict(issue="")])

    class Model:
        def invoke(self, *args, **kwargs):
            return json.dumps(next(replies))

    monkeypatch.setattr(autodraft, "_connector", Model)
    result = client.post("/api/scripts/chat", json=dict(replay_id=SESSION, mode="synopsis", messages=[turn]))
    assert result.status_code == 200, result.json
    outline = result.json["outline"]
    assert outline["scenes"][0]["blocking"] == {**place["blocking"],"服务员":"开场在场"}
    assert outline["events"][0]["type"] == "enter"
    assert outline["events"][2] == events[2]
    entry, = records(tmp_path)
    assert [a["stage"] for a in entry["answers"]] == ["cast","events"]
    assert playback.verify(entry)


@pytest.mark.parametrize("audit", ["not valid", TimeoutError(), {"issue": "请修正人物"}])
def test_optional_audit_cannot_discard_a_valid_draft_or_approve_an_unchecked_rewrite(client, monkeypatch, audit):
    from webapp.services import material
    text = "旅客：回家了。"
    cue = dict(speaker="旅客", text="回家了。")
    turn = dict(role="user", content=text, reading=material.merge(dict(lines=[cue], directives=[], question=""), [text]))
    place = dict(name="车站", en="Station", blocking={"旅客":"站台上"})
    line = dict(actor="旅客", type="dialogue", text=cue["text"])
    cast = dict(roles=[dict(name="旅客")], setting=place["name"], scenes=[place])
    replies = [cast, dict(events=[line]), audit]
    if isinstance(audit, dict):
        replies.extend([dict(events=[dict(actor="旅客",type="action",text="抬头"),line]), "not valid"])

    class Model:
        def invoke(self, *args, **kwargs):
            value = replies.pop(0)
            if isinstance(value, Exception):
                raise value
            return json.dumps(value)

    monkeypatch.setattr(autodraft, "_connector", Model)
    result = client.post("/api/scripts/chat", json=dict(mode="synopsis",messages=[turn]))
    assert result.status_code == 200 and replies[0] is audit
    assert result.json["outline"]["events"] == [line]
    assert "review_warning" not in result.json


def test_malformed_model_output_never_shows_json_or_the_model_text(client, monkeypatch, tmp_path):
    from webapp.services import material
    text = "顾客：红豆派还有几个"
    reading = material.merge(dict(lines=[dict(speaker="顾客", text="红豆派还有几个")], directives=[], question=""), [text])
    class Model:
        def invoke(self, *args, **kwargs):
            return '{"private-output":1,}'

    monkeypatch.setattr(autodraft, "_connector", Model)
    result = client.post("/api/scripts/chat", json=dict(replay_id=SESSION, mode="synopsis",
                         messages=[dict(role="user", content=text, reading=reading)]))
    assert result.status_code == 400 and result.headers["X-Story-Trace"]
    assert "重试" in result.json["error"]
    assert all(t not in result.json["error"] for t in ("JSON", "column", "private-output"))
    entry, = records(tmp_path)
    assert "private-output" not in str(entry)
    assert any(step["detail"].get("json_column") == 21 for step in entry["steps"])


def test_case_only_pairs_rejected_review_with_same_request(tmp_path, monkeypatch):
    from tools import story_replay as replay
    monkeypatch.setattr(replay, "CASE_DIR", tmp_path)
    old = dict(kind="story", request=dict(has_image=False, stage="story", outline={"events":[]}),
               status=200, answers=[dict(data={"checks":[]})], result={"checks":[]})
    new = dict(old, answers=[dict(data={"checks":[{"status":"ok"}]})], result={"checks":[{"status":"ok"}]})
    def verify(entry):
        if entry["answers"] == old["answers"]:
            raise replay.MissingAnswer("需要复核")
        return entry["answers"] in (old["answers"] + new["answers"], new["answers"]) and entry["result"] == new["result"]
    monkeypatch.setattr(replay, "verify", verify)
    with pytest.raises(ValueError):
        replay.freeze("not-reviewed", [old, new])
    with pytest.raises(ValueError):
        replay.freeze("unrelated", [old, dict(new, request=dict(new["request"], outline={}))], retry_at=1)
    with pytest.raises(ValueError):
        replay.freeze("not-rejected", [new, new], retry_at=1)
    path = replay.freeze("fixed", [old, new], retry_at=1)
    replay.check_case(path)
    paired, clean = json.loads(path.read_text(encoding="utf-8"))["cases"]
    assert paired["answers"] == old["answers"] + new["answers"]
    assert clean["answers"] == new["answers"]
    assert paired["result"] == clean["result"] == new["result"]
    assert not (tmp_path / "unrelated.json").exists()


def test_redaction_failure_and_disable(client, monkeypatch, tmp_path, caplog):
    from webapp.services import intake
    def fail(*args, **kwargs):
        raise ValueError("Bearer sensitive-exception")
    monkeypatch.setattr(intake, "storyboard_chat", fail)
    request = dict(mode="synopsis", messages=[dict(role="user", content="改一句台词")],
                   image="data:image/png;base64,privatepic")
    url = "/api/scripts/chat"
    assert client.post(url, json=request).status_code == 400
    assert not (tmp_path / "story-replay.sqlite3").exists()
    request["replay_id"] = SESSION
    assert client.post(url, json=request).status_code == 400
    item, = records(tmp_path)
    assert item["status"] == 400 and item["request"]["has_image"]
    assert "privatepic" not in str(item) and "sensitive-exception" not in str(item)
    assert item["steps"][-1]["event"] == "failed"
    monkeypatch.setenv("MIE_STORY_REPLAY", "0")
    assert client.post(url, json=request).status_code == 400
    assert len(records(tmp_path)) == 1
    assert "改一句台词" not in caplog.text


@pytest.mark.parametrize("mode", ["fantasy", "voiceover", "dialogue"])
def test_edit_one_line_keeps_actor_scene_beats_and_replays(client, tmp_path, mode):
    from tools import story_replay
    from webapp.services import story_outline, material
    text = "我想一想"
    stage = dict(mode=mode, scene="窗边", scene_en="At a window.", resume="回到原位",
                 resume_en="Original position.", performance="看着窗外", performance_en="Character 1 looks out.")
    line = dict(actor="阿宁", type="dialogue", text=text)
    if mode != "dialogue":
        line.update(type="thought", staging=stage)
    intent = material.merge(dict(lines=[dict(speaker="阿宁", text=text, locked=True)]), [text])
    original = story_outline.checked(dict(setting="店里", roles=[dict(name="阿宁")], intent=intent,
        events=[dict(actor="阿宁", type="action", text="停步"), line]))
    choice = dict(actor="阿宁", event=2, source=text, type=line["type"], text="等一下！", mode=mode)
    payload = dict(stage="edit_line", choice=choice, outline=original, replay_id=SESSION)
    r = client.post("/api/scripts/review", json=payload)
    assert r.status_code == 200, r.json
    changed = r.json["outline"]
    assert changed["events"] == [original["events"][0], dict(original["events"][1], text=choice["text"])]
    assert changed["intent"]["lines"] == [dict(intent["lines"][0], text=choice["text"])]
    assert choice["text"] in r.json["evidence"]
    item, = records(tmp_path)
    assert item["request"]["outline"] == original
    assert story_replay.verify(item)
    for field, bad in (("event", 1), ("source", "旧台词"), ("actor", "另一个人"), ("mode", "unknown")):
        resp = client.post("/api/scripts/review", json=dict(payload, choice=dict(choice, **{field:bad})))
        assert resp.status_code == 400


def test_keep_and_revoke_replay_without_a_provider(client, tmp_path):
    from tools import story_replay
    from test_author_review import counter_story
    choice = dict(event=1, location="第 1 幕第 1 条", status="issue", evidence="正在点餐",
                  note="顾客在排队，未明确点餐。", fix="顾客伸手点餐。")
    def decide(outline, choice):
        response = client.post("/api/scripts/review", json=dict(
            replay_id=SESSION, stage="keep_review", outline=outline, choice=choice))
        assert response.status_code == 200
        return response.json
    kept = decide(counter_story(), choice)
    restored = decide(kept["outline"], {"undo":kept["decision"]})
    assert "kept_reviews" not in restored["outline"]["intent"]
    steps = records(tmp_path)
    assert len(steps) == 2
    assert all(not step["answers"] and story_replay.verify(step) for step in steps)


def test_ui_events_are_bounded_and_private(client, tmp_path, monkeypatch):
    from webapp.services import story_replay
    monkeypatch.setattr(story_replay, "KEEP", 2)
    url = "/api/scripts/story-action"
    record = dict(replay_id=SESSION, version=1, text="未提交的草稿")
    assert client.post(url, json=dict(record, action=[])).status_code == 400
    for action in ("undo", "speech_unchanged", "speech_written"):
        assert client.post(url, json=dict(record, action=action)).status_code == 204
    items = records(tmp_path)
    assert [i["action"] for i in items] == ["speech_unchanged", "speech_written"]
    assert "未提交的草稿" not in str(items)
    assert client.get(url).status_code in (404, 405)


def test_quoted_revision_replays_without_recasting_or_adding_a_speaker(client, monkeypatch, tmp_path):
    from tools import story_replay
    from webapp.services import material
    old, new = "全部买走", "我就全包了！"
    stage = dict(mode="fantasy", scene="想象中", scene_en="An imagined room.",
                 performance="握拳", performance_en="Character 1 clenches a fist.",
                 resume="回到原位", resume_en="Back in place.")
    reading = material.merge(dict(lines=[dict(speaker="顾客", text=old)]), [old])
    current = dict(roles=[dict(name="顾客")], intent=reading, setting="点心店",
                   events=[dict(actor="顾客", type="action", text="停步"),
                           dict(actor="顾客", type="thought", text=old, staging=stage)],
                   event_beats={"event_001":"b1", "event_002":"b2"})
    history = [dict(role="user", content="顾客心想"+old), dict(role="assistant", content=old, outline=current),
               dict(role="user", content=f"场景2第2条，保留幻想场景，只改对白为「{new}」。")]
    replies = iter([dict(line_edit=dict(event=1, old=old, new=new)),
                    dict(line_edit=dict(event=2, old=old, new=new))])
    class Model:
        def invoke(self, messages, **kwargs):
            row = json.loads(messages[1]["content"])["当前剧情条目"][-1]
            assert (row["场景"], row["条"], row["事件"], row["发声方式"]) == (2,2,2,"幻想内开口")
            return json.dumps(next(replies))
    monkeypatch.setattr(autodraft, "_connector", Model)
    r = client.post("/api/scripts/chat", json=dict(phase="understand", mode="synopsis", messages=history,
                    replay_id=SESSION, arrange_beats=True))
    assert r.status_code == 200, r.json
    after = r.json["outline"]
    assert after["event_beats"] == current["event_beats"]
    assert after["events"][1]["type"] == "thought" and after["events"][1]["text"] == new
    assert after["events"][1]["staging"]["mode"] == "fantasy"
    assert after["intent"]["lines"] == [dict(reading["lines"][0], text=new)]
    entry, = records(tmp_path)
    assert story_replay.verify(entry)


def test_audit_replay_with_retry_and_ambiguous_prefix(client, monkeypatch, tmp_path):
    from tools import story_replay
    model = iter([dict(checks=[dict(status="ok", event=1, evidence_id="wrong", note="保留")]),
                  dict(checks=[dict(status="ok", event=1, turn=1, evidence="你好", note="保留")])])
    class Model:
        def invoke(self, *args, **kwargs):
            return json.dumps(next(model))
    monkeypatch.setattr(autodraft, "_connector", Model)
    story = dict(roles=[dict(name="甲")], events=[dict(actor="甲", type="dialogue", text="你好")])
    messages = [dict(role="user", content="你好"), dict(role="assistant", outline=story)]
    r = client.post("/api/scripts/review", json=dict(stage="story", messages=messages, outline=story,
                                                   replay_id=SESSION))
    assert r.json["checks"][0]["note"] == "保留"
    with closing(sqlite3.connect(tmp_path / "story-replay.sqlite3")) as db:
        (_, item), = story_replay.rows(db, r.headers["X-Story-Trace"][:12])
        assert item["session"] == SESSION
        assert story_replay.verify(item)
        assert len(item["answers"]) == 2
        db.execute("insert into replay (session,trace,payload) values (?,?,?)", (SESSION[:-1]+"0", "", "{}"))
        with pytest.raises(ValueError):
            list(story_replay.rows(db, SESSION[:12]))


def test_replay_storage_failure_is_not_a_story_failure(client, monkeypatch, tmp_path):
    from webapp.services import intake
    (tmp_path / "story-replay.sqlite3").mkdir()
    monkeypatch.setattr(intake, "storyboard_chat", lambda *args, **kwargs: {"reply":"已完成"})
    response = client.post("/api/scripts/chat", json=dict(mode="synopsis", replay_id=SESSION))
    assert response.status_code == 200 and response.json["reply"] == "已完成"


def test_ocr_recording_keeps_extracted_text_only(client, monkeypatch, tmp_path):
    from tools import story_replay
    from webapp.services import story_outline
    class Model:
        def invoke(self, *args, **kwargs):
            return json.dumps(dict(image_text="先别走", api_key="token-not-to-be-recorded"))
    monkeypatch.setattr(autodraft, "_connector", Model)
    monkeypatch.setattr(story_outline, "check_image_data_url", lambda image: None)
    r = client.post("/api/scripts/chat", json=dict(mode="read_material", replay_id=SESSION,
                                                  image="data:image/png;base64,privatepic"))
    assert r.json == {"image_text":"先别走"}
    item, = records(tmp_path)
    assert "privatepic" not in str(item) and "token-not-to-be-recorded" not in str(item)
    assert story_replay.verify(item)
    with closing(sqlite3.connect(tmp_path / "story-replay.sqlite3")) as db, db:
        db.execute("UPDATE replay SET created=datetime('now','-4 days')")
    assert client.post("/api/scripts/story-action",json=dict(replay_id=SESSION,action="undo",version=2)).status_code==204
    remaining, = records(tmp_path)
    assert remaining["kind"] == "ui"


def test_recording_upgrade_with_reader(client, tmp_path):
    from webapp.services import story_replay
    path = tmp_path / "story-replay.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE replay(id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP, session TEXT, trace TEXT, payload TEXT)")
        db.execute("PRAGMA user_version=1")
    item = dict(session=SESSION, trace="example")
    story_replay._save(item)
    with closing(sqlite3.connect(path)) as reader:
        reader.execute("BEGIN")
        assert reader.execute("SELECT count(*) FROM replay").fetchone()[0] == 1
        story_replay._save(item)
        assert reader.execute("SELECT count(*) FROM replay").fetchone()[0] == 1
    assert len(records(tmp_path)) == 2
