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


@pytest.mark.parametrize("location", [
    "A cafe. Customer entrance is behind the glass wall.",
    "Hospital. Workers' lockers line the wall behind the desk.",
    "Railway station; workers wait behind the barrier, holding suitcases.",
])
def test_location_preserves_authored_details(location):
    doc = example()
    doc["scenes"][0]["description"] = location
    doc["bindings"] = [b for b in doc["bindings"] if b["kind"] != "composition"]
    for binding in doc["bindings"]:
        if binding["kind"] == "portrait":
            binding["identity_en"] = "a young woman in a floral sundress"
    prompt = compile_application(doc).plan["shots"][0]["prompt"]
    assert "Location: " + location in prompt


def turn_example():
    # Replay the action and the following line from the C/D return, without screen sides.
    doc = example()
    script = doc["script"]
    shot = script["shots"][2]
    turn, line = shot["events"][-2:]
    source = script["source_script"]
    action = "猛地转头直视插队大姐，眉眼收紧"
    text = "听见没有还有这么多急什么"
    script["source_script"] = source.replace(turn["text"], action).replace(
        "character_2 action：" + line["text"], "character_1 dialogue：" + text)
    turn["text"] = action
    line.update(character=turn["character"], type="dialogue", text=text)
    directions = script["execution"]["directions"]
    directions[turn["id"]] = ("<Character 1> abruptly turns her head toward <Character 2> and "
                              "fixes her gaze on her, with her brows and eyes tightening.")
    del directions[line["id"]]
    doc["acts"][2]["listeners"] = {line["id"]: "character_2"}
    shot["camera_cuts"] = [dict(before_event=turn["id"], framing="two_shot")]
    return doc


def turn_framing(doc):
    prompt = compile_application(doc).plan["shots"][2]["prompt"]
    return next(p for p in prompt if p.startswith("[Shot 2]"))


def test_return_turn_and_line_use_the_same_pair_without_forcing_sides():
    doc = turn_example()
    expected = "[Shot 2] two shot of <Subject 1> and <Subject 2>,"
    assert turn_framing(doc).startswith(expected)
    doc["script"]["execution"]["directions"]["event_013"] = "Character 1 pivots sharply."
    assert turn_framing(doc).startswith(expected)
    doc["script"]["shots"][2]["camera_cuts"][0]["before_event"] = "event_014"
    assert turn_framing(doc).startswith(expected)


def test_return_turn_does_not_guess_when_evidence_conflicts_or_cut_intervenes():
    doc = turn_example()
    doc["acts"][2]["listeners"] = {"event_014": "character_3"}
    assert turn_framing(doc).startswith("[Shot 2] two shot,")
    doc["acts"][2]["listeners"] = {"event_014": "character_2"}
    doc["script"]["shots"][2]["camera_cuts"].append(dict(before_event="event_014", framing="close_up"))
    assert turn_framing(doc).startswith("[Shot 2] two shot,")
    doc = turn_example()
    doc["acts"][2].pop("listeners")
    assert turn_framing(doc).startswith("[Shot 2] two shot,")


def test_standalone_completed_turn_keeps_explicit_target():
    doc = example()
    board = doc["script"]
    board["shots"][2]["camera_cuts"] = [dict(before_event="event_013", framing="two_shot")]
    board["execution"]["directions"]["event_013"] = "<Character 1> turns toward <Character 2>."
    assert turn_framing(doc).startswith("[Shot 2] two shot of <Subject 1> and <Subject 2>,")


def test_explicit_composition_wins_and_ordinary_shots_stay_ordinary():
    doc = turn_example()
    shot = doc["script"]["shots"][2]
    doc["acts"][2]["shot_pairs"] = {"event_013": PAIR}
    assert turn_framing(doc).startswith("[Shot 2] two shot,")
    prompt = compile_application(doc).plan["shots"][2]["prompt"]
    assert sum("Frame <Subject 2> on screen left just behind <Subject 1>" in p for p in prompt) == 1
    del shot["camera_cuts"]
    doc["script"]["camera"]["framing"] = "two_shot"
    prompt = compile_application(doc).plan["shots"][2]["prompt"]
    assert not any("two shot of " in p or "on screen left just behind" in p for p in prompt)


@pytest.mark.parametrize("mode", ["immediate", "together", "pause", "other_speaker", "shared"])
def test_choice_of_people_respects_the_performance_boundary(mode):
    doc = example()
    act, shot = doc["acts"][0], doc["script"]["shots"][0]
    doc["acts"] = [act]
    shot["events"] = [
        dict(id="question", type="dialogue", text="好了吗？", character="character_2"),
        dict(id="reaction", type="action", text="点头", character="character_3"),
        dict(id="answer", type="dialogue", text="好了。", character="character_3")]
    shot["camera_cuts"] = [dict(before_event="reaction", framing="two_shot")]
    act.update(event_ids=["question", "reaction", "answer"], listeners={"answer": "character_2"})
    script = doc["script"]
    script.update(shots=[shot], event_locations={}, thought_staging={}, timing_mode="net_v1",
                  event_beats={"question": "a", "reaction": "b", "answer": "c"})
    script["execution"]["directions"] = {"reaction": "Character 3 nods."}
    if mode == "together":
        script["event_beats"]["answer"] = "b"
    if mode == "pause":
        script["beat_pauses"] = {"b": 1}
    if mode == "other_speaker":
        shot["events"][1]["character"] = "character_1"
        script["execution"]["directions"]["reaction"] = "Character 1 nods."
    if mode == "shared":
        script["action_participants"] = {"reaction": ["character_3", "character_1"]}
        script["execution"]["directions"]["reaction"] = "Character 3 and Character 1 nod."
    prompt = compile_application(doc).plan["shots"][0]["prompt"]
    framing = next(p for p in prompt if p.startswith("[Shot 2]"))
    if mode in ("pause", "other_speaker"):
        assert framing.startswith("[Shot 2] two shot,")
    else:
        target = 1 if mode == "shared" else 2
        assert framing.startswith(f"[Shot 2] two shot of <Subject 3> and <Subject {target}>,")
