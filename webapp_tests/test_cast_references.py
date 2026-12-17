"""Authoring slots are not H3 Subject IDs or literal dialogue."""
from copy import deepcopy

import pytest
from mie_craft.script import contract, review
from tela_production import compile_application
from webapp.services import script_application, story_outline
from test_structured_revision import board, a, b, c, d


def compile_board(script):
    draft = script_application.describe(contract.validate_v2(script))
    script_application._fill(draft, {}, {act["id"]:5 for act in draft["acts"]})
    assert not draft["errors"], draft["errors"]
    return compile_application(script_application.handoff(draft)).plan["shots"]


def test_legacy_directions_preserve_text_and_grounding():
    base = board(["人物A动作：举起电话", a, b, c])
    before = deepcopy(base)
    tagged = contract.tag_cast(deepcopy(base))
    assert tagged["execution"]["directions"]["event_001"].startswith("<Character 1>")
    assert contract.tag_cast(deepcopy(tagged)) == tagged
    assert compile_board(base) == compile_board(tagged)
    assert before == base
    assert contract.validate_v2(tagged)["source_script"] == base["source_script"]
    tagged["execution"]["directions"]["event_001"] = "<Character 1> hands <Character 2> a book."
    with pytest.raises(ValueError, match="交接"):
        review.check_execution_grounding(tagged)


@pytest.mark.parametrize("direction,held", [
    ("<Character 1> turns toward <Character 2>.", True),
    ("Character 1 turns to face Character 2.", True),
    ("Character 1 turns toward Character 2, then looks away.", False),
    ("Character 1 turns away from Character 2.", False),
    ("Character 1 faces Character 1.", False),
])
def test_only_explicit_adjacent_turn_keeps_facing(direction, held):
    base = board(["人物A动作：转身面向人物B", a, b, d])
    base["execution"]["directions"]["event_001"] = direction
    lines = [p for p in compile_board(base)[0]["prompt"] if "<d>" in p]
    assert ("still facing Character 2" in lines[0]) == held
    assert all("still facing" not in line for line in lines[1:])
    base["shots"][0]["events"][1]["during"] = dict(text="低头", en="looking down")
    assert all("still facing" not in p for p in compile_board(base)[0]["prompt"])


def test_during_target_is_bound_in_same_line_only():
    base = board([a,b,c,d])
    event = base["shots"][0]["events"][0]
    event["during"] = dict(text="看向人物B", en="turning toward <Character 2>")
    shot = compile_board(base)[0]
    line = next(s for s in shot["prompt"] if event["text"] in s)
    assert "turning toward Character 2" in line
    assert "<Character " not in line
    event["during"]["en"] = "turning toward <Character 1>"
    with pytest.raises(ValueError, match="not declared"):
        compile_board(base)


@pytest.mark.parametrize("value", ["looking at <Subject 2>", "facing <Character 0>",
    "facing <Character 3>", "facing Character 2", "facing <Character 2", "<Character 1> nods"])
def test_invalid_reference_cannot_leak_to_sampling(value):
    base = board([a,b,c,d])
    base["shots"][0]["events"][0]["during"] = dict(text="看向对方",en=value)
    with pytest.raises(ValueError):
        contract.validate_v2(base)


def test_environment_turn_stays_on_final_line_with_inline_motion():
    base = board([a,b,c,d])
    base["thought_staging"] = {}
    for i in (2,3):
        stage = dict(mode="fantasy",character="character_2",place="回廊",blocking={"人物B":"居中"},
                     blocking_en={"人物B":"centered"},scene="冷色回廊",scene_en="Blue corridor.",
                     resume="切回原位",resume_en="Back at the table.")
        base["thought_staging"][f"event_{i:03d}"] = stage
        base["shots"][0]["events"][i-1]["during"] = dict(text="抬头", en="lifting the chin")
    stage.update(scene_shift="暖光亮起", scene_shift_en="Golden light fills the corridor.")
    stage2 = {k:v for k,v in stage.items() if k!="character"}
    parsed = story_outline._events([dict(type="thought",actor="人物B",text="有了！",staging=stage2,
                    during=dict(text="抬头",en="lifting the chin"))],base["roles"],require_staging=True)
    assert parsed[0]["staging"]["scene_shift"] == "暖光亮起"
    shots = compile_board(base)
    prompt = "\n".join(s for shot in shots for s in shot["prompt"])
    assert prompt.count("Golden light") == 1
    assert prompt.index(b.split("：")[1]) < prompt.index("Golden light") < prompt.index(c.split("：")[1])
    del stage["scene_shift"]
    with pytest.raises(ValueError):
        contract.validate_v2(base)


def test_craft_preflight(monkeypatch):
    from webapp.flask_app import create_app
    monkeypatch.delattr(contract, "speech_cues")
    client = create_app().test_client()
    assert "speech_cues" in client.get("/api/health").json["script_dependency_error"]
    assert "Mie-Craft" in client.get("/").get_data(as_text=True)
    assert client.post("/api/scripts/auto", json={}).status_code == 503
