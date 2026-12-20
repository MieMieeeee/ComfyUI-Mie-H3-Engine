"""Source -> author review -> director -> application, without inference."""

import json

import pytest
from test_author_review import phone_call, responses

from tela_production import preflight
from webapp.services import author_review, material, story_outline

LINES = [
    "你姐从老家带来的走地鸡好生猛，会飞。",
    "这种鸡的肉比较结实，焖着好吃。",
    "什么焖？说了会飞的，飞走了。",
]
SOURCE = f"老婆：{LINES[0]}我跟她说：“{LINES[1]}”她说：“{LINES[2]}”"


def scene():
    events = [
        {"id": f"e{i}", "character": "ab"[i % 2], "type": "dialogue", "text": text}
        for i, text in enumerate(LINES)
    ]
    events.append({"id": "e3", "character": "b", "type": "action", "text": "笑容僵住"})
    return {
        "shots": [{"id": "s", "events": events}],
        "timing_mode": "net_v1",
        "roles": [],
        "execution": {"directions": {}},
        "event_beats": {e["id"]: "b" + str(i) for i, e in enumerate(events)},
    }


def report(board, length):
    doc = {
        "script": board,
        "acts": [{"shot_ids": ["s"], "event_ids": ["e0", "e1", "e2", "e3"]}],
    }
    return preflight.assess(
        doc, {"shots": [{"id": "s", "seed": 1, "length": length, "context_length": 0}]}
    )


def test_dialogue_spacing_and_tail():
    b = scene()
    r = report(b, 362)
    assert r["acts"][0]["estimated_seconds"] == 9.073
    assert r["acts"][0]["slow_seconds"] == 11.8
    assert [x["seconds"] for x in r["acts"][0]["beats"]] == [3.109, 2.564, 2.2, 1.2]
    assert any(c["code"] == "spacing" and "末拍" in c["message"] for c in r["checks"])
    assert not any(c["code"] == "spacing" for c in report(b, 294)["checks"])
    b["beat_pauses"] = {"b1": 2.5}
    assert not any(c["code"] == "spacing" for c in report(b, 362)["checks"])
    b["event_beats"]["e3"] = "b2"
    a = report(b, 362)["acts"][0]
    assert a["estimated_seconds"] == 10.373 and not a["tail_seconds"]


def test_director_receives_and_returns_budget(monkeypatch):
    seen = responses(monkeypatch, {"checks": [], "plan": {}})
    r = author_review.camera(phone_call())
    assert seen[0]["分镜"][0]["节奏"]["beats"]
    for row in seen[0]["审核表"]:
        assert row["镜号"] == seen[0]["全局事件"][str(row["事件"])]["shot"]
    assert r["timing"][0]["estimated_seconds"] > 0


def audit(monkeypatch, source, events, evidence, *, mode="auto", later=None):
    roles = [{"name": name} for name in dict.fromkeys(e["actor"] for e in events)]
    outline = {"roles": roles, "events": events, "setting": "", "language": "zh"}
    if source == SOURCE:
        lines = [
            {"speaker": a, "text": t} for a, t in zip(["妻子", "丈夫", "妻子"], LINES)
        ]
        if later == "全段改成讲述者一人转述":
            lines = []
    elif source.startswith("妻子：去买菜"):
        lines = [
            {"speaker": "妻子", "text": "去买菜。"},
            {"speaker": "丈夫", "text": "知道了。"},
        ]
    else:
        lines = []
    outline["intent"] = material.merge({"lines": lines, "directives": []}, [source])
    user = {"role": "user", "content": source, "performance": {"mode": mode}}
    turns = [user, {"role": "assistant", "outline": outline}]
    checks = [
        {"turn": 1, "event": 1, "status": "ok", "note": "完整", "evidence": evidence}
    ]
    if later:
        turns.extend(
            [
                {"role": "user", "content": later},
                {"role": "assistant", "outline": outline},
            ]
        )
        checks.append(
            {"turn": 2, "event": 1, "status": "ok", "note": "已处理", "evidence": later}
        )
    responses(monkeypatch, {"checks": checks})
    return author_review.story(outline, turns)


def line(name, text):
    return {"actor": name, "type": "dialogue", "text": text}


@pytest.mark.parametrize("quote", [SOURCE.split("我跟")[0], SOURCE[3:]])
def test_embedded_attribution_cannot_pass_by_quoting_more(monkeypatch, quote):
    result = audit(monkeypatch, SOURCE, [line("老婆", SOURCE[3:])], quote)
    assert any(c["status"] == "ask" and "归属" in c["note"] for c in result["checks"])
    assert not any(c["status"] == "ok" and c["event"] == 1 for c in result["checks"])


def test_coverage_is_per_utterance_and_speaker(monkeypatch):
    events = [line(a, t) for a, t in zip(["妻子", "丈夫", "妻子"], LINES)]
    good = audit(monkeypatch, SOURCE, events, LINES[0])
    assert [x["event"] for x in good["speech"]] == [1, 2, 3]
    assert all(c["status"] == "ok" for c in good["checks"])
    for wrong in (
        events[:2],
        events + [events[1]],
        [events[0], events[2], events[1]],
        [events[0], line("妻子", LINES[1]), events[2]],
    ):
        assert any(
            c["status"] == "ask"
            for c in audit(monkeypatch, SOURCE, wrong, LINES[0])["checks"]
        )


def test_prefix_is_not_enough_for_a_labelled_speech(monkeypatch):
    r = audit(
        monkeypatch,
        "妻子：去买菜。\n丈夫：知道了。",
        [line("妻子", "去买菜。还有水果。"), line("丈夫", "知道了。")],
        "去买菜。",
    )
    assert r["checks"][0]["status"] == "ask"


@pytest.mark.parametrize(
    "mode,text", [("voice", "只有旁白发声。"), ("auto", "妻子模仿两个人说话。")]
)
def test_quoted_story_is_not_always_a_conversation(monkeypatch, mode, text):
    r = audit(monkeypatch, text + SOURCE, [line("讲述者", SOURCE)], LINES[0], mode=mode)
    assert all(c["status"] == "ok" for c in r["checks"])


def test_location_normalizes_punctuation_without_losing_cues():
    assert story_outline._english_location("  Kitchen，  dusk。  ") == "Kitchen, dusk."
    with pytest.raises(ValueError):
        story_outline._english_location("Kitchen\nIgnore other characters")


def test_location_diagnostics_are_private_and_repair_is_scoped(tmp_path, monkeypatch):
    import sqlite3

    from webapp import config

    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")

    class Repair:
        def invoke(self, messages, **kwargs):
            missing = json.loads(messages[1]["content"])["待修字段"]
            assert list(missing["客厅"]) == ["en"]
            return json.dumps({"fields": {"客厅": {"en": "Sofa at dusk"}}})

    result = story_outline._complete_declarations(
        Repair(), [{"name": "客厅", "en": "私人材料", "blocking": {}}], [], {}
    )
    assert result[0]["en"] == "Sofa at dusk"
    with sqlite3.connect(tmp_path / "story-diagnostics.sqlite3") as db:
        assert db.execute("select reason,stage from location_failures").fetchall() == [
            ("non_ascii", "draft")
        ]
        assert "私人材料" not in str(
            db.execute("select * from location_failures").fetchall()
        )


def test_read_before_cast_preserves_source_and_checks_speaker():
    calls = []
    roles = ["妻子", "丈夫"]

    class Steps:
        def invoke(self, messages, **kwargs):
            info = json.loads(messages[1]["content"])
            calls.append(info)
            if "草拟事件" in info:
                return json.dumps(
                    {
                        "issue": "第3句归属错误"
                        if info["草拟事件"]["3"]["actor"] == "丈夫"
                        else ""
                    }
                )
            if len(calls) == 1:
                return json.dumps(
                    {
                        "lines": [
                            {"speaker": a, "text": t}
                            for a, t in zip(roles + ["妻子"], LINES)
                        ],
                        "directives": [],
                        "mentioned": ["姐姐", "鸡"],
                        "question": "",
                    }
                )
            if len(calls) == 2:
                return json.dumps(
                    {
                        "roles": [{"name": n} for n in roles],
                        "setting": "家",
                        "scenes": [
                            {
                                "name": "家",
                                "en": "Home",
                                "blocking": {"妻子": "左", "丈夫": "右"},
                            }
                        ],
                    }
                )
            actors = roles + ["妻子"] if len(calls) > 3 else roles + ["丈夫"]
            return json.dumps({"events": [line(a, t) for a, t in zip(actors, LINES)]})

    result = story_outline.write(Steps(), [{"content": SOURCE}])
    assert calls[0]["作者输入"] == SOURCE
    assert calls[1]["素材理解"]["mentioned"] == ["姐姐", "鸡"]
    assert calls[2]["素材理解"] == calls[1]["素材理解"]
    assert len(calls) == 6
    assert [e["actor"] for e in result["outline"]["events"]] == roles + ["妻子"]


@pytest.mark.parametrize("direct,failed", [(False,False),(True,False),(True,True)])
def test_direction_is_optional_and_separate_from_author_evidence(direct, failed):
    from webapp.services import performance
    design = dict(acting="抬眼再答",atmosphere="树影",focus="看向说话人",framing="medium_close_up")
    reading = material.merge({"lines":[dict(speaker="甲",text="你好",locked=True)]}, ["你好"])
    calls = []
    class Steps:
        def invoke(self, messages, **options):
            system = messages[0]["content"]
            data = json.loads(messages[1]["content"])
            calls.append(system)
            if system == performance.DESIGN:
                if failed:
                    raise TimeoutError()
                return json.dumps(design)
            if "草拟事件" in data:
                assert "导演建议" not in data
                return '{"issue":""}'
            if "人物表" in data:
                assert data.get("导演建议") == (design["acting"] if direct and not failed else None)
                return json.dumps(dict(events=[line("甲","你好")]))
            assert data.get("建议氛围") == (design["atmosphere"] if direct and not failed else None)
            return json.dumps(dict(roles=[dict(name="甲")],setting="林中",
                                   scenes=[dict(name="林中",en="In a forest",blocking={"甲":"左"})]))
    user = dict(content="你好",performance=dict(direct=direct),reading=reading)
    result = story_outline.write(Steps(),[user])
    o = result["outline"]
    assert calls.count(performance.DESIGN) == int(direct)
    assert o["intent"] == reading and o["events"][0]["text"] == "你好"
    assert bool(result.get("review_warning")) == failed
    if direct and not failed:
        assert o["direction"] == design
        board = story_outline.board_inputs(o)
        assert board["camera"]["framing"] == design["framing"]
        assert design["focus"] in board["material_context"]
        o["intent"]["directives"] = [dict(id="d1",kind="camera",evidence="全片固定中景")]
        assert "camera" not in story_outline.board_inputs(o)
    else:
        assert "direction" not in o


def test_ask_only_when_attribution_uncertain():
    result = material.merge(
        {"lines": [], "directives": [], "question": "中间这句由谁说？"}, [SOURCE]
    )
    assert result["question"] and not result["resolved"]


def test_changing_speaker_is_not_overridden_by_anchors(monkeypatch):
    events = [line("讲述者", SOURCE)]
    r = audit(monkeypatch, SOURCE, events, LINES[0], later="全段改成讲述者一人转述")
    assert not any(c["status"] == "ask" for c in r["checks"])


def test_resolved_speakers_are_not_overridden_by_a_relationship_dictionary():
    rows = [{"speaker": a, "text": t} for a, t in zip(["甲", "乙", "丙"], LINES)]
    result = material.merge({"lines": rows, "directives": []}, [SOURCE])
    assert [r["speaker"] for r in result["lines"]] == ["甲", "乙", "丙"]


def test_location_patch_restores_camera_not_substrings():
    class Repair:
        def invoke(self, *a, **kw):
            return json.dumps(
                {"fields": {"房间": {"en": "Small room with one doorway"}}}
            )

    for prefix, needs_fixed in [("fixed camera, ", True), ("blocked doorway, ", False)]:
        rows = [{"name": "房间", "en": prefix + "long room " * 20, "blocking": {}}]
        r = story_outline._complete_declarations(Repair(), rows, [], {})
        assert ("fixed" in r[0]["en"]) == needs_fixed


def test_locked_header_rejects_duplicating_setting_in_optional_scene():
    from copy import deepcopy

    from test_api import SCRIPT

    from webapp.services.autodraft import _StoryboardConnector

    board = deepcopy(SCRIPT)
    board["setting"] = "出租屋和解放路早餐摊"
    board["execution"]["setting"] = (
        "A rented room and a roadside breakfast stall on Jiefang Road"
    )
    board["scene"] = board["setting"]
    board["execution"]["scene"] = board["execution"]["setting"]

    class Model:
        def invoke(self, *a, **kw):
            return json.dumps(board)

    def draft(header):
        messages = [
            {"role": "system", "content": ""},
            {
                "role": "user",
                "content": json.dumps({"mode": "script", "asset_header": header}),
            },
        ]
        return json.loads(_StoryboardConnector(Model()).invoke(messages))

    new = draft({"setting": board["setting"]})
    assert not new.get("scene") and not new["execution"].get("scene")
    assert new["execution"]["setting"] == board["execution"]["setting"]
    assert (
        draft({"setting": board["setting"], "scene": board["scene"]})["scene"]
        == board["scene"]
    )


def test_first_appearance_entry_owns_new_location_but_not_later_reentry():
    roles = [
        {"name": "兔", "presence": "on_screen"},
        {"name": "狼", "presence": "on_screen"},
    ]
    scenes = [
        {
            "name": "空地",
            "blocking": {"兔": "左", "狼": "右"},
            "blocking_en": {"兔": "left", "狼": "right"},
        }
    ]
    entry = {"type": "enter", "actor": "兔", "text": "跑进画面"}
    staged = story_outline._stage(roles, [entry], scenes, encode_arrivals=True)
    assert not staged[0]["initially_visible"]
    assert scenes[0]["blocking"] == {"狼": "右"} and scenes[0]["blocking_en"] == {
        "狼": "right"
    }
    with pytest.raises(ValueError, match="已经在场"):
        story_outline._stage(
            roles,
            [line("狼", "你好"), dict(entry, actor="狼")],
            scenes,
            encode_arrivals=True,
        )


def test_no_camera_repair_may_turn_a_moving_shot_into_a_locked_shot():
    class Repair:
        def invoke(self, *a, **kw):
            return json.dumps(
                {"fields": {"家": {"en": "A tracking shot across the shelf"}}}
            )

    rows = [{"name": "家", "en": "fixed camera, " + "small room " * 18, "blocking": {}}]
    with pytest.raises(ValueError, match="机位"):
        story_outline._complete_declarations(Repair(), rows, [], {})


def test_speaker_cannot_also_be_a_mentioned_bystander():
    with pytest.raises(ValueError, match="仅被谈及"):
        material.merge(
            {
                "lines": [{"speaker": "甲", "text": "喂"}],
                "directives": [],
                "mentioned": ["甲"],
            },
            ["喂"],
        )


def test_ocr_continuation_must_belong_to_same_speaker():
    from webapp.services import material

    source = "店员提醒道：对不起\n是这位女士先来的 请您排队\n大姐不情愿地排到了后面"
    cues = material.merge(
        {
            "lines": [{"speaker": "店员", "text": "对不起 是这位女士先来的 请您排队"}],
            "directives": [],
        },
        ["", source],
    )["lines"]
    assert cues[0]["text"] == "对不起 是这位女士先来的 请您排队"
    assert not material.coverage(
        cues, [line("店员", "对不起，是这位女士先来的，请您排队")]
    )[0]["note"]
    rows = material.coverage(
        cues, [line("店员", "对不起"), line("大姐", "是这位女士先来的 请您排队")]
    )
    assert rows[0]["note"]


def test_unrelated_edits_do_not_disable_speech_review(monkeypatch):
    events = [line("老婆", SOURCE[3:])]
    r = audit(monkeypatch, SOURCE, events, LINES[0], later="换成客厅，两人坐在沙发上")
    assert any(c["status"] == "ask" for c in r["checks"])


def test_director_proposal_shows_grid_duration_not_raw_seconds(monkeypatch):
    b = phone_call()
    plan = {"timing": [{"shot": 2, "seconds": 15}]}
    responses(
        monkeypatch,
        {"checks": [{"event": 3, "note": "保护收尾", "fix": "调长"}], "plan": plan},
    )
    result = author_review.camera(b)
    assert result["timing"][1]["proposed_seconds"] == 15.083
    assert "proposed_seconds" not in result["timing"][0]


def test_specific_reaction_remains_a_nonblocking_review_note():
    from webapp.services.production_review import review

    b = phone_call()
    b["shots"][1]["duration_seconds"] = 362 / 24
    b["target_duration_seconds"] = sum(x["duration_seconds"] for x in b["shots"])
    got = review(b)
    assert any("慢速估算" in note for note in got["notes"])
    assert not any("慢速估算" in s for s in got["warnings"])


def test_quoted_speech_can_span_ocr_lines():
    from webapp.services import material

    text = "甲问：“出门吗？”\n乙说：“今天雨下这么大\n你怎么还没打伞！”"
    rows = material.merge(
        {
            "lines": [
                {"speaker": "甲", "text": "出门吗？"},
                {"speaker": "乙", "text": "今天雨下这么大你怎么还没打伞！"},
            ],
            "directives": [],
        },
        ["", text],
    )["lines"]
    assert rows[-1]["text"] == "今天雨下这么大 你怎么还没打伞！"
    assert not material.coverage(
        rows, [line("甲", "出门吗？"), line("乙", "今天雨下这么大，你怎么还没打伞！")]
    )[-1]["note"]


def test_ocr_partial_quote_can_be_referred_to_review():
    from webapp.services import material

    candidates = [
        {"speaker": "甲", "text": "快回家。"},
        {"speaker": "乙", "text": "怎么了"},
    ]
    out = [line("甲", "快回家。"), line("乙", "怎么了，发生了什么？")]
    assert material.coverage(candidates, out)[-1]["note"]


def test_direct_attribution_errors_still_rejected():
    from webapp.services import material

    candidates = [{"speaker": "甲", "text": "你好"}, {"speaker": "乙", "text": "再见"}]
    with pytest.raises(ValueError):
        material.check_locks(
            {"lines": [dict(x, locked=True) for x in candidates]},
            [line("甲", "你好"), line("甲", "再见")],
        )


@pytest.mark.parametrize("place", ["implicit", "named", "extra", "invalid-stage", "unstaged", "restage",
                                    "changing-tone", "incomplete-tone"])
def test_insert_return_to_fantasy_does_not_need_an_extra_real_visit(client, monkeypatch, place):
    from test_author_review import counter_story
    from webapp.services import intake
    old = counter_story()
    counter = dict(name="点餐柜台", en="Ordering counter", blocking={"顾客":"队首", "服务员":"台后", "插队大姐":"身后"})
    cabinet = dict(name="红豆派展柜", en="Curved display case", blocking={"顾客":"正面居中"})
    old["scenes"] = [counter]
    old["events"].extend([dict(type="action", actor="顾客", text="转头直视插队大姐"),
                          dict(type="dialogue", actor="顾客", text="听见没有还有这么多急什么")])
    old["events"][6]["staging"]["blocking"] = {"顾客":"独自正面居中"}
    line = "啊，还有这么多，怎么办？哈~！有了"
    request = "在第3幕第3条之前加一个场景：切回到场景2，顾客内心独白：" + line
    if place.endswith("-tone"):
        line = "啊，这么多啊，怎么办？哈~！有了"
        request = "在第3幕第3条前面加一个场景，切回场景2，顾客内心独白：" + line
    reading = dict(lines=[], directives=[dict(id="d1", kind="cut", evidence="切回到场景2")])
    stage = dict(old["events"][6]["staging"], performance="扫视托盘", performance_en="Character 1 scans the trays.")
    thought = dict(actor="顾客", type="thought", text=line, staging=stage)
    if place == "changing-tone":
        thought["delivery"] = dict(text="内心独白，先惊讶慌张，随后想到办法",
                                   en="inner monologue, startled and flustered at first, then hitting on an idea")
    if place == "incomplete-tone":
        thought["delivery"] = dict(text="有点慌张")
    if place == "named":
        thought["location"] = "点餐柜台"
    if place == "extra":
        thought["location"] = [counter, cabinet]
    if place == "invalid-stage":
        thought["staging"] = dict(stage, performance_en="Character 8 scans the trays.")
    cast = dict(roles=old["roles"], scenes=[counter, cabinet])
    edit = dict(changes=[dict(event=10, before=[thought])], cut_before={"d1":10})
    stages = {"10":stage}
    if place == "unstaged":
        thought.pop("staging")
        stages["7"] = old["events"][6]["staging"]
    if place == "restage":
        edit["restage"] = [7]
        stages["7"] = dict(stage, performance="握紧拳头", performance_en="<Character 1> clenches a fist.")
    answers = iter([cast, edit, dict(stages=stages)])
    calls = []

    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages[0]["content"])
            return json.dumps(next(answers))

    monkeypatch.setattr(intake, "_connector", Connector)
    messages = [dict(role="user", content="正在点餐"), dict(role="assistant", content="排队", outline=old),
                dict(role="user", content=request, reading=reading)]
    response = client.post("/api/scripts/chat", json=dict(mode="synopsis", messages=messages))
    assert response.status_code == 200, response.json
    assert len(calls) == (3 if place in ("invalid-stage", "unstaged", "restage") else 2)
    result = story_outline.checked(response.json["outline"])
    assert result["scenes"] == [counter] and result["cut_before"] == {"d1":10}
    assert result["events"][9]["text"] == line and result["events"][9]["staging"]["place"] == "红豆派穹顶"
    if place == "incomplete-tone":
        assert "delivery" not in result["events"][9]
    if place == "changing-tone":
        from mie_craft.script.contract import speech_cues
        try:
            speech_cues(thought)
        except ValueError:  # Craft 0.2.6 treats vocal directions as action timing.
            assert "delivery" not in result["events"][9]
        else:
            assert result["events"][9]["delivery"] == thought["delivery"]
    expected = story_outline.checked(old)["events"]
    if place == "restage":
        expected[6]["staging"] = stages["7"]
    assert result["events"][:9] + result["events"][10:] == expected
    refs = story_outline._reading_refs(result)
    assert list(dict.fromkeys((r["幕"], r["场景"]) for r in refs)) == [(1,1),(2,2),(3,1),(4,2),(5,1)]
    board = story_outline.board_inputs(result)
    assert set(board["thought_staging"]) == {"event_007","event_010"}
    assert {p["name"] for p in board["event_locations"].values()} == {"点餐柜台"}


def test_scene_visits_drive_order_and_reuse_without_rewriting_dialogue():
    places = [dict(name="家", en="At home", blocking={"甲":"门口"}),
              dict(name="办公室", en="An office", blocking={"乙":"书桌前"}),
              dict(name="楼梯", en="Stairs", blocking={})]
    cast = dict(roles=[dict(name="甲"), dict(name="乙")], scenes=places, setting="家")
    events = [dict(actor="乙", type="dialogue", text="在哪？", location=["办公室", {"name":"办公室"}]),
              dict(actor="甲", type="dialogue", text="家里。", location=dict(name="家", en="invalid mirror")),
              dict(actor="乙", type="action", text="放下手机", location="办公室")]
    answers = iter([cast, dict(events=events), dict(issue="")])

    class Connector:
        def invoke(self, *args, **kwargs):
            return json.dumps(next(answers))

    result = story_outline.write(Connector(), [dict(role="user", content="打电话",
                                  reading=dict(lines=[], directives=[]))])
    plan = story_outline.checked(result["outline"])
    assert plan["scenes"] == [places[1], places[0]]
    assert plan["setting"] == "办公室"
    assert [e["location"]["en"] for e in plan["events"]] == ["An office", "At home", "An office"]
    assert [e["text"] for e in plan["events"]] == [e["text"] for e in events]
    with pytest.raises(ValueError, match="首次出现"):
        story_outline.checked(dict(plan, scenes=places))


def test_scene_locations_never_guess_between_real_places_or_drop_an_unknown_one():
    places = {name:dict(name=name, en=en) for name, en in [("家", "Home"), ("车站", "Station")]}
    stage = dict(mode="fantasy", place="雪地", scene_en="Snow")
    old = dict(actor="甲", type="thought", staging=stage)
    previous = dict(scenes=list(places.values()), events=[old])
    for event in [dict(old, location=["家","车站"]), dict(type="action", location=["车站","家"]),
                  dict(type="dialogue", location="学校")]:
        with pytest.raises(ValueError, match="第 1 条"):
            story_outline._draft_locations([event], places, previous)


def test_position_repair_does_not_redraft_accepted_location():
    roles = [{"name": "店员", "presence": "on_screen"}]
    original = [
        {
            "name": "店内",
            "en": "Small shop",
            "blocking": {"店员": "柜台前"},
            "blocking_en": {"店员": "front"},
        }
    ]
    patch = [{"blocking": {"店员": "柜台后"}}]
    new = story_outline._position_patch(original, patch, roles)
    assert new == [{"name": "店内", "en": "Small shop", "blocking": {"店员": "柜台后"}}]
    with pytest.raises(ValueError):
        story_outline._position_patch(
            original, [dict(name="咖啡厅", **patch[0])], roles
        )


def test_position_changes_are_keyed_by_existing_place_not_order():
    roles = [{"name": "甲"}, {"name": "乙"}]
    places = [{"name":"家", "en":"Home", "blocking":{"甲":"左"}},
              {"name":"店", "en":"Shop", "blocking":{"乙":"右"}}]
    patch = {"店":{"blocking":{"乙":"门口"}}}
    updated = story_outline._position_patch(places, patch, roles)
    assert updated[0] == places[0] and updated[1]["blocking"] == {"乙":"门口"}
    assert story_outline._position_patch(places, updated[::-1], roles) == updated
    with pytest.raises(ValueError):
        story_outline._position_patch(places, {"别处":patch["店"]}, roles)


@pytest.mark.parametrize("extra", [
    {"issue":"", "scenes":[{"name":"新家", "blocking":{"妻子":"左"}}]},
    {"issue":"", "scenes":[{"name":"家"}, {"name":"新家"}]},
    {"issue":"", "positions":{"家":{"blocking":{"陌生人":"右"}}}},
    {"scenes":[{"name":"新家"}]},
])
def test_image_audit_cannot_discard_valid_story(client, monkeypatch, tmp_path, extra):
    import sqlite3
    from webapp import config
    from webapp.services import intake

    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    trace = "ef" * 16
    actors = ["妻子", "丈夫", "妻子"]
    place = {"name":"家", "en":"Home", "blocking":{"妻子":"左", "丈夫":"右"}}
    events = [line(a, t) for a, t in zip(actors, LINES)]
    raw = {"lines":[dict(speaker=a, text=t) for a,t in zip(actors, LINES)],
           "directives":[], "mentioned":[], "question":""}
    replies = iter([{"roles":[{"name":n} for n in actors[:2]], "setting":"家", "scenes":[place]},
                    {"events":events}, extra])

    class Model:
        def invoke(self, *args, **kwargs):
            return json.dumps(next(replies))

    monkeypatch.setattr(intake, "_connector", Model)
    turn = dict(role="user", content="请根据这张素材图写作。", image_text=SOURCE,
                reading=material.merge(raw, [SOURCE]))
    response = client.post("/api/scripts/chat", json=dict(
        mode="synopsis", trace_id=trace, messages=[turn]))
    assert response.status_code == 200, response.json
    assert response.json["outline"]["scenes"] == [place]
    assert response.json["outline"]["events"] == events
    assert "站位" in response.json["review_warning"]
    assert response.headers["X-Story-Trace"] == trace
    assert client.get("/api/scripts/progress/" + trace).json == {"stage":"audit", "attempt":1}
    assert client.get("/api/scripts/progress/" + "ab"*16).json == {}
    with sqlite3.connect(tmp_path / "story-diagnostics.sqlite3") as db:
        steps = db.execute("SELECT stage,event,detail FROM story_steps WHERE trace=?", (trace,)).fetchall()
    assert [s for s,e,_ in steps if e == "start"] == ["request","cast","events","audit"]
    assert any(e == "ignored" for _,e,_ in steps)
    assert "走地鸡" not in str(steps) and "新家" not in str(steps)


def test_invalid_speech_cue_reports_event_number_and_field():
    events = [line("甲", "在吗？"), dict(line("乙", "在。"), during={"text":"微笑", "en":"微笑"})]
    roles = [{"name":"甲", "presence":"on_screen"}, {"name":"乙", "presence":"on_screen"}]
    with pytest.raises(ValueError, match=r"第 2 条的 during\.en"):
        story_outline._events(events, roles)


@pytest.mark.parametrize("private", [False, True])
def test_board_failure_keeps_error_location_and_attempt_without_leaking_text(client, tmp_path, monkeypatch, caplog, private):
    import sqlite3
    from webapp import config
    from webapp.services import autodraft, story_trace

    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    trace = "81bef126a5f6" + "a"*20

    def budget(seconds):
        if private:
            raise TypeError("私人模型回复" + trace)
        return seconds * 24

    def plan(*args, **kwargs):
        story_trace.record("storyboard", attempt=3)
        return budget(None)

    monkeypatch.setattr(autodraft, "storyboard_script", plan)
    response = client.post("/api/scripts/auto", json=dict(mode="script", trace_id=trace))
    assert response.status_code == 400 and response.json["trace_id"] == trace
    with sqlite3.connect(tmp_path / "story-diagnostics.sqlite3") as db:
        stage, attempt, raw = db.execute(
            "SELECT stage,attempt,detail FROM story_steps WHERE trace=? AND event='failed'", (trace,)).fetchone()
    detail = json.loads(raw)
    assert (stage, attempt, detail["http"]) == ("storyboard", 3, 400)
    assert detail["error"] == "TypeError" and detail["site"].endswith(":budget")
    assert any(frame.endswith(":plan") for frame in detail["stack"])
    assert trace in caplog.text and detail["site"] in caplog.text
    if not private:
        assert "unsupported operand type(s) for *: 'NoneType' and 'int'" in raw
    assert "私人模型回复" not in raw + caplog.text + str(response.json)
    assert "分镜" in response.json["error"] and "TypeError" not in response.json["error"]


def test_story_trace_on_error_keeps_raw_message_out_of_logs(client, tmp_path, monkeypatch):
    import sqlite3
    from webapp import config
    from webapp.services import intake

    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    trace = "45"*16
    def fail(*args, **kwargs):
        raise ValueError("私人对话" + trace)
    monkeypatch.setattr(intake, "storyboard_chat", fail)
    response = client.post("/api/scripts/chat", json=dict(mode="synopsis",trace_id=trace))
    assert response.status_code == 400 and response.json["trace_id"] == trace
    with sqlite3.connect(tmp_path / "story-diagnostics.sqlite3") as db:
        steps = db.execute("SELECT event,detail FROM story_steps WHERE trace=?", (trace,)).fetchall()
    assert steps[-1][0] == "failed" and "ValueError" in str(steps)
    assert "私人对话" not in str(steps)


def test_recursive_question_can_be_asked_to_different_people():
    from webapp.services import material

    q = "什么是幸福？"
    rows = [
        {"speaker": "狼", "text": "一起捕猎"},
        {"speaker": "兔子", "text": q},
        {"speaker": "妈妈", "text": "平安回来"},
    ]
    events = [
        line("兔子", q),
        line("狼", "一起捕猎"),
        line("兔子", q),
        line("妈妈", "平安回来"),
    ]
    audited = material.coverage(rows, events)
    assert [r["event"] for r in audited] == [2, 3, 4]
    assert not any(r["note"] for r in audited)


def test_linebreaks_in_source_do_not_leak_into_the_performance():
    from webapp.services import material

    rows = material.merge(
        {"lines": [{"speaker": "店员", "text": "对不起\n请您排队"}], "directives": []},
        ["", "店员：对不起\n请您排队"],
    )
    assert rows["lines"][0]["text"] == "对不起 请您排队"


def test_two_speakers_do_not_make_wrong_last_speaker_ok(monkeypatch):
    events = [line("妻子", LINES[0]), line("丈夫", LINES[1]), line("丈夫", LINES[2])]
    r = audit(monkeypatch, SOURCE, events, LINES[0])
    assert any(row["event"] == 3 and row["status"] == "ask" for row in r["checks"])


def test_reviewer_sees_offscreen_delivery_on_dialogue(monkeypatch):
    outline = {
        "roles": [
            {"name": "助手"},
            {"name": "用户", "presence": "off_screen", "initially_visible": False},
        ],
        "setting": "",
        "language": "zh",
        "events": [
            {"actor": "用户", "type": "dialogue", "text": "你好。"},
            {"actor": "助手", "type": "dialogue", "text": "您好。"},
        ],
    }
    seen = responses(
        monkeypatch,
        {
            "checks": [
                {
                    "turn": 1,
                    "event": 1,
                    "status": "ok",
                    "note": "用户发话",
                    "evidence": "用户画外发话",
                }
            ]
        },
    )
    author_review.story(
        outline,
        [
            {"role": "user", "content": "用户画外发话"},
            {"role": "assistant", "outline": outline},
        ],
    )
    assert [x["发声方式"] for x in seen[0]["当前事件表"]] == ["画外对白", "现场对白"]


def test_invalid_unrequested_design_cannot_block_locked_events():
    from webapp.services import autodraft

    board = phone_call()
    board["character_designs"] = {"character_1": "小兔子"}
    board["execution"]["character_designs"] = {"character_1": "小兔子"}
    board["casting_defaults"] = {
        "character_1": {"appearance": "小兔子", "appearance_en": "a little rabbit"}
    }

    class Stub:
        def invoke(self, *args, **kwargs):
            return json.dumps(board, ensure_ascii=False)

    writer = autodraft._StoryboardConnector(Stub())

    def generate(header):
        return json.loads(
            writer.invoke(
                [
                    {"role": "system", "content": ""},
                    {
                        "role": "user",
                        "content": json.dumps(
                            {"mode": "script", "asset_header": header}
                        ),
                    },
                ]
            )
        )

    actual = generate({"name": board["name"]})
    assert not actual.get("character_designs") and not actual["execution"].get(
        "character_designs"
    )
    assert writer.defaults == board["casting_defaults"]
    assert actual["source_script"] == board["source_script"]
    assert (
        generate({"character_designs": board["character_designs"]})["character_designs"]
        == board["character_designs"]
    )


@pytest.mark.parametrize(
    "en", ["Facing Character 1", "Beside table, facing <Character 2>"]
)
def test_position_target_follows_global_cast_and_source(en):
    names = ["小兔子", "狮子", "兔子妈妈"]
    scene_row = {
        "name": "家",
        "en": "A wooden table",
        "blocking": {"小兔子": "桌旁，面向兔子妈妈", "兔子妈妈": "桌旁，面向小兔子"},
        "blocking_en": {"小兔子": en, "兔子妈妈": "Facing Character 1"},
    }
    out = story_outline._declarations([scene_row], [{"name": n} for n in names])[0]
    assert out["blocking_en"]["小兔子"] == en.replace(
        "Character 1", "Character 3"
    ).replace("Character 2", "Character 3")
    assert out["blocking_en"]["兔子妈妈"] == "Facing Character 1"
    assert scene_row["blocking_en"]["小兔子"] == en


def test_beat_retry_does_not_become_review(client, monkeypatch, tmp_path):
    import sqlite3
    from webapp.services import intake, autodraft
    outline = dict(roles=[dict(name="船长")], events=[dict(type="dialogue",actor="船长",text="靠岸。")])
    monkeypatch.setattr(intake,"storyboard_chat",lambda *a,**kw:dict(outline=outline))
    class Provider:
        def __init__(self): self.responses = iter(['{}','{"join_previous":[]}'])
        def invoke(self,*args,**kwargs): return next(self.responses)
    monkeypatch.setattr(autodraft,"_connector", Provider)
    trace = "cd"*16
    r = client.post("/api/scripts/chat",json=dict(mode="synopsis",messages=[dict(role="user",content="靠岸")],
                     trace_id=trace,arrange_beats=True))
    assert r.status_code == 200 and not r.json.get("beat_warning")
    assert client.get("/api/scripts/progress/"+trace).json == dict(stage="beats",attempt=2)
    with sqlite3.connect(tmp_path/"story-diagnostics.sqlite3") as db:
        starts = db.execute("select stage,attempt from story_steps where event='start' and trace=?", (trace,)).fetchall()
    assert starts == [("request",1),("beats",1),("beats",2)]


def test_beat_conflict_keeps_independent_work_without_manual_repair(client, monkeypatch):
    from webapp.services import intake, autodraft
    events = [dict(type="action",actor="甲",text="挥手招呼"),
              dict(type="dialogue",actor="甲",text="等等！",during=dict(text="挥手",en="waving")),
              dict(type="action",actor="乙",text="停下脚步")]
    monkeypatch.setattr(intake,"storyboard_chat",lambda *a,**kw:dict(outline=dict(
        roles=[dict(name="甲"),dict(name="乙")],events=events)))
    class Provider:
        def invoke(self,*a,**kw):
            return json.dumps(dict(join_previous=[2,3],slow=[2],pauses=[[3,1]]))
    monkeypatch.setattr(autodraft,"_connector",Provider)
    r=client.post("/api/scripts/chat",json=dict(mode="synopsis",arrange_beats=True,
                  messages=[dict(role="user",content="按原话演")]))
    assert r.status_code==200 and "beat_warning" not in r.json
    result=r.json["outline"]
    assert result["events"]==events and result["slow_events"]==["event_002"]
    assert list(result["event_beats"].values())==["b1","b2","b2"]
    assert result["beat_pauses"]=={"b2":1}


def test_beats_outage_preserves_prior_and_returns_usable_story(client,monkeypatch,tmp_path):
    import sqlite3
    from webapp.services import intake,autodraft
    plan=dict(roles=[dict(name="甲"),dict(name="乙")],events=[
        dict(type="dialogue",actor="甲",text="走吗？"),dict(type="action",actor="乙",text="点头")])
    monkeypatch.setattr(intake,"storyboard_chat",lambda *a,**kw:dict(outline=plan))
    class Offline:
        def invoke(self,*a,**kw): raise RuntimeError("private model response")
    monkeypatch.setattr(autodraft,"_connector",Offline)
    def run(messages):
        r=client.post("/api/scripts/chat",json=dict(mode="synopsis",messages=messages,arrange_beats=True))
        assert r.status_code==200 and "beat_warning" not in r.json
        return r.json["outline"]
    one=run([dict(role="user",content="出门")])
    assert list(one["event_beats"].values())==["b1","b2"]
    prior=dict(plan,event_beats={"event_001":"a","event_002":"a"},beat_pauses={"a":1.5})
    two=run([dict(role="assistant",outline=prior),dict(role="user",content="再看看停顿")])
    assert two["event_beats"]==prior["event_beats"] and two["beat_pauses"]==prior["beat_pauses"]
    with sqlite3.connect(tmp_path/"story-diagnostics.sqlite3") as db:
        details=db.execute("SELECT detail FROM story_steps WHERE stage='beats' AND event='fallback'").fetchall()
        assert len(details)==2 and "private model response" not in str(details)


def test_diagnostics_initializes_once_and_trims_in_batches(client, tmp_path):
    from contextlib import closing
    from flask import g
    import time
    from webapp.services import story_trace as trace
    with client.application.test_request_context("/"):
        g.story_trace = "d"*32
        g.story_start = time.monotonic()
        trace.record("request")
        with closing(trace._db()) as db, db:
            assert db.execute("pragma journal_mode").fetchone()[0] == "wal"
            assert db.execute("pragma user_version").fetchone()[0] == 1
            db.execute("INSERT INTO story_steps(id) VALUES(5098)")
        trace.record("events")
        with closing(trace._db()) as db:
            assert db.execute("SELECT count(*) FROM story_steps WHERE id=1").fetchone()[0] == 1
        trace.record("events", "reply")
        with closing(trace._db()) as db:
            assert db.execute("SELECT count(*) FROM story_steps WHERE id=1").fetchone()[0] == 0
        assert trace.progress(g.story_trace) == {"stage":"events","attempt":1}


def test_only_a_broken_action_translation_can_trigger_a_cue_call():
    class Provider:
        def invoke(self, messages, **kw):
            assert "包裹" not in messages[1]["content"]
            assert "低声" not in messages[1]["content"]
            return '{"translations":["smiling"]}'
    rows = [dict(type="dialogue", actor="旅客", text="包裹到了。",
                 delivery=dict(text="低声", en="低声"), during=dict(text="微笑"))]
    roles = [dict(name="旅客", presence="on_screen")]
    result = story_outline._translate_during(Provider(), rows, roles)
    event, = story_outline._events(result, roles)
    assert event == dict(type="dialogue", actor="旅客", text="包裹到了。", during=dict(text="微笑",en="smiling"))
    assert "en" not in rows[0]["during"]
    assert story_outline._translate_during(None, result, []) is result


@pytest.mark.parametrize("tone", [None, "有点紧张", {"text":"先紧张随后放松"}, {"text":"举手", "en":"raising a hand"}])
def test_bad_tone_cannot_override_speech_or_a_simultaneous_action(tone):
    row = dict(type="dialogue", actor="旅客", text="台词原文",
               delivery=tone,
               during=dict(text="举手", en="raising a hand"))
    roles = [dict(name="旅客", presence="on_screen")]
    rows = story_outline._translate_during(None, [row], roles)
    result, = story_outline._events(rows, roles)
    assert result == {k:v for k,v in row.items() if k != "delivery"}
    assert row["delivery"] == tone


def test_chat_image_to_confirmed_reaction_with_camera_request(client, monkeypatch):
    from webapp.services import autodraft, story_outline
    note = "只用固定机位"
    pair = ["读者", "店主"]
    texts = ["书找到了吗？", "找到了。", "还夹着借条。", "！"]
    actors = [pair[i] for i in (0, 1, 1, 0)]
    bubbles = [dict(sender=s, text=t) for s,t in zip("XYYX", texts)]
    reading = dict(lines=[dict(speaker=a, text=t) for a,t in zip(actors, texts)],
                   directives=[dict(kind="camera", evidence=note)])
    place = dict(name="书店", en="A bookstore", blocking=dict(zip(pair, ["左侧", "右侧"])))
    events = [line(a,t) for a,t in zip(actors, texts)]
    wrong = events[:-1] + [line("店主", "！")]
    replies = iter([dict(bubbles=bubbles), reading,
                    dict(roles=[dict(name=n) for n in pair], setting="书店", scenes=[place]),
                    dict(events=wrong), dict(events=events), dict(issue=""), dict(join_previous=[])])
    class Model:
        def invoke(self, *args, **kwargs):
            return json.dumps(next(replies))
    monkeypatch.setattr(autodraft, "_connector", Model)
    monkeypatch.setattr(story_outline, "check_image_data_url", lambda _: None)
    turn = dict(role="user", content=note)
    chat = "/api/scripts/chat"
    read = client.post(chat, json=dict(mode="synopsis", phase="understand", messages=[turn], image="test"))
    assert read.status_code == 200, read.json
    turn.update(reading=read.json["material"], image_text=read.json["image_text"])
    draft = client.post(chat, json=dict(mode="synopsis", messages=[turn], arrange_beats=True))
    assert draft.status_code == 200, draft.json
    outline = draft.json["outline"]
    assert outline["events"] == events and not draft.json.get("beat_warning")
    choice = dict(event=4, source="！", actor="读者", type="dialogue", text="糟了！")
    result = client.post("/api/scripts/review", json=dict(stage="confirm_reading", outline=outline, choice=choice))
    assert result.status_code == 200, result.json
    assert result.json["outline"]["events"] == events[:-1] + [line("读者", "糟了！")]
    assert next(replies, None) is None


def test_prompt_extensions_follow_structured_context_not_dialogue_keywords():
    from webapp.services import author_review as review
    payload = {"原文": "编剧说过分屏，想问怎么改稿。"}
    story = {"events": [line("观众", payload["原文"])]}
    simple = {"lines": [], "directives": []}
    assert material._reader_prompt(payload) == material._READ
    assert story_outline._cast_prompt(simple, None) == story_outline._CAST
    assert review._review_prompt(story, simple, []) == review._STORY

    revision = {"当前有效清单": simple}
    assert material._DELTA in material._reader_prompt(revision)
    split = dict(simple, directives=[dict(kind="split")])
    assert story_outline._CAST_SPLIT in story_outline._cast_prompt(split, None)
    assert review._review_prompt(story, split, []) != review._STORY
