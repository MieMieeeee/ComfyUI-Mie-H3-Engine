"""Fixtures for cuts, delivery cues, reaction time and safe repair."""
import pytest

from webapp.services import library, riskfix, script_application, production_review
from mie_craft.script import contract
from tela_production import compile_application


def phone_call():
    from test_api import SCRIPT
    from copy import deepcopy
    board = deepcopy(SCRIPT)
    a, b = "character_1", "character_2"
    board.update(name="通话节奏回归",target_duration_seconds=16, continuation_overlap_frames=22,
                 shots=[], event_locations={}, action_participants={"event_007":[a,b]})
    board["roles"]=[dict(id=rid, name=name, position=pos, voice="", presence="on_screen", initially_visible=rid==a)
                    for rid,name,pos in [(a,"人物A","left"),(b,"人物B","right")]]
    board["execution"]=dict(look="",setting="",visible_state="Character 1 faces a phone.",
                            voices={a:"",b:""},directions={})
    lines=[]
    for i,(actor,place,events) in enumerate([
        (a,"甲客厅",["面向手机发问","你每次骂我的时候你考虑过我的感受吗？"]),
        (b,"乙客厅",["面向手机，神情平静","我考虑你了呀","故意不用方言继续回应","我都不用方言，怕你听不懂"]),
        (a,"两家客厅分屏同框",["人物A不解地回应，人物B持手机听着","哈？"]),
    ],1):
        shot=dict(id=f"scene_{i:02d}",duration_seconds=5.875,events=[])
        board["shots"].append(shot)
        for j,text in enumerate(events):
            key=f"event_{len(lines)+1:03d}"
            kind="dialogue" if j%2 else "action"
            ev=dict(id=key,character=actor,text=text,type=kind,language="zh")
            if not j%2:
                board["execution"]["directions"][key]="Character 1 listens." if actor==a else "Character 2 responds."
            shot["events"].append(ev)
            lines.append(f"{actor} {kind}：{text}")
            board["event_locations"][key]=dict(name=place,en=["Room A","Room B","Split screen"][i-1],
                blocking={r["name"]:"面向手机" for r in board["roles"] if i==3 or r["id"]==actor})
    board["source_script"]="\n".join(lines)
    board["execution"]["directions"]["event_007"]="Character 1 looks puzzled while Character 2 listens."
    return board


def test_tela_review_matches_real_application_and_ignores_stale_fixes(client):
    board=phone_call()
    response=library.validate_storyboard(board)
    assert response["ok"], response["errors"]
    cleaned=response["json"]
    legacy=contract.storyboard_warnings(cleaned)
    assert len(legacy)==3
    assert response["warnings"]==[]
    assert "哈？" in str(response["review_notes"])
    draft=script_application.describe(cleaned)
    script_application._fill(draft,{}, {})
    hints=production_review.application_notes(draft)
    assert "分屏" in str(hints) and "人物A、人物B" in str(hints)
    assert "续接" not in str(hints)
    continued = dict(draft, acts=draft["acts"][:2]+[dict(draft["acts"][2],transition="continue_video")])
    assert "第 3 幕续接" in str(production_review.application_notes(continued))
    production=compile_application(script_application.handoff(draft))
    assert [s["context_length"] for s in production.plan["shots"]]==[0,0,0]
    assert sum(r["delivered_frames"] for r in production.audit)==response["delivered_frames"]==423
    assert production.audit[2]["silent"]==["character_2"]
    linked = script_application.handoff(draft)
    linked["acts"][1]["transition"]="audio_only"
    linked["acts"][2]["transition"]="audio_video"
    joined=compile_application(linked)
    assert [s["audio_context_length"] for s in joined.plan["shots"]]==[0,39,39]
    assert joined.audit[2]["silent"]==["character_2"]
    fixed=riskfix.fix_all(board,legacy,revise=lambda *_:pytest.fail("should not call model"))
    assert fixed["unchanged"] and fixed["json"]==cleaned
    assert not riskfix.duration_plan(cleaned,legacy)["shot_durations"]
    plan=client.post("/api/scripts/risk/plan",json={"json":board,"warnings":legacy})
    assert plan.get_json()["model"] is None and not plan.get_json()["duration"]["shot_durations"]


def test_speech_style_overlaps_but_travel_and_pauses_do_not():
    from copy import deepcopy
    shot=phone_call()["shots"][1]
    assert production_review.estimate(shot)==pytest.approx(17/5.5+0.4)
    for text in ("沉默片刻，再用普通话回答","转身轻声回答","拿起电话","走到窗边"):
        moved=deepcopy(shot)
        moved["events"][2]["text"]=text
        assert production_review.estimate(moved)==pytest.approx(17/5.5+0.4+1.2)
    shot["events"][2]["character"]="character_1"
    assert production_review.estimate(shot)==pytest.approx(17/5.5+0.4+1.2)


def test_close_finish_is_a_listening_note_not_an_automatic_extension(monkeypatch):
    base = contract.validate_v2(phone_call())
    monkeypatch.setattr(production_review, "estimate", lambda *args: 5.8)
    review = production_review.review(base)
    assert not review["warnings"]
    assert any("回听" in n for n in review["notes"])
    stale = ["scene_01 · speech and action budget too tight for a slow delivery"]
    assert not riskfix.duration_plan(base, stale)["shot_durations"]


def test_punctuation_and_long_turns_do_not_force_script_edits():
    notes = ["原有提示", "scene_01 · shouting delivery measured ~2.5 chars/s",
             "scene_01 · long same-speaker burst, final-line lip-drift risk"]
    assert production_review.draft_notes(notes) == ["原有提示"]


def test_shared_sample_can_finish_a_line_across_an_implicit_camera_boundary(monkeypatch):
    from test_structured_revision import a, b, c, d, board
    from webapp.services import director
    sample = director.apply(contract.validate_v2(board([a,b,c,d])), {"starts":[1,3]})
    draft = script_application.describe(sample)
    assert len(draft["acts"]) == 1
    first, second = sample["shots"]
    needs = {first["id"]: first["duration_seconds"] + 0.8, second["id"]: second["duration_seconds"] - 1}
    monkeypatch.setattr(production_review, "estimate", lambda shot, *args: needs[shot["id"]])
    assert not production_review.review(sample)["warnings"]
    second["connection"] = dict(mode="hard_cut", reason="独立画面")
    assert any("scene_01" in w for w in production_review.review(sample)["warnings"])


def test_times_are_flagged_for_listening_without_rewriting_the_script():
    from webapp.services.script_delivery import delivery
    draft = script_application.describe(phone_call())
    event = draft["script"]["shots"][0]["events"][1]
    event["text"] = "凌晨5点16分。"
    assert any(c["code"] == "spoken_time" for c in delivery(draft)["checks"])
    assert event["text"] == "凌晨5点16分。"


def test_identical_voice_files_are_detected_across_roles_and_overrides(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "library_dir", lambda: str(tmp_path))
    for name, audio in [("成人甲", b"same"), ("成人乙", b"same"), ("替补", b"other")]:
        folder = tmp_path / "characters" / name / "audio"
        folder.mkdir(parents=True)
        (folder / "01.wav").write_bytes(audio)
    draft = script_application.describe(phone_call())
    def bind(role, name, **scope):
        return dict(kind="voice", slot_id="voice:"+name, role_id=role, status="ready",
                    source=dict(kind="character", name=name, index=0), **scope)
    draft["bindings"] = [bind("character_1","成人甲"),bind("character_2","成人乙")]
    warning, = production_review.shared_voice_notes(draft)
    assert "成人甲" in warning and "成人乙" in warning
    draft["bindings"].append(bind("character_2","替补",shot_id="scene_02"))
    assert not production_review.shared_voice_notes(draft)
    draft["bindings"][-1]["status"] = "skipped"
    assert not production_review.shared_voice_notes(draft)


def test_second_cut_needs_only_net_frames_and_does_not_move_other_shots():
    board=phone_call()
    for ev in board["shots"][1]["events"][::2]:
        ev["text"]="走到窗边"
    board["source_script"]="\n".join(f"{e['character']} {e['type']}：{e['text']}"
                                     for s in board["shots"] for e in s["events"])
    result=library.validate_storyboard(board)
    assert result["ok"], result["errors"]
    assert len(result["warnings"])==1 and "5.88" in result["warnings"][0]
    fixed=riskfix.fix_all(board,result["warnings"],revise=lambda *_:pytest.fail("arithmetic only"))
    updated=library.validate_storyboard(fixed["json"])
    assert not updated["warnings"]
    assert [round(s["duration_seconds"]*24) for s in updated["json"]["shots"]]==[141,158,141]
    assert updated["delivered_frames"]==440
