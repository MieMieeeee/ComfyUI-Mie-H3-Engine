"""Semantic checks on the author's current version, before casting or rendering."""
from copy import deepcopy
import json

import pytest

from test_production_review import phone_call
from webapp.services import author_review as review


def story():
    return dict(roles=[dict(name="甲")], setting="", language="zh", events=[
        dict(actor="甲", type="action", text="转身"),
        dict(actor="甲", type="dialogue", text="我来吧。")])


def responses(monkeypatch, *outputs):
    seen = []

    class Connector:
        def invoke(self, messages, **kwargs):
            seen.append(json.loads(messages[1]["content"]))
            return json.dumps(outputs[min(len(seen), len(outputs))-1], ensure_ascii=False)

    monkeypatch.setattr(review.autodraft, "_connector", Connector)
    return seen


def test_requirements_trace_ocr_and_edits_not_assistant_guesses(client, monkeypatch):
    current = story()
    history = [dict(role="user", content="改编", image_text="甲说我来吧。"),
               dict(role="assistant", content="模型猜测", outline=current),
               dict(role="user", content="台词不变", performance={"note": "要微笑"}),
               dict(role="assistant", outline=current)]
    answer = dict(checks=[
        dict(turn=1, event=2, status="ok", note="保留原话", evidence="甲说我来吧"),
        dict(turn=2, event=2, status="issue", note="缺少表情", evidence="微笑", fix="加上微笑")])
    bad = deepcopy(answer)
    bad["checks"][0]["evidence"] = "模型猜测"
    seen = responses(monkeypatch, bad, answer)
    result = client.post("/api/scripts/review", json=dict(stage="story", messages=history, outline=current))
    assert result.status_code == 200
    assert result.json["checks"][1]["location"] == "第 1 幕第 2 条"
    assert len(seen) == 2 and "模型猜测" not in str(seen)


@pytest.mark.parametrize(("number", "classification", "expected"), [
    (1, "action", "action"), (1, "rewrite", "rewrite"), (2, "", "rewrite"), (0, "action", "rewrite"),
])
def test_only_scoped_action_repairs_offer_quick_preview(monkeypatch, number, classification, expected):
    history = [dict(role="user", content="甲微笑"), dict(role="assistant", outline=story())]
    row = dict(turn=1, event=number, status="issue", note="遗漏微笑", evidence="微笑",
               fix="补充微笑", repair=classification)
    responses(monkeypatch, dict(checks=[row]))
    assert review.story(story(), history)["checks"][0]["repair"] == expected


def test_wrong_turn_and_event_are_not_accepted(monkeypatch):
    history = [dict(role="user", content="甲转身"), dict(role="assistant", outline=story())]
    row = dict(turn=1, event=3, status="ok", note="保留原话", evidence="转身")
    responses(monkeypatch, dict(checks=[]), dict(checks=[dict(row, turn=2)]), dict(checks=[row]))
    with pytest.raises(ValueError, match="事件编号"):
        review.story(story(), history)


def test_small_patch_keeps_line_and_original(client, monkeypatch):
    original = story()
    responses(monkeypatch, dict(changes=[dict(event=1, op="delete"),
                                         dict(event=2, op="before", text="压低声音微笑")]))
    res = client.post("/api/scripts/review", json=dict(stage="repair_actions", outline=original, instruction="只微笑"))
    assert res.status_code == 200
    events = res.json["outline"]["events"]
    assert events[0]["text"] == "压低声音微笑" and events[1] == original["events"][1]
    assert original == story()


@pytest.mark.parametrize("change", [
    dict(event=2, op="delete"), dict(event=2, op="replace", text="改词"),
    dict(event=1, op="replace", actor="乙", text="微笑"),
    dict(event=2, op="before", text="笑着说我来吧。")])
def test_patch_cannot_change_voices_or_embed_dialogue(monkeypatch, change):
    responses(monkeypatch, dict(changes=[change]))
    with pytest.raises(ValueError):
        review.repair_actions(story(), "微笑")


def test_camera_plan_is_only_advice(monkeypatch):
    board = phone_call()
    plan = dict(cuts=[dict(event=2, framing="close_up")])
    responses(monkeypatch, dict(checks=[dict(event=2, note="表情不清", fix="切近景")], plan=plan))
    result = review.camera(board, board["shots"][0]["id"])
    assert result["plan"] == plan
    assert result["checks"][0]["shot"] == 1
    assert board == phone_call()


def test_joint_reaction_must_use_declared_people(monkeypatch):
    base = story()
    base["roles"].append(dict(name="乙"))
    change = dict(event=1, op="replace", actors=["甲", "乙"], text="甲转身，乙毫无反应")
    responses(monkeypatch, dict(changes=[dict(change, actors=["甲", "丙"])]), dict(changes=[change]))
    events = review.repair_actions(base, "补上乙没有反应")["outline"]["events"]
    assert events[0]["actors"] == ["甲", "乙"]
    assert events[1] == base["events"][1]
    responses(monkeypatch, dict(changes=[dict(change, actors=["甲"], text="转身")]))
    single = review.repair_actions(dict(base, events=events), "去掉重复反应")["outline"]["events"]
    assert single == base["events"]


@pytest.mark.parametrize("plan", [dict(cuts=[dict(event=4, framing="close_up")]),
                                  dict(events=[]), dict(starts=[1]), dict(cuts=[dict(event=1, framing="close_up")])])
def test_camera_rejects_out_of_scope_and_unusable_plans(monkeypatch, plan):
    board = phone_call()
    seen = responses(monkeypatch, dict(checks=[dict(event=2, note="表情不清", fix="切近景")], plan=plan))
    result = review.camera(board, board["shots"][0]["id"])
    assert not result["plan"] and result["warning"] and result["checks"]
    assert len(seen) == 3
    assert board == phone_call()
