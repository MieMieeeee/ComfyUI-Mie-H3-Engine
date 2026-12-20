"""Offline review from confirmed beats to production JSON."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from mie_craft.script import contract
from tela_production import compile_application

from test_production_review import phone_call
from test_structured_revision import a, b, board, c, d
from webapp.services import autodraft, director, script_application, story_revision


def _story(asset):
    return {**{k: v for k, v in asset.items() if k not in {"shots", "camera", "target_duration_seconds"}},
            "events": [e for s in asset["shots"] for e in s["events"]]}


@pytest.mark.parametrize("plan", [
    {"edits": [{"event": 2, "text": "改词"}]}, {"rewrite": True},
    {"visits": []}, {"camera": {"framing": "close_up", "name": "改名"}},
    {"cuts": [{"event": 2, "framing": "close_up", "text": "改词"}]},
    {"timing": [{"shot": True, "seconds": 2}]}, {"timing": [{"shot": 1, "seconds": 0.1}]},
    {"starts": [1, 3, 3]}, {"starts": [1]}, {"starts": [2, 5]},
    {"cuts": [{"event": 1, "framing": "wide_shot"}]},
])
def test_director_rejects_rewrites_bad_scope_and_invalid_timing(plan):
    base = contract.validate_v2(phone_call())
    original = deepcopy(base)
    with pytest.raises(ValueError):
        director.apply(base, plan)
    assert base == original


def test_generated_fantasy_does_not_inherit_counter_picture():
    source = board([a,b,c,d])
    source.update(timing_mode="net_v1", thought_staging={
        "event_002":dict(mode="fantasy", character="character_2", place="空地", blocking={"人物B":"正中"},
                         scene="空地上。",scene_en="Empty space.", resume="柜台前。",resume_en="At the counter.")})
    source = director.apply(source, {"starts":[1,2,3]})
    source["shots"][1]["connection"] = dict(mode="video_only",reason="误连")
    revised = autodraft._group_short_visits(source)
    assert revised["shots"][1]["connection"]["mode"] == "hard_cut"
    assert source["shots"][1]["connection"]["mode"] == "video_only"


def test_fantasy_light_change_waits_for_its_line_and_does_not_follow_return():
    source = board([a, "人物B：怎么办？", "人物B：有了！", d])
    stage = dict(mode="fantasy", character="character_2", place="蓝幕", blocking={"人物B":"正中"},
                 blocking_en={"人物B":"at center"},scene="冷蓝色幕布垂下。",scene_en="Cold blue curtains hang overhead.",
                 resume="回到室内。", resume_en="Back indoors.")
    source.update(timing_mode="net_v1", thought_staging={
        "event_002":dict(stage,performance="低下头。",performance_en="Character 2 looks down."),
        "event_003":dict(stage,performance="抬起头，暖光照进来。",
                         performance_en="Character 2 lifts their head as amber light breaks through.")})
    draft = script_application.describe(director.apply(source, {"starts":[1,2,4]}))
    script_application._fill(draft, {}, {})
    shots = compile_application(script_application.handoff(draft)).plan["shots"]
    first, fantasy, last = [" ".join(s["prompt"]) for s in shots]
    assert "backdrop unchanged" not in fantasy
    assert fantasy.index("Cold blue curtains") < fantasy.index("怎么办？") < fantasy.index("amber light") < fantasy.index("有了！")
    assert fantasy.count("amber light")==1 and "amber light" not in first+last


def test_scoped_director_retains_silence_and_all_other_shots():
    base = contract.validate_v2(phone_call())
    for plan in ({"camera": {"movement": "gentle_follow"}}, {"starts": [1, 3, 7]},
                 {"cuts": [{"event": 8, "framing": "close_up"}]}, {"timing": [{"shot": 1, "seconds": 6}]}):
        with pytest.raises(ValueError):
            director.apply(base, plan, "scene_02")
    result = story_revision.revise(base, {"target":"scene_02","director_plan":{
        "cuts": [{"event": 6, "framing": "close_up"}], "timing": [{"shot": 2, "seconds": 7.3}]}})["json"]
    assert _story(base) == _story(result)
    assert result["shots"][::2] == base["shots"][::2]
    assert result["shots"][1]["duration_seconds"] == 175/24
    draft = script_application.describe(result)
    script_application._fill(draft, {}, {})
    production = compile_application(script_application.handoff(draft))
    assert "close up" in str(production.plan["shots"][1])
    assert production.audit[2]["silent"] == ["character_2"]


def test_locked_model_retry_never_regenerates_even_with_string_consent(monkeypatch):
    calls = []
    answers = iter([{"rewrite": True}, {"edits": [{"event": 1, "remove": True}]},
                    {"camera": {"movement": "gentle_follow"}}])

    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages)
            return json.dumps(next(answers))

    monkeypatch.setattr(autodraft, "_connector", Connector)
    base = contract.validate_v2(phone_call())
    result = story_revision.revise(base, {"edit_story": "true", "instruction":"跟拍"})["json"]
    assert len(calls) == 3 and all(m[0]["content"] == director.SYSTEM for m in calls)
    assert _story(result) == _story(base)
    assert result["camera"]["movement"] == "gentle_follow"


@pytest.mark.parametrize("starts", [None, [1, 2, 3, 5, 6]])
def test_discussed_speaker_cuts_stay_inside_one_shot(monkeypatch, starts):
    base = board(["人物A：我不要了。", "人物B：已经在做了。", "人物A：好吧。",
                  "人物A：换个菜。", "人物B：好。", "人物A：那我不要了。"])
    base["target_duration_seconds"] = base["shots"][0]["duration_seconds"] = 311 / 24
    base["timing_mode"] = "net_v1"
    base = contract.validate_v2(base)
    plan = {"cuts": [{"event": i, "framing": "medium_close_up"} for i in [1, 2, 3, 5, 6]]}
    if starts:
        plan["starts"] = starts
        plan["camera"] = {"framing": plan["cuts"].pop(0)["framing"]}
    calls = []
    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages)
            return json.dumps(plan)
    monkeypatch.setattr(autodraft, "_connector", Connector)
    result = story_revision.revise(base, {"turns": [
        {"role": "user", "content": "人说话时切向说话人"},
        {"role": "assistant", "content": "同场交替中近景，第三、四句保持同一个人。"}]})["json"]
    assert len(calls) == 1
    assert _story(result) == _story(base)
    assert len(result["shots"]) == 1 and result["shots"][0]["duration_seconds"] == 311 / 24
    assert result["camera"]["framing"] == "medium_close_up"
    assert [c["before_event"] for c in result["shots"][0]["camera_cuts"]] == [
        "event_002", "event_003", "event_005", "event_006"]
    draft = script_application.describe(result)
    script_application._fill(draft, {}, {})
    shots = compile_application(script_application.handoff(draft)).plan["shots"]
    assert len(shots) == 1
    prompt = "\n".join(shots[0]["prompt"])
    assert prompt.count("[Shot ") == 5
    for n, actor in enumerate([1, 2, 1, 2, 1], 1):
        assert f"[Shot {n}] medium close up of Character {actor}," in prompt


def test_director_keeps_real_splits_and_rejects_ambiguous_openings():
    base = contract.validate_v2(board([a,b,c,d]))
    cuts = [{"event": 2, "framing": "close_up"}]
    result = director.apply_suggestion(base, {"starts": [1, 3], "cuts": cuts})
    assert [len(s["events"]) for s in result["shots"]] == [2, 2]
    assert result["shots"][0]["camera_cuts"][0]["before_event"] == "event_002"
    with pytest.raises(ValueError, match="同时"):
        director.apply_suggestion(base, {"starts": [1, 2], "cuts": cuts,
                                        "timing": [{"shot": 2, "seconds": 6}]})
    with pytest.raises(ValueError, match="开场景别不一致"):
        director.apply_suggestion(base, {"camera": {"framing": "wide_shot"},
                                        "cuts": [{"event": 1, "framing": "close_up"}]})
    with pytest.raises(ValueError):
        director.apply_suggestion(result, {"cuts": [{"event": 3, "framing": "close_up"}]}, "scene_02")


def test_offscreen_dialogue_never_becomes_a_close_up_subject():
    base = deepcopy(board([a,b,c,d]))
    base["roles"][1].update(presence="off_screen", initially_visible=False, position="none")
    base["execution"]["visible_state"] = "Character 1 sits on a sofa."
    base = contract.validate_v2(base)
    result = director.apply_suggestion(base, {"cuts": [{"event": 2, "framing": "close_up"}]})
    draft = script_application.describe(result)
    script_application._fill(draft, {}, {})
    shot, = compile_application(script_application.handoff(draft)).plan["shots"]
    assert "[Shot 2] close up," in "\n".join(shot["prompt"])


def test_story_request_prompts_unlock_in_one_call(monkeypatch):
    calls = []
    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages)
            return '{"blocked":"story"}'
    monkeypatch.setattr(autodraft, "_connector", Connector)
    with pytest.raises(ValueError, match="返回剧情"):
        story_revision.revise(phone_call(), {"instruction":"把最后一句改成再见"})
    assert len(calls) == 1


def test_regroup_only_preserves_text_and_order():
    base = contract.validate_v2(board([a,b,c,d]))
    result = director.apply(base, {"starts": [1, 2, 4], "cuts": [{"event":3,"framing":"close_up"}]})
    assert _story(result) == _story(base)
    assert [len(s["events"]) for s in result["shots"]] == [1,2,1]
    assert result["shots"][1]["camera_cuts"] == [{"before_event":"event_003","framing":"close_up"}]
    merged = director.apply(result, {"starts":[1]})
    assert len(merged["shots"]) == 1 and _story(merged) == _story(base)


def test_red_bean_five_acts_keep_locations_and_dialogue():
    path = Path(__file__).resolve().parents[1] / "webapp/examples/red_bean.application.json"
    base = contract.validate_v2(json.loads(path.read_text(encoding="utf8"))["script"])
    result = director.apply(base, {"camera":{"framing":"wide_shot"}})
    assert _story(base) == _story(result)
    draft = script_application.describe(result)
    script_application._fill(draft, {}, {})
    production = compile_application(script_application.handoff(draft))
    assert len(production.plan["shots"]) == 5
    assert all("wide shot" in str(s) for s in production.plan["shots"])


def test_same_room_implicit_shots_share_a_sample_through_confirmation(client):
    base = contract.validate_v2(board([a,b,c,d]))
    updated = director.apply(base, {"starts":[1,3]})
    assert "connection" not in updated["shots"][1]
    assert "同场多个分镜默认省略 connection" in director.PLANNER_CONNECTIONS
    assert client.post("/api/scripts",json={"json":updated}).status_code in (200,201)
    url = "/api/script-applications/"+updated["name"]
    data = client.get(url).get_json()
    assert [act["shot_ids"] for act in data["acts"]] == [["scene_01","scene_02"]]
    assert data["acts"][0]["duration_seconds"] == pytest.approx(sum(s["duration_seconds"] for s in updated["shots"]))
    assert client.post(url,json=dict(revision=data["revision"],board_hash=data["board_hash"],
                                     action="confirm")).status_code == 200
    reopened = client.get(url).get_json()
    assert reopened["confirmed"]
    shot, = compile_application(script_application.handoff(reopened)).plan["shots"]
    assert shot["length"] <= 362
    prompt = "\n".join(shot["prompt"])
    assert "[Shot 1]" in prompt and "[Shot 2]" not in prompt
    for event in base["shots"][0]["events"]:
        assert prompt.count(event["text"]) == 1
    # Changing framing during the first shot still requires a return to the
    # default setup at the beginning of the second.
    app = script_application.handoff(reopened)
    app["script"]["shots"][0]["camera_cuts"] = [{"before_event":"event_002","framing":"close_up"}]
    shot, = compile_application(app).plan["shots"]
    assert "[Shot 3]" in "\n".join(shot["prompt"])


def test_sampling_budget_counts_history_and_protects_short_offscreen_questions():
    from tela_production.application import sampling_starts
    def line(i, frames, text):
        return dict(id=i, duration_seconds=frames/24,
                    events=[dict(type="dialogue", character="caller", text=text)])
    # Both pairs fit. Avoid starting the last sample on a short offscreen question.
    first, mid, last = line("a", 158, "开场。"), line("b", 124, "Wait, I'm not Chinese."), line("c", 124, "真的吗？")
    assert sampling_starts([first,mid,last], {"caller"}) == ["a","b"]
    end = line("end", 192, "收尾。")
    assert sampling_starts([first,end], set()) == ["a"]
    first["connection"] = dict(mode="audio_only")
    assert sampling_starts([first,end], set()) == ["a","end"]
    # Don't split an authored shot internally or shorten its duration.
    assert sampling_starts([line("long",481,"长对白。")], set()) == ["long"]


def test_over_budget_same_room_splits_at_rounds_without_changing_saved_act_ids():
    from webapp.services.script_delivery import delivery
    sample = board([a,b,c,d])
    sample["roles"] = deepcopy(sample["roles"])
    sample["roles"][0].update(presence="off_screen", initially_visible=False, position="none")
    rows = sample["shots"][0]["events"]
    sample["shots"] = [dict(id=f"scene_{i:02d}", duration_seconds=frames/24, events=events)
                       for i,(frames,events) in enumerate([(158,rows[:2]),(124,rows[2:3]),(124,rows[3:])],1)]
    sample.update(target_duration_seconds=406/24, timing_mode="net_v1")
    draft = script_application.describe(sample)
    assert [x["shot_ids"] for x in draft["acts"]] == [["scene_01"],["scene_02","scene_03"]]
    assert not any(c["code"]=="offscreen_opening" for c in delivery(draft)["checks"])
    assert len(script_application.describe(sample, legacy_groups=True)["acts"]) == 1
    assert sample["shots"][2]["events"][0]["text"] == "哈？"
    # An explicit cut stays put. A short off-screen opening followed by a
    # visible reply warrants review, not automatic dialogue rewriting.
    sample["shots"][1]["connection"] = dict(mode="hard_cut", reason="导演指定")
    sample["shots"][1]["events"], sample["shots"][2]["events"] = [rows[3]], [rows[2]]
    sample["shots"][1]["events"][0]["id"] = "event_003"
    sample["shots"][2]["events"][0]["id"] = "event_004"
    sample["source_script"] = "\n".join([a,b,d,c])
    flagged = delivery(script_application.describe(sample))["checks"]
    assert any(c["code"] == "offscreen_opening" and c["acts"] == [2] for c in flagged)


@pytest.mark.parametrize("mode", ["hard_cut","video_only","audio_only","audio_video"])
def test_same_room_connections_survive_save_and_reach_plan(client, mode):
    base = contract.validate_v2(board([a,b,c,d]))
    link = {"mode":mode,"reason":"导演指定的连接理由仅供审核"}
    updated = director.apply(base, {"starts":[1,3], "connections":[{"shot":2,"connection":link}]})
    assert _story(updated)==_story(base)
    saved = client.post("/api/scripts",json={"json":updated})
    assert saved.status_code in (200,201), saved.get_json()
    url = "/api/script-applications/"+updated["name"]
    data = client.get(url).get_json()
    assert len(data["acts"])==2 and data["recommendations"]=={"act_02":link}
    assert data["acts"][1]["transition"]==mode
    assert data["script"]["shots"][1]["connection"]==link
    plan = compile_application(script_application.handoff(data)).plan
    assert plan["shots"][1].get("continuation_mode","hard_cut")==mode
    assert link["reason"] not in str(plan)
    override = {} if mode!="hard_cut" else {"act_02":{"transition":"video_only"}}
    answer = client.post(url,json=dict(revision=data["revision"],board_hash=data["board_hash"],
                                       action="confirm",cuts=override))
    assert answer.status_code==200,answer.get_json()
    reopened = client.get(url).get_json()
    assert reopened["confirmed"] and reopened["acts"][1]["transition"]!=mode
    assert reopened["recommendations"]==data["recommendations"]
    assert reopened["script"]==data["script"]


def test_connections_are_scoped_and_exclude_render_parameters():
    base = contract.validate_v2(phone_call())
    link = dict(mode="audio_only",reason="电话那头的声音接着传来。")
    for index, decision in [(1,link),(3,link),(2,dict(link,mode="fade")),
                            (2,dict(link,reason=" ")),(2,dict(link,context_length=22))]:
        with pytest.raises(ValueError):
            director.apply(base,{"connections":[dict(shot=index,connection=decision)]},"scene_02")
    result=director.apply(base,{"connections":[dict(shot=2,connection=link)]},"scene_02")
    assert result["shots"][1]["connection"]==link
    assert result["shots"][::2]==base["shots"][::2]


def test_connection_rules_only_reach_planner_and_author_explicit_cut_wins():
    class Recorder:
        def invoke(self, messages, **kw):
            return messages[0]["content"]
    planner = autodraft._StoryboardConnector(Recorder())
    for mode in ("script","concept","revise","critic"):
        prompt = planner.invoke([dict(role="system",content="test"), dict(role="user",content=json.dumps({"mode":mode}))])
        assert (autodraft._VOICE_STAGING in prompt) == (mode != "critic")
        for choice in ("hard_cut","audio_only","video_only","audio_video"):
            assert (choice in prompt) == (mode!="critic")
    sample = phone_call()
    sample["roles"][0]["presence"]="off_screen"
    for s in sample["shots"]:
        for event in s["events"]:
            if event["type"]=="dialogue":
                event["character"]="character_1"
    sample["shots"][2]["connection"]={"mode":"hard_cut","reason":"旁白停下，刻意留白。"}
    director.complete_connections(sample)
    assert [s["connection"]["mode"] for s in sample["shots"][1:]]==["hard_cut","hard_cut"]
    sample["shots"][1]["connection"] = dict(mode="audio_only", reason="旁白跨切点不断句")
    director.complete_connections(sample)
    assert sample["shots"][1]["connection"]["mode"] == "audio_only"


def test_mirror_refresh_uses_planner_voice_rules_without_leaking_them_to_the_script():
    assert autodraft._VOICE_STAGING in autodraft._EXECUTION_SYSTEM
    source = phone_call()
    before = deepcopy(source)
    prompt = autodraft._mirror_prompt(source)
    assert source == before
    assert "presence" in prompt
    assert autodraft._VOICE_STAGING not in prompt


def test_planner_distinguishes_individual_reactions_from_a_shared_action():
    class Recorder:
        def invoke(self, messages, **kw):
            return messages[0]["content"]

    groups = {"a": ["character_3", "character_1"], "b": ["character_1", "character_2"]}
    request = dict(mode="script", confirmed_action_participants=groups,
                   required_plural_direction_starts={"b": "Character 1 and Character 2"})
    planner = autodraft._StoryboardConnector(Recorder())
    prompt = planner.invoke([dict(role="system", content="test"),
                             dict(role="user", content=json.dumps(request))])
    assert "Character 3 [individual action]. Character 1 [individual action]." in prompt
    assert "Character 2 [individual action]" not in prompt
