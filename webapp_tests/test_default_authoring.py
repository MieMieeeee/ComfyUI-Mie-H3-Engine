"""The normal authoring path must reach production without optional model passes."""
import json

import pytest

from webapp.services import intake, material, story_outline


def test_counter_combines_direction_and_timing_without_reroll(client, monkeypatch):
    line = "两个红豆派 快点我赶时间"
    reading = material.merge(dict(lines=[dict(speaker="大姐", text=line, locked=True)]), [line])
    design = dict(acting="抢着说", atmosphere="柜台暖光", focus="先看顾客", framing="medium_shot")
    cast = dict(roles=[dict(name="顾客"), dict(name="大姐")], setting="柜台",
                scenes=[dict(name="柜台", en="Bakery counter", blocking={"顾客":"柜台前"})],
                direction=design)
    events = [dict(type="action", actor="大姐", text="探身越过顾客指向柜台"),
              dict(type="dialogue", actor="大姐", text=line)]
    calls = []

    class Model:
        def invoke(self, messages, **kwargs):
            calls.append(messages[0]["content"])
            assert len(calls) <= 2, "valid story sent for redundant verification or position repair"
            return json.dumps(cast if len(calls) == 1 else dict(events=events, timing={"join_previous":[2]}))

    monkeypatch.setattr(intake, "_connector", Model)
    turn = dict(role="user", content=line, reading=reading, performance=dict(direct=True))
    response = client.post("/api/scripts/chat", json=dict(mode="synopsis", arrange_beats=True, messages=[turn]))
    assert response.status_code == 200, response.json
    outline = response.json["outline"]
    assert outline["events"] == events
    assert outline["direction"] == design
    assert set(outline["scenes"][0]["blocking"]) == {"顾客","大姐"}
    assert len(set(outline["event_beats"].values())) == 1
    assert len(calls) == 2


def test_neutral_position_never_brings_back_a_departed_actor():
    roles = [dict(name="顾客", presence="on_screen")]
    events = [dict(type="exit", actor="顾客", text="离开"),
              dict(type="action", actor="顾客", text="点头")]
    places = [dict(name="餐厅", blocking={"顾客":"前排"})]
    with pytest.raises(ValueError, match="尚未进入"):
        story_outline._stage(roles, events, places, encode_arrivals=True)


@pytest.mark.parametrize("case, count", [("counter",5), ("fish-slow",1), ("chat",1), ("frog",1)])
def test_auto_shots_match_production_visits(case, count):
    from test_story_cases import load_board
    from webapp.services import director, script_application
    from mie_craft.script import contract
    board = load_board(case)
    events = [e for s in board["shots"] for e in s["events"]]
    board["shots"] = [dict(events=events, id="scene_01", duration_seconds=1)]
    slow = ["event_001", "event_002"] if case == "fish-slow" else []
    director.plan_visits(board, {}, slow)
    board = contract.validate_v2(board)
    acts = script_application.describe(board)["acts"]
    assert len(acts) == len(board["shots"]) == count
    assert [e for s in board["shots"] for e in s["events"]] == events
    for act, shot in zip(acts, board["shots"], strict=True):
        assert act["duration_seconds"] == pytest.approx(shot["duration_seconds"], abs=.001)
    if case == "counter":
        assert acts[1]["scene_id"] == acts[3]["scene_id"] != acts[2]["scene_id"]


def test_auto_budget_protects_explicit_cut_and_sustained_beats():
    from webapp.services import director
    from test_story_cases import load_board
    board = load_board("chat")
    events = [dict(id=f"event_{i:03d}", type="action", character="character_1", text="抬头")
              for i in range(1, 33)]
    board.update(shots=[dict(events=events, id="scene_01", duration_seconds=1)],
                 event_beats={e["id"]:f"b{i}" for i,e in enumerate(events)},
                 sustained_actions={"event_006":"event_008"}, beat_pauses={})
    director.plan_visits(board, {"d1":11}, [])
    assert len(board["shots"]) == 3
    assert board["shots"][1]["events"][0]["id"] == "event_011"
    assert all(s["duration_seconds"]*24 <= 362 for s in board["shots"])
    assert any({"event_006","event_007","event_008"} <= {e["id"] for e in s["events"]} for s in board["shots"])


def test_camera_and_voice_do_not_delegate_segmentation(monkeypatch):
    from webapp.services import autodraft
    note = "大鱼眨眼时切到特写"
    intent = material.merge(dict(lines=[],directives=[dict(kind="camera", evidence=note)]), [note])
    class Model:
        def invoke(self, messages, **options):
            data = json.loads(messages[1]["content"])
            assert note in str(data) and "asset_header" not in data
            return json.dumps(dict(visible_state="An underwater reef.", setting="",
                directions={"event_002":"Character 1 blinks."}, voices={"character_1":"deep voice"},
                casting_defaults=dict(character_1=dict(appearance="大鱼",appearance_en="a large fish")),
                cuts=[dict(event=2,framing="close_up")], shots=[]))
    monkeypatch.setattr(autodraft, "_connector", Model)
    result = autodraft.storyboard_script([dict(name="大鱼",voice="低沉")],
        [dict(role=0,type="dialogue",text="等一下。"), dict(role=0,type="action",text="眨眼")],
        author_intent=intent)
    board = result["json"]
    assert board["execution"]["voices"]["character_1"]=="deep voice"
    assert len(board["shots"])==1
    assert board["shots"][0]["camera_cuts"]==[dict(before_event="event_002",framing="close_up")]


def test_recommended_board_only_requests_visual_fields(client, monkeypatch):
    from webapp.services import autodraft
    who, phrase = "提问者", "哈？"
    draft = dict(roles=[dict(name=who)], setting="室内", language="zh",
                 intent=material.merge(dict(lines=[dict(speaker=who,text=phrase)]),[phrase]),
                 scenes=[dict(name="室内",en="Living room",blocking={who:"左侧"},blocking_en={who:"left"})],
                 events=[dict(actor=who,type="action",text="抬头"),
                         dict(actor=who,type="dialogue",text=phrase)])
    calls = []

    class Model:
        def invoke(self, messages, **options):
            data = json.loads(messages[1]["content"])
            calls.append(data)
            assert "asset_header" not in data and "locked_events" not in data
            return json.dumps(dict(visible_state="A table.", setting="Character 1 on the left.",
                                   directions={"event_001":"Character 1 looks up.", "event_002":"Extra speech."},
                                   shots=[], events=[], casting_defaults=dict(character_1=dict(
                                       appearance="成人",appearance_en="adult",voice="低音",voice_en="low voice"))))

    monkeypatch.setattr(autodraft, "_connector", Model)
    response = client.post("/api/scripts/auto", json=dict(mode="outline",outline=draft))
    assert response.status_code == 200, response.json
    board = response.json["json"]
    assert len(calls) == len(board["shots"]) == 1
    assert [e["text"] for e in board["shots"][0]["events"]] == ["抬头",phrase]
    assert "looks up" in board["execution"]["directions"]["event_001"]
    assert set(board["execution"]["directions"]) == {"event_001"}


def test_recommended_board_logs_json_retry_as_second_attempt(client, monkeypatch, tmp_path):
    import sqlite3
    from webapp.services import autodraft
    line = dict(actor="甲", type="dialogue", text="您好。")
    draft = dict(roles=[dict(name="甲")], events=[line], setting="室内", language="zh",
                 intent=material.merge(dict(lines=[]), ["打招呼"]),
                 scenes=[dict(name="家", en="Living room", blocking={"甲":"左侧"}, blocking_en={"甲":"left"})])
    replies = iter(["{", json.dumps(dict(visible_state="A table.", setting="Character 1 on the left.")), "{}"])

    class Model:
        def invoke(self, *args, **options):
            return next(replies)

    monkeypatch.setattr(autodraft, "_connector", Model)
    response = client.post("/api/scripts/auto", json=dict(mode="outline", outline=draft))
    assert response.status_code == 200, response.json
    with sqlite3.connect(tmp_path / "story-diagnostics.sqlite3") as db:
        result = db.execute("select attempt from story_steps where trace=? and event='planned'",
                            (response.headers["X-Story-Trace"],)).fetchone()
    assert result == (2,)


def test_local_revision_retains_cast_and_pauses_with_two_calls(client, monkeypatch):
    prior = dict(roles=[dict(name="小鱼")], scenes=[dict(name="海底", en="Ocean",blocking={"小鱼":"左侧"})],
                 setting="海底", intent=material.merge({"lines":[]},["一条小鱼"]),
                 events=[dict(actor="小鱼",type="dialogue",text="哦，酱，我造了！")],
                 event_beats={"event_001":"b1"}, beat_pauses={"b1":1.5}, slow_events=["event_001"])
    prior["intent"]["identity_cues"] = {"小鱼":"自述是幼鱼"}
    cue = "小鱼听完之后摆摆尾巴"
    movement = dict(actor="小鱼", type="action", text="摆摆尾巴")
    turns = [dict(role="user",content="一条小鱼"),dict(role="assistant",content="好的",outline=prior),
             dict(role="user",content=cue)]
    steps = iter([dict(reuse_cast=True,directives=[dict(kind="action",evidence=cue)]),
                  dict(changes=[dict(event=1,after=[movement])],timing=dict(join_previous=[]))])

    class Model:
        def invoke(self, messages, **options):
            return json.dumps(next(steps))

    monkeypatch.setattr(intake,"_connector",Model)
    args = dict(mode="synopsis",messages=turns,arrange_beats=True)
    first = client.post("/api/scripts/chat",json=dict(args,phase="understand")).json
    turns[-1].update(reading=first["material"],reuse_cast=first.get("reuse_cast"))
    result = client.post("/api/scripts/chat",json=args)
    assert result.status_code == 200, result.json
    draft = result.json["outline"]
    assert draft["scenes"] == prior["scenes"]
    assert draft["events"] == prior["events"]+[movement]
    assert draft["beat_pauses"] == prior["beat_pauses"]
    assert draft["slow_events"] == prior["slow_events"]
    assert "reuse_cast" not in draft["intent"]
    assert draft["intent"]["identity_cues"] == prior["intent"]["identity_cues"]
    assert next(steps, None) is None


def test_reuse_scene_copies_the_set_but_not_the_previous_reaction():
    from test_author_review import counter_story
    story = counter_story()
    source = story["events"][6]["staging"]
    source.update(blocking={"顾客":"正中"},blocking_en={"顾客":"center"})
    after = dict(actor="顾客", type="thought", text="啊，这么多啊，怎么办？哈~！有了",
                 during=dict(text="瞪大眼睛",en="widening eyes"))
    story["events"].append(after)
    story["intent"] = material.merge(dict(lines=[]), ["柜台"])
    story["scenes"] = [dict(name="点餐柜台", en="Counter",blocking={r["name"]:"在场" for r in story["roles"]})]
    story["events"][9]["staging"] = dict(source,place="另一空间",scene="金色布景",scene_en="Golden stage.",
                                         resume="转身看大姐",resume_en="Turning at the counter.")
    class Model:
        def invoke(self, messages, **options):
            return json.dumps(dict(changes=[],reuse_scenes={"10":2}))
    turns = [dict(content="柜台"),dict(outline=story),
             dict(content="第四幕的场景与第2幕的要一致",reading=story["intent"],reuse_cast=True)]
    result = story_outline.write(Model(),turns)["outline"]["events"]
    assert result[9]["staging"]["scene"] == source["scene"]
    assert result[9]["staging"]["place"] == source["place"]
    assert result[9]["staging"]["resume"] == "转身看大姐"
    assert result[9]["during"] == after["during"]
    assert "performance" not in result[9]["staging"]
    assert result[6]["staging"]["performance"] == source["performance"]

def test_cast_repair_and_listener_survive_pie_submission(client, monkeypatch):
    from webapp.services import autodraft, script_application as app
    from tela_production import compile_application
    roles = ["排队顾客", "插队大姐", "服务员"]
    lines = [dict(speaker=roles[i],listener=roles[j],text=t) for i,j,t in [
        (2,1,"不好意思 是这位女士先来的 请您排队"), (0,1,"听见没有还有这么多急什么")]]
    intent = material.merge(dict(lines=lines,viewpoint="排队顾客自述",
                                 identity_cues={"排队顾客":"服务员称其为这位女士"}),[l["text"] for l in lines])
    draft = dict(roles=[dict(name=r) for r in roles], setting="柜台", language="zh", intent=intent,
                 scenes=[dict(name="柜台",en="Bakery",blocking=dict.fromkeys(roles,"柜台前"),
                              blocking_en=dict.fromkeys(roles,"at counter"))],
                 events=[dict(actor=l["speaker"],type="dialogue",text=l["text"]) for l in lines])
    calls = []
    class Model:
        def invoke(self, messages, **options):
            data = json.loads(messages[1]["content"])
            calls.append(data)
            if len(calls)==2:
                return json.dumps(dict(character_1=dict(voice="清亮女声",voice_en="clear female voice")))
            return json.dumps(dict(visible_state="A counter.",setting="Bakery.",casting_defaults={
                "character_1":dict(appearance="女顾客",appearance_en="A female customer"),
                "character_2":dict(appearance="大姐",appearance_en="A middle-aged woman"),
                "character_3":dict(appearance="店员",appearance_en="A clerk",voice="低音",voice_en="low voice")}))
    monkeypatch.setattr(autodraft,"_connector",Model)
    response=client.post("/api/scripts/auto",json=dict(mode="outline",outline=draft))
    assert response.status_code==200,response.json
    assert len(calls)==2
    assert calls[0]["cast_context"]["viewpoint"]=="排队顾客自述"
    assert calls[0]["cast_context"]["identity_cues"]=={"排队顾客":"服务员称其为这位女士"}
    assert calls[0]["cast_context"]["lines"][-1]["listener"]=="插队大姐"
    assert list(calls[1]["required"])==["character_1"]
    board=response.json["json"]
    assert board["execution"]["voices"]["character_1"]=="clear female voice"
    board["name"]="pie-listener"
    saved=client.post("/api/scripts",json=dict(json=board,authoring=dict(intent=intent),on_exists="create"))
    assert saved.status_code in (200,201),saved.json
    plan=client.get("/api/script-applications/pie-listener").json
    assert plan["authoring"]["intent"]["identity_cues"]==intent["identity_cues"]
    doc=app.handoff(plan)
    assert doc["acts"][0]["listeners"]["event_002"]=="character_2"
    assert "speaks to Character 2" in str(compile_application(doc).plan["shots"][0]["prompt"])
    plan["authoring"]["intent"]["lines"][-1]["text"]="已经修改"
    assert "event_002" not in app.handoff(plan)["acts"][0].get("listeners",{})

def test_listener_never_guessed_for_ambiguous_replies():
    from webapp.services.script_application import _listeners
    roles = [dict(id=f"character_{i}", name=name) for i, name in enumerate("甲乙丙", 1)]
    events = [dict(id=str(i), character="character_1", type="dialogue", text="好") for i in range(2)]
    lines = [dict(speaker="甲", listener=name, text="好") for name in "乙丙"]
    draft = dict(script=dict(roles=roles,shots=[dict(events=events)]),authoring=dict(intent=dict(lines=lines)))
    assert _listeners(draft) == {}
    lines[1]["listener"] = "乙"
    assert _listeners(draft) == {"0":"character_2","1":"character_2"}
    draft["script"]["thought_staging"] = {"0":{"mode":"fantasy"}}
    assert _listeners(draft) == {}
    assert material.checked(dict(directives=[],lines=[dict(lines[0],id="l1",listener="乙（我）")]))["lines"][0]["listener"]=="乙"

def test_cast_context_limits_duplicate_text_only():
    from webapp.services.autodraft import _cast_context
    line = dict(speaker="甲",listener="乙",text="很长的对白"*100)
    brief = _cast_context(dict(lines=[line]))["lines"][0]
    assert brief["listener"] == "乙" and len(brief["text"]) <= 80
    assert len(line["text"]) == 500
