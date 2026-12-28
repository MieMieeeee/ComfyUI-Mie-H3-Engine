"""From an optional director cut through the version store to H3 labels."""
import copy
import json
from pathlib import Path

import pytest

from tela_production import compile_application
from webapp.services import autodraft, library, material, script_application, story_revision, versions

PAIR = dict(left="character_2", right="character_1", behind="left")


def example():
    path = Path(__file__).resolve().parents[1] / "webapp/examples/red_bean.application.json"
    return json.loads(path.read_text("utf8"))


def revise(board, prior=None, framing="two_shot", **cut):
    return story_revision.revise(board, dict(shot_pairs=prior, director_plan={
        "cuts": [dict(event=13, framing=framing, **cut)]}))


def test_pair_revisions_are_portable_and_reach_segment(client):
    doc = example()
    board = doc["script"]
    source = copy.deepcopy(board)
    result = revise(board, pair=PAIR)
    assert source == board
    pairs = result["shot_pairs"]
    assert pairs == {"event_013":PAIR}
    new = result["json"]
    assert new["shots"][2]["camera_cuts"] == [{"before_event":"event_013","framing":"two_shot"}]
    assert [s["events"] for s in new["shots"]] == [s["events"] for s in board["shots"]]
    new["name"] = "counter-pair"
    library.save_storyboard(new, authoring=dict(shot_pairs=pairs))
    plan = client.get("/api/script-applications/counter-pair").json
    submitted = script_application.handoff(plan)
    assert [a["id"] for a in submitted["acts"] if a.get("shot_pairs")] == ["act_03"]
    prompt = compile_application(submitted).plan["shots"][2]["prompt"]
    assert sum("Frame Character 2 on screen left just behind Character 1 on screen right" in p for p in prompt)==1
    right = revise(new, pairs, pair=dict(PAIR, behind="right"))
    assert right["json"] == new
    assert library.save_storyboard(new,authoring={"shot_pairs":right["shot_pairs"]})["content_version"] == 2
    updated = client.get("/api/script-applications/counter-pair").json
    assert updated["input_hash"] != plan["input_hash"]
    assert updated["slot_hashes"] == plan["slot_hashes"]
    versions.restore_version("counter-pair",1)
    assert client.get("/api/script-applications/counter-pair").json["input_hash"] == plan["input_hash"]
    assert library.get_storyboard("counter-pair")["authoring"]["shot_pairs"] == pairs
    assert not revise(new, pairs, framing=None)["shot_pairs"]
    assert not revise(new, pairs, pair=None)["shot_pairs"]
    doc["script"] = new
    doc["acts"][2]["shot_pairs"] = pairs
    named = compile_application(doc).plan["shots"][2]["prompt"]
    assert any("Frame <Subject 2> on screen left just behind <Subject 1> on screen right" in p for p in named)


def test_invalid_pair_is_optional_for_models_and_never_injected(monkeypatch):
    board = example()["script"]
    bad = dict(PAIR, left="character_1")
    with pytest.raises(ValueError, match="两位不同"):
        revise(board, pair=bad)
    class Model:
        def invoke(self, messages, **options):
            return json.dumps({"cuts":[dict(event=13,framing="two_shot",pair=bad)]})
    monkeypatch.setattr(autodraft, "_connector", Model)
    result = story_revision.revise(board,dict(instruction="切到双人景"))
    assert not result.get("shot_pairs")
    assert result["json"]["shots"][2]["camera_cuts"][0]["framing"] == "two_shot"


def test_fish_director_names_pair_without_editing_the_story(monkeypatch):
    note = "回答前切双人景，小鱼在左，大鱼在右"
    intent = material.merge(dict(lines=[],directives=[dict(kind="camera", evidence=note)]), [note])
    class Model:
        def invoke(self, messages, **options):
            return json.dumps(dict(visible_state="Underwater.",setting="",
                directions={"event_002":"Character 1 blinks."},
                casting_defaults={f"character_{i}":dict(appearance=n,appearance_en="a fish",
                    voice="低沉",voice_en="deep voice") for i,n in enumerate(["大鱼","小鱼"],1)},
                cuts=[dict(event=2,framing="two_shot",pair=dict(left="小鱼",right="大鱼"))]))
    monkeypatch.setattr(autodraft, "_connector", Model)
    result = autodraft.storyboard_script([dict(name="大鱼"), dict(name="小鱼")],
        [dict(role=1,type="dialogue",text="你吃什么？"),dict(role=0,type="action",text="眨眼"),
         dict(role=0,type="dialogue",text="小鱼。")],author_intent=intent)
    assert result["shot_pairs"] == {"event_002":dict(left="character_2",right="character_1")}
    assert result["json"]["execution"]["directions"]["event_002"] == "<Character 1> blinks."
