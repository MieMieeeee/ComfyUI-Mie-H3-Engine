"""End-to-end, offline regression of edited storyboards from authoring sessions."""
import json
from pathlib import Path

import pytest

from mie_craft.script import contract
from tela_production import compile_application
from tela_production.preflight import WEB_SEED
from webapp.services import author_review, director, library, material, script_application as app


CASES = Path(__file__).with_name("story_cases")
# Independent expectations, in speaking order, including repeated lines and silent stories.
EXPECTED = {
    "pie": ("插队大姐 服务员 点餐顾客 点餐顾客 服务员 点餐顾客", [362]),
    "pie-fantasy": ("大姐 服务员 叙述者 叙述者 服务员 叙述者", [243, 39, 260]),
    "counter": ("插队大姐 服务员 叙述者 叙述者 服务员 叙述者 叙述者", [277, 107, 107, 56, 73, 73]),
    "frog": ("顾客 服务员 顾客 顾客 服务员 顾客", [328]),
    "fish": ("小鱼 大鱼 小鱼", [243]),
    "fish-slow": ("小鱼 大鱼 小鱼", [260]),
    "chat": ("提问者 回应者 回应者 提问者", [209]),
    "chicken": ("妻子 丈夫 妻子", [362]),
    "charger": ("女儿 女儿 女儿 父亲", [90, 141, 175]),
    "rabbit": ("小兔子 狮子 小兔子 狼 小兔子 猎豹 小兔子 小兔子 妈妈", [124, 158, 175, 464]),
    "breakfast": ("旁白 旁白 旁白", [277, 277]),
    "bilingual": ("用户 助手 用户 助手 用户 助手", [294]),
    "idea": ("", [209]),
    "relay": ("快递员 店主 快递员", [192]),
    "mutter": ("小夏 店员 小夏", [175]),
    "prop": ("师傅", [39, 90]),
}


def load_board(case):
    return json.loads((CASES / f"{case}.json").read_text(encoding="utf-8"))


def test_all_saved_examples_have_expectations():
    assert set(EXPECTED) == {path.stem for path in CASES.glob("*.json")}


def test_counter_review_totals_include_the_last_action_once(monkeypatch):
    def review(prompt, request, parse):
        assert request["核对项"] == []
        return parse({"checks": []})

    monkeypatch.setattr(author_review, "_ask", review)
    timing = author_review.camera(load_board("counter"))["timing"]
    assert [t["estimated_seconds"] for t in timing] == [11.309, 3.291, 2.4, 1.2, 2.2, 2.382]
    first = timing[0]
    assert first["tail_seconds"] == 2.4
    assert first["estimated_seconds"] == pytest.approx(sum(b["seconds"] for b in first["beats"]), abs=.002)
    assert first["estimated_seconds"] < first["seconds"] < first["estimated_seconds"] + first["tail_seconds"]


def test_a_cut_to_a_thought_does_not_require_a_new_establishing_action():
    board = load_board("counter")
    events = [e for s in board["shots"] for e in s["events"]]
    directive = dict(kind="cut", id="d1", evidence="切回到场景2")
    assert "event_012" in board["thought_staging"]
    assert material.draft_cuts(dict(directives=[directive]), {"d1": 12}, events) == {"d1": 12}
    directive["opening_action"] = events[10]["text"]
    with pytest.raises(ValueError, match="指定动作"):
        material.draft_cuts(dict(directives=[directive]), {"d1": 12}, events)
    assert material.draft_cuts(dict(directives=[directive]), {}, events) == {"d1": 11}


def test_counter_offers_a_verified_merge_without_crossing_either_fantasy(client):
    board = load_board("counter")
    report = client.post("/api/scripts/validate", json=dict(json=board)).json["delivery"]
    assert len(report["checks"]) == 6
    assert all(c["level"] == "info" for c in report["checks"])
    assert len(report["guidance"]) == 2
    option = report["merge"]
    assert option["shots"] == [3, 4]
    response = client.post("/api/scripts/auto", json=dict(mode="revise", base_asset=board,
                           discussion=dict(director_plan=option["plan"])))
    assert response.status_code == 200, response.json
    updated = response.json["json"]
    assert [e for s in updated["shots"] for e in s["events"]] == [e for s in board["shots"] for e in s["events"]]
    assert updated["thought_staging"] == board["thought_staging"]
    assert updated["event_beats"] == board["event_beats"]
    assert contract.allocate_frames(updated) == [277, 107, 158, 73, 73]
    assert [s["events"][0]["id"] for s in updated["shots"]] == [
        "event_001", "event_008", "event_009", "event_012", "event_013"]
    assert len(app.describe(updated)["acts"]) == 5
    assert not client.post("/api/scripts/validate", json=dict(json=updated)).json["delivery"].get("merge")
    assert board == load_board("counter")


def test_short_shots_do_not_offer_to_erase_a_continuation_or_a_change_of_scene(client):
    board = load_board("counter")
    board["shots"][3]["connection"]["mode"] = "video_only"
    report = client.post("/api/scripts/validate", json=dict(json=board)).json["delivery"]
    assert not report.get("merge")
    assert report["compiled"]
    other = client.post("/api/scripts/validate", json=dict(json=load_board("pie-fantasy"))).json["delivery"]
    assert not other.get("merge")


def test_unseen_character_is_rejected_before_sampling(plugin_root):
    board = load_board("prop")
    library.save_storyboard(board)
    draft = app.application(board["name"], "画框")
    assert not draft["confirmed"]
    with pytest.raises(ValueError, match="Character 2 not declared"):
        app.application(board["name"], "画框", dict(action="inspect", revision=draft["revision"],
                                                   board_hash=draft["board_hash"]))


@pytest.mark.parametrize("case", EXPECTED)
def test_confirmed_board_reaches_the_sampling_plan(plugin_root, case):
    board = load_board(case)
    name = board["name"]
    if case == "prop":
        # Preserve the hard cut. The master is only visible in the second act.
        board["event_locations"]["event_001"]["blocking_en"]["徒弟"] = "Facing the doorway."
        board["execution"]["directions"]["event_001"] = "Character 1 holds the empty frame facing the doorway."
    slow = ["event_001", "event_003"] if case == "fish-slow" else []
    original = contract.parse_script(board["source_script"], board["roles"], board["language"])
    library.save_storyboard(board, authoring={"slow_events": slow})
    draft = app.application(name, "回归")
    request = dict(revision=draft["revision"], board_hash=draft["board_hash"])
    inspect = app.application(name, "回归", dict(request, action="inspect"))
    preflight = inspect["preflight"]
    app.application(name, "回归", dict(request, action="confirm", expected_input_hash=draft["input_hash"],
                                     reviewed_plan=preflight["review_id"]))
    saved = app.application(name, "回归")
    assert saved["confirmed"]
    assert saved["authoring"].get("slow_events", []) == slow
    result = compile_application(app.handoff(saved), base_seed=WEB_SEED)
    assert result.audit == inspect["audit"]
    shots = result.plan["shots"]
    names, frames = EXPECTED[case]
    assert [s["length"] for s in shots] == frames == [a["frames"] for a in preflight["acts"]]
    roles = {r["id"]: r["name"] for r in board["roles"]}
    lines = [line for act in result.audit for line in act["lines"]]
    assert [roles[line["role_id"]] for line in lines] == names.split()
    assert [line["text"] for line in lines] == [e["text"] for e in original if e["type"] == "dialogue"]
    prompts = ["\n".join(s["prompt"]) if isinstance(s["prompt"], list) else s["prompt"] for s in shots]
    for prompt, act in zip(prompts, result.audit, strict=True):
        # Check the submitted dialogue, independently of the compiler's audit.
        spoken = [part.split("</d>", 1)[0] for part in prompt.split("<d>")[1:]]
        assert [phrase.partition("] ")[2] for phrase in spoken] == [line["text"] for line in act["lines"]]

    risks = {check["code"] for check in preflight["checks"]}
    if case == "charger":
        assert {"posture", "budget", "frame_range"} <= risks
        assert [a["transition"] for a in saved["acts"]] == ["start", "hard_cut", "hard_cut"]
        assert [len(a["lines"]) for a in result.audit] == [1, 2, 1]
        assert lines[2]["text"] == "扔了扔了！" and "充电线" in lines[2]["during"]
        assert "扔了" not in prompts[0]
    elif case == "pie":
        assert lines[2]["mode"] == "internal" and lines[2]["text"] == "直接全买走"
    elif case == "pie-fantasy":
        assert lines[2]["mode"] == "onscreen" and lines[2]["text"] == "直接全买走"
        assert result.audit[0]["scene_id"] == result.audit[2]["scene_id"] != result.audit[1]["scene_id"]
    elif case == "chicken":
        assert "spacing" in risks and preflight["acts"][0]["estimated_seconds"] == pytest.approx(9.073)
    elif case == "chat":
        assert "骂我" in lines[0]["text"] and lines[-1]["text"] == "哈？"
    elif case == "breakfast":
        assert {line["mode"] for line in lines} == {"narration"}
    elif case == "bilingual":
        assert [line["mode"] for line in lines] == ["offscreen", "onscreen"] * 3
        assert prompts[0].count("<d>[English]") == 3
    elif case == "rabbit":
        assert "frame_range" in risks
    elif case == "fish-slow":
        assert preflight["acts"][0]["estimated_seconds"] == pytest.approx(10.659)


@pytest.mark.parametrize("case,old_frames", [("pie", 430), ("frog", 447)])
def test_auto_timing_fits_the_original_overlong_board_without_cutting_lines(case, old_frames):
    board = load_board(case)
    board["target_duration_seconds"] = board["shots"][0]["duration_seconds"] = old_frames / 24
    director.fit_initial_budget(board, fixed=True)
    assert board["target_duration_seconds"] == board["shots"][0]["duration_seconds"] == old_frames / 24
    director.fit_initial_budget(board)
    assert board == load_board(case)
