"""From author timing edits through V2 persistence and production compilation."""
import json

import pytest

from mie_craft.script import beats, contract
from tela_production import compile_application
from tela_production.application import timing_for_act
from test_structured_revision import a, b, board, c, d
from webapp.services import beat_edit, director, script_application, story_outline


def net():
    base = board(["人物A动作：举起电话", a, b, c])
    base.update(timing_mode="net_v1", event_beats={
        "event_001":"one", "event_002":"one", "event_003":"two", "event_004":"three"},
        sustained_actions={"event_001":"event_003"}, beat_pauses={"two":0.5})
    return contract.validate_v2(base)


@pytest.mark.parametrize("mode,h", [("hard_cut",0), ("video_only",22), ("audio_only",39), ("audio_video",39)])
def test_net_and_actual_grid_survive_save_and_reload(client, mode,h):
    base = net()
    plan = dict(starts=[1,3],connections=[dict(shot=2,connection=dict(mode=mode,reason="测试"))])
    updated = director.apply(base, plan)
    assert updated == contract.validate_v2(json.loads(json.dumps(updated)))
    res = client.post("/api/scripts",json={"json":updated})
    assert res.status_code in (200,201),res.get_json()
    app = client.get("/api/script-applications/"+updated["name"]).get_json()
    assert "script" in app, app
    assert app["script"] == updated
    result = compile_application(script_application.handoff(app))
    shots = result.plan["shots"]
    assert [s["context_length"] for s in shots] == [0,h]
    assert [s["length"] - s["context_length"] for s in shots] == contract.allocate_frames(updated)
    assert "At the same time" in str(shots[0]["prompt"])
    assert "Already in progress" in str(shots[1]["prompt"])
    assert str(shots).count("Hold for 0.5 seconds") == 1
    assert result.audit[0]["event_beats"] == {"event_001":"one","event_002":"one"}
    assert result.audit[1]["beat_pauses"] == {"two":0.5}
    assert result.audit[1]["raw_frames"] - h == result.audit[1]["delivered_frames"]
    with pytest.raises(ValueError, match="net_v1"):
        contract.to_runtime(updated)


def test_legacy_has_no_implicit_beats():
    base = contract.validate_v2(board([a,b,c,d]))
    assert "timing_mode" not in base
    assert "event_beats" not in base
    assert contract.to_runtime(base)


def test_budget_max_per_beat_and_pause_once():
    base = net()
    shot = base["shots"][0]
    before = contract.estimate_shot_seconds(shot, asset=base)
    base["event_beats"]["event_001"] = "new"
    assert contract.estimate_shot_seconds(shot, asset=base) == pytest.approx(before+0.5)
    base["beat_pauses"].clear()
    assert contract.estimate_shot_seconds(shot, asset=base) == pytest.approx(before)


@pytest.mark.parametrize("key,value", [
    ("beat_pauses", {"stale":1}), ("beat_pauses", {"one":True}),
    ("beat_pauses", {"two":float("nan")}), ("beat_pauses", {"two":-1}),
    ("sustained_actions", {"event_002":"event_003"}),
    ("sustained_actions", {"event_001":"event_100"}),
    ("event_beats", {"event_001":"a","event_004":"a"}),
    ("event_beats", {"event_001":"a","event_002":"a","event_003":"a"}),
])
def test_invalid_time_edits(key,value):
    base = net()
    base[key] = value
    with pytest.raises(ValueError):
        contract.validate_v2(base)


def test_sustain_cannot_survive_exit_or_departure_and_return():
    base = net()
    base["shots"][0]["events"][2].update(type="exit",character="character_1")
    with pytest.raises(ValueError,match="离场"):
        beats.validate(base)
    base = net()
    base["event_locations"] = {"event_001":{"name":"客厅"}, "event_003":{"name":"门外"},
                               "event_004":{"name":"客厅"}}
    base["sustained_actions"]["event_001"] = "event_004"
    with pytest.raises(ValueError,match="同幕"):
        beats.validate(base)


def test_camera_cannot_bisect_beat():
    for plan in [dict(starts=[1,2]), dict(cuts=[dict(event=2, framing="close_up")])]:
        with pytest.raises(ValueError):
            director.apply(net(), plan)


def test_shortening_a_location_keeps_the_camera():
    scene = "Before dawn on Jiefang Road; full stall, stove, griddle, food stacks and service counter; high-angle fixed CCTV wide shot."
    assert len(scene) > 120
    short = story_outline._english_location(scene)
    assert len(short) <= 120 and "high-angle fixed CCTV wide shot" in short


def test_named_fantasy_keeps_intervening_action_when_expression_changes():
    from tela_production.application import event_places
    stage = dict(mode="fantasy",place="空地",blocking={"甲":"正中"},scene="空地",scene_en="Empty background.")
    other = dict(stage, scene="空地上", resume="回到家里", performance="微笑")
    rows = [dict(type=t,actor="甲",text="原话",**({"staging":s} if s else {}))
            for t,s in [("thought",stage),("action",None),("thought",other),("dialogue",None)]]
    refs = story_outline._reading_refs(dict(events=rows,setting="客厅"))
    assert [r["幕"] for r in refs] == [2,2,2,2,3]
    board = dict(roles=[dict(id="a",name="甲")], thought_staging={"1":stage,"3":other},
                 shots=[dict(events=[dict(id=str(i),character="a",type="action" if i==2 else "dialogue")
                                     for i in range(1,5)])])
    assert [place["name"] for _,_,place,_,_ in event_places(board,dict(name="客厅"))] == ["空地"]*3+["客厅"]


def test_fantasy_split_preserves_words_and_returns_once():
    stage = dict(mode="fantasy",place="空地",blocking={"甲":"正中"},scene="空地上。",scene_en="Empty space.",
                 resume="回到家里。",resume_en="Home.",performance="皱眉。",performance_en="Character 1 frowns.")
    outline = dict(setting="家", roles=[dict(name="甲",presence="on_screen",initially_visible=True)],
                   events=[dict(type="action", actor="甲", text="望向窗外"),
                           dict(type="thought",actor="甲",text="怎么办？有了！", staging=stage),
                           dict(type="action", actor="甲", text="转身")])
    o = beat_edit.edit(outline,dict(op="pause",event=2,seconds=0.4))["outline"]
    change = dict(op="split_keep_text",event=2,parts=["怎么办？","有了！"],performances=[
        dict(performance="皱眉。",performance_en="Character 1 frowns."),
        dict(performance="眼睛一亮。",performance_en="Character 1 brightens.")])
    new = beat_edit.edit(o, change)["outline"]
    assert len(new["events"]) == 4 and len(o["events"]) == 3
    assert new["beat_pauses"] == {new["event_beats"]["event_003"]:0.4}
    assert [(r["幕"],r["拍"]) for r in story_outline._reading_refs(new)] == [
        (1,1),(2,1),(2,1),(2,2),(2,2),(3,1)]
    with pytest.raises(ValueError, match="逐字"):
        beat_edit.edit(o, dict(change,parts=["怎么办","有了！"]))


@pytest.mark.parametrize("context",[5,22,39,56,73])
def test_custom_history_round_trip(context):
    for frames in range(34,460,17):
        row = dict(id="act_02",transition="audio_only",duration_seconds=frames/24,context_length=context)
        assert timing_for_act(row,False)["length"] == frames+context


def test_indexed_evidence_is_recovered_only_from_the_right_turn(monkeypatch):
    from webapp.services import author_review
    from test_author_review import story
    import json

    history = [dict(role="user", content="点头。"), dict(role="assistant", outline=story()),
               dict(role="user", content="说原话。"), dict(role="assistant", outline=story())]
    replies = []
    class Connector:
        def invoke(self, messages, **kwargs):
            groups = json.loads(messages[1]["content"])["作者要求"]
            a, b = [g["要求"] for g in groups]
            replies.append(messages[-1]["content"])
            return json.dumps(dict(checks=[
                dict(event=1, status="ok", note="动作", evidence_id=a),
                dict(event=2, status="ok", note="保留原话", evidence_id=b if len(replies)>1 else "2-1")]))
    monkeypatch.setattr(author_review.autodraft,"_connector",Connector)
    report = author_review.story(story(), history)
    assert len(replies)==2 and report["checks"][1]["evidence_id"] in replies[1]
    assert [(r["turn"],r["evidence"]) for r in report["checks"]] == [(1,"点头。"),(2,"说原话。")]


def test_arranger_retries_overlapping_dialogue(monkeypatch):
    from test_author_review import responses
    plan = dict(roles=[dict(name=n,presence="on_screen",initially_visible=True) for n in ("甲","乙")],
                events=[dict(actor="甲",type="dialogue",text="真的吗？"),
                        dict(actor="乙",type="action",text="压低声音，笑着说"),
                        dict(actor="乙",type="dialogue",text="真的。")])
    replies = responses(monkeypatch, dict(join_previous=[2,3]), dict(join_previous=[3]))
    o = beat_edit.arrange(plan, [dict(role="user",content="两个人交谈")])
    assert len(replies) == 2
    assert list(o["event_beats"].values()) == ["b1","b2","b2"]


def test_word_rewrite_preserves_slow_speech_and_manual_pause():
    prior = dict(roles=[dict(name="小鱼")], events=[dict(actor="小鱼", type="dialogue", text="我造了！")],
                 event_beats={"event_001":"b1"}, beat_pauses={"b1":1.5}, slow_events=["event_001"])
    revised = dict(roles=prior["roles"], events=[dict(prior["events"][0], text="哦，酱，我造了！")])
    out = beat_edit.arrange(revised, [dict(outline=prior)], proposal=dict(join_previous=[]))
    assert out["slow_events"] == prior["slow_events"]
    assert out["beat_pauses"] == prior["beat_pauses"]


def test_deleted_sustain_end_keeps_candidate_and_unrelated_pause():
    rows = [dict(actor="甲", type="action", text="望着乙"),
            dict(actor="乙", type="dialogue", text="等一下！"),
            dict(actor="甲", type="dialogue", text="好。")]
    prior = dict(roles=[dict(name=n) for n in ("甲","乙")], events=rows,
                 event_beats={f"event_00{i}":f"b{i}" for i in (1,2,3)},
                 sustained_actions={"event_001":"event_002"}, beat_pauses={"b3":1.5})
    conflicts = []
    out = beat_edit.arrange(dict(roles=prior["roles"], events=rows[::2]), [dict(outline=prior)],
                            proposal=dict(join_previous=[]), conflicts=conflicts)
    assert "第1幕第2条" in conflicts[0]
    assert out["events"] == rows[::2] and out["beat_pauses"] == {"b3":1.5}
    assert not out["sustained_actions"] and prior["sustained_actions"]


def long_exchange():
    result=board(["人物A动作：探身叫住服务员","人物A：服务员，我的干锅牛蛙不要了。",
                  "人物B：已经在做了","人物A动作：视线下垂","人物A：好吧",
                  "人物A：服务员，把我的干锅牛蛙换成毛血旺吧。","人物B：好。",
                  "人物A动作：身体稍稍前倾","人物A：毛血旺还没做吧，那我不要了。","人物B动作：别开视线"])
    shot=result["shots"][0]
    result["target_duration_seconds"]=shot["duration_seconds"]=413/24
    for e in shot["events"]:
        if e["type"] == "dialogue":
            e["during"]=dict(text="朝对方点头",en="nodding")
    result.update(timing_mode="net_v1",event_beats={e["id"]:f"b{i}" for i,e in enumerate(shot["events"],1)})
    return contract.validate_v2(result)


def test_long_exchange_offers_verified_alternatives(client):
    base=long_exchange()
    report=client.post("/api/scripts/validate",json=dict(json=base)).json["delivery"]
    issue=next(c for c in report["checks"] if c["code"]=="frame_range")
    assert issue["frames"]==413
    assert {c["mode"] for c in issue["choices"]}=={"hard_cut","video_only"}
    for c in issue["choices"]:
        assert "好吧" in c["after"]
        response=client.post("/api/scripts/auto",json=dict(mode="revise",base_asset=base,
                             discussion=dict(director_plan=c["plan"])))
        assert response.status_code==200,response.json
        updated=response.json["json"]
        assert updated["shots"][1]["connection"]["mode"]==c["mode"]
        assert [e for s in updated["shots"] for e in s["events"]]==base["shots"][0]["events"]
        assert [n+beats.history(s,i) for i,(s,n) in enumerate(zip(updated["shots"],contract.allocate_frames(updated)))]==c["frames"]
        assert max(c["frames"])<=362
        assert abs(sum(contract.allocate_frames(updated))-413)<=8
        assert not any(i["code"]=="frame_range" for i in client.post("/api/scripts/validate",json=dict(json=updated)).json["delivery"]["checks"])


def test_choices_never_break_a_sustained_action(client):
    base=long_exchange()
    base["sustained_actions"]={"event_001":"event_010"}
    report=client.post("/api/scripts/validate",json=dict(json=base)).json["delivery"]
    assert not any(o["mode"]!="tight" for c in report["checks"] for o in c.get("choices",[]))


def test_keep_one_take_offered_only_when_the_performance_fits(client):
    base=long_exchange()
    for event in base["shots"][0]["events"]:
        event.pop("during",None)
    payload=dict(json=base)
    def choices():
        return [o for c in client.post("/api/scripts/validate",json=payload).json["delivery"]["checks"]
                for o in c.get("choices",[]) if o["mode"]=="tight"]
    assert choices()[0]["frames"]==[362]
    payload["slow_events"]=["event_006","event_009"]
    assert not choices()


def test_preflight_rejects_stale_renderer(monkeypatch):
    from webapp.services import application_render
    draft = script_application.describe(net())
    script_application._fill(draft, {}, {})
    content = script_application.handoff(draft)
    monkeypatch.setattr(application_render,"validate_for_segments",lambda *a:None)
    nodes = {"MieH3TelaScriptApplication":{}, "EmptyMiniMaxH3LatentAV":{}}
    for stage in ("first","second"):
        path = application_render.config.REPO_ROOT / "examples" / f"tela_segment_{stage}.api.json"
        nodes.update({n["class_type"]:{} for n in json.loads(path.read_text("utf8")).values()})
    with pytest.raises(ValueError, match="重启"):
        application_render.graph_for(content, "probe", nodes)
    nodes["MieH3TelaScriptApplication"]["description"] = "net_v1 h3_origin_v1"
    nodes["MieH3SegmentFirstPass"]["input"] = {"optional":{"require_origin":["BOOLEAN"]}}
    graph = application_render.graph_for(content, "probe", nodes)
    assert json.loads(graph["50"]["inputs"]["plan_json"]) == compile_application(content,base_seed=192614).plan


def test_enter_tag_in_action_is_rejected():
    with pytest.raises(ValueError, match="把类型写进"):
        story_outline.checked(dict(roles=[dict(name="甲",presence="on_screen",initially_visible=True)],
                                   events=[dict(actor="甲",type="action",text="enter：走到窗前")] ))


def test_standalone_action_can_finish_before_dialogue(monkeypatch):
    from test_author_review import responses
    plan = dict(roles=[dict(name="主持人", presence="on_screen", initially_visible=True)],
                events=[dict(actor="主持人",type="action",text="把收音机调低，再示意观众提高音量"),
                        dict(actor="主持人",type="dialogue",text="准备好了吗？")])
    calls = responses(monkeypatch, dict(join_previous=[]))
    result = beat_edit.arrange(plan, [dict(role="user",content="先招手再问话")])
    assert len(calls) == 1 and list(result["event_beats"].values()) == ["b1","b2"]
