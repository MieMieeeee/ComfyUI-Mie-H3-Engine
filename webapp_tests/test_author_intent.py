import json

import pytest

from webapp.services import director, material


class Model:
    def __init__(self, *outputs):
        self.outputs = iter(outputs)
        self.calls = []

    def invoke(self, messages, **kwargs):
        self.calls.append((json.loads(messages[1]["content"]), kwargs))
        return json.dumps(next(self.outputs), ensure_ascii=False)


def test_removed_inline_action_does_not_return_or_affect_the_next_act():
    from webapp.services import story_outline as so
    cue = dict(text="实际转过身，直视插队大姐", en="turning around")
    voice = dict(text="大声", en="loudly")
    source = [dict(actor="顾客", type=kind, text=text, during=cue, delivery=voice)
              for kind, text in [("thought", "怎么办？"), ("dialogue", "急什么？")]]
    refs = [{"幕":i+3, "条":1, "场景":i, "事件":i, "during":cue["text"], "delivery":voice["text"]}
            for i in (1, 2)]
    changes = [dict(event=i, replace=[dict(actor=e["actor"], type=e["type"], text=e["text"])])
               for i,e in enumerate(source, 1)]
    for request in ("去掉 第4 幕中的 实际转过身，直视插队大姐 这个内容。只保留后面的自言自语及说话台词",
                    "第 4 幕第 1 条，删除第4幕第2条的“实际转过身，直视插队大姐”及配套动作；由第5幕第1条完成质问。"):
        text = so.align_cue_addresses(request, refs)
        assert "第4幕第2条" not in text
        result = so._apply_event_changes(changes, source, removed_cues=so._removed_cues(text, refs))
        assert "during" not in result[0] and result[0]["delivery"] == voice
        assert result[1] == source[1]
        assert "during" not in changes[1]["replace"][0]
    assert not so._removed_cues("不要删除第4幕的“实际转过身，直视插队大姐”", refs)
    assert not so._removed_cues("去掉第4幕中的实际转过身。", refs)
    ambiguous = refs + [dict(refs[0], 条=3, 事件=3)]
    assert not so._removed_cues("删除第4幕的“实际转过身，直视插队大姐”", ambiguous)
    stale = "删除第4幕第2条的“实际转过身，直视插队大姐”"
    assert so.align_cue_addresses(stale, ambiguous) == stale
    assert so.align_cue_addresses(stale, refs + [dict(refs[0], 条=2, during="抬头")]) == stale


def test_two_callers_visible_together_cannot_be_alternating_solo_scenes():
    from webapp.services.story_outline import _check_split

    source = "让两人各自在家里，同时出现在屏幕上"
    model = Model(dict(lines=[], directives=[dict(kind="split", evidence=source)]))
    reading = material.interpret(model, source)
    assert reading["directives"][0]["kind"] == "split"
    rooms = [dict(name=name+"的客厅", en="Living room", blocking={name:"家中"}) for name in ("甲","乙")]
    with pytest.raises(ValueError, match="两地同时入画"):
        _check_split(reading, rooms)
    _check_split(reading, [dict(name="分屏", en="Split-screen living rooms", blocking={"甲":"左","乙":"右"})])
    _check_split(dict(directives=[]), rooms)


def test_declared_positions_do_not_pick_up_default_sides_by_role_number():
    from webapp.services import autodraft, story_outline
    from mie_craft.script.contract import parse_roles

    roles = [{"name":"甲"}, {"name":"乙"}]
    events = [dict(actor=name, type="dialogue", text="在吗？") for name in ("甲","乙")]
    positions = {"甲":"右侧家中", "乙":"左侧家中"}
    scene = dict(name="分屏", en="Split-screen living rooms", blocking=positions)
    inputs = story_outline.board_inputs(dict(roles=roles, scenes=[scene], events=events))
    settings = "\n".join(autodraft._role_settings_line(i,r) for i,r in enumerate(inputs["roles"], 1))
    assert [r["position"] for r in parse_roles(2, settings)] == ["none","none"]
    assert inputs["event_locations"]["event_001"]["blocking"] == positions
    legacy = story_outline.board_inputs(dict(roles=roles, events=events))
    assert all("position" not in r for r in legacy["roles"])


def test_layout_never_becomes_a_cut_but_explicit_cuts_remain_required():
    intent = dict(directives=[dict(id="d1", kind="split")])
    events = [dict(type="dialogue"), dict(type="dialogue")]
    assert material.draft_cuts(intent, {"d1":1}, events) == {}
    with pytest.raises(ValueError):
        material.cut_points(intent, {"d1":1}, events)
    intent["directives"].append(dict(id="d2", kind="cut"))
    assert material.draft_cuts(intent, {"d1":1,"d2":2}, events) == {"d2":2}
    for points in ({"d1":2}, {"d2":2, "d3":1}):
        with pytest.raises(ValueError):
            material.draft_cuts(intent, points, events)


def test_inference_requires_evidence_and_uses_delta():
    connector = Model(
        {
            "lines": [],
            "directives": [
                {"kind": "action", "evidence": "剪断线"},
                {"kind": "cut", "evidence": "硬切第二幕"},
            ],
            "conditions": ["先看清线"],
        },
        {
            "lines": [],
            "remove": ["d1"],
            "directives": [{"kind": "action", "evidence": "扔掉线"}],
        },
    )
    old = material.interpret(connector, "很长的初稿。剪断线，硬切第二幕")
    new = material.interpret(connector, "改为扔掉线", prior=old)
    assert [x["evidence"] for x in new["directives"]] == ["硬切第二幕", "扔掉线"]
    assert "很长的初稿" not in str(connector.calls[1])
    assert old["directives"][0]["evidence"] == "剪断线"
    assert connector.calls[0][1]["temperature"] == 0.2


def test_no_fabricated_directives():
    c = Model(
        {"lines": [], "directives": [{"kind": "cut", "evidence": "硬切"}]},
        {"lines": [], "directives": [], "conditions": ["可能只有一人"]},
    )
    result = material.interpret(c, "普通一天")
    assert result["directives"] == [] and result["conditions"]
    assert len(c.calls) == 2


def test_local_mutter_keeps_other_speech():
    lines = [
        {"speaker": "女儿", "text": "坏了", "delivery": "自言自语"},
        {"speaker": "父亲", "text": "没电了"},
    ]
    c = Model({"lines": lines, "directives": []})
    result = material.interpret(c, "女儿自言自语说坏了，父亲进来说没电了。")
    assert [x["speaker"] for x in result["lines"]] == ["女儿", "父亲"]
    assert result["lines"][0]["delivery"] == "自言自语"


def test_malformed_understanding_never_relabels_quotes():
    c = Model({}, {})
    with pytest.raises(ValueError):
        material.interpret(c, "小明问我是谁")


def test_chat_image_tracks_senders_including_punctuation(monkeypatch):
    from webapp.services import story_outline
    monkeypatch.setattr(story_outline, "check_image_data_url", lambda _: None)
    bubbles = [dict(sender=s, text=t) for s, t in zip("ABBA", ["真的？", "真的", "还有呢", "？ ？ ？"])]
    def reading(speakers):
        return dict(lines=[dict(speaker=s, text=b["text"]) for s,b in zip(speakers,bubbles)])
    model = Model(dict(bubbles=bubbles), reading("甲乙乙乙"), reading("甲乙乙甲"))
    model.invoke = lambda messages, **kw: json.dumps(next(model.outputs))
    result = story_outline.understand(model, [dict(content="按图写作")], "image")
    assert result["image_text"] == "真的？\n真的\n还有呢\n？ ？ ？"
    assert [r["speaker"] for r in result["material"]["lines"]] == list("甲乙乙甲")


def test_reaction_owner_and_pending_marks_checked_before_first_draft():
    rows = [dict(speaker="甲", text="真的？"), dict(speaker="乙", text="嗯"), dict(speaker="甲", text="？？？")]
    events = [dict(type="dialogue", actor=r["speaker"], text=r["text"]) for r in rows]
    material.check_replies(rows, events)
    for wrong in [dict(type="action", actor="乙", text="困惑"), dict(events[-1], actor="乙")]:
        with pytest.raises(ValueError, match="甲"):
            material.check_replies(rows, events[:-1] + [wrong])


def test_edit_spoken_reaction_uses_current_quote_not_old_marks():
    before = material.merge(dict(lines=[dict(speaker="乙", text="？ ？ ？")]), ["？ ？ ？"])
    edit = "在第4条加一句对白：哈？"
    line = dict(speaker="乙", replace="l1", text="？ ？ ？ 哈？")
    result = material.interpret(Model(dict(lines=[line])), edit, prior=before)
    assert [(r["id"], r["text"]) for r in result["lines"]] == [("l1", "哈？")]
    assert before["lines"][0]["text"] == "？ ？ ？"
    # An explicitly quoted combination is authoritative. Never guess a new
    # quote for an unassigned line, or silently choose a different word.
    assert material.merge(dict(lines=[line]), [line["text"]], before)["lines"][0]["text"] == line["text"]
    for bad in (dict(line, text="？ ？ ？ 啥？"), dict(line, replace=None)):
        with pytest.raises(ValueError):
            material.merge(dict(lines=[bad]), [edit], before)


def test_visible_row_address_is_bound_before_rewrite_and_review(monkeypatch):
    from webapp.services import author_review, story_outline
    from test_beat_contract import long_exchange
    rows = [dict(actor="甲", type=e["type"], text=e["text"]) for e in long_exchange()["shots"][0]["events"]]
    source = "按素材改编"
    previous = dict(roles=[dict(name="甲")], setting="餐厅", events=rows, intent=material.merge({"lines":[]},[source]))
    edit = "第1条到第5条是第一天的对话，第六条之后是第二天的对话"
    messages = [dict(role="user",content=source), dict(role="assistant",outline=previous),
                dict(role="user",content=edit)]
    model = Model(dict(instruction_only="action"))
    story_outline.understand(model, messages)
    key = "改稿前条目定位"
    hits = model.calls[0][0][key]
    target = hits[-1]["对应条目"][0]
    assert "换成毛血旺" in target["该条"] and "好。" in target["下一条"]
    assert "那我不要了" not in target["该条"]
    assert not material.row_guide("第六句之后",story_outline._reading_refs(previous))
    spoken = material.row_guide("第六句对白",story_outline._reading_refs(previous))[key][0]["对应条目"][0]
    assert "第9条" in spoken["该条"] and "第8条" in spoken["上一条"] and "第10条" in spoken["下一条"]
    current = dict(previous,events=rows[1:])
    messages.append(dict(role="assistant",outline=current))
    def review(system,data,parse):
        assert data["作者要求"][1][key] == hits
        assert key not in data["作者要求"][1]["依据"]
        return dict(checks=[])
    monkeypatch.setattr(author_review, "_ask", review)
    author_review.story(current,messages)


def test_revision_reader_sees_actual_action_and_retries_unsourced_line():
    from webapp.services import story_outline
    prior = material.merge(dict(lines=[dict(speaker="甲", text="……")]), ["……"])
    outline = dict(roles=[dict(name="甲")], intent=prior,
                   events=[dict(actor="甲", type="action", text="愣住")])
    c = Model(dict(lines=[dict(speaker="甲", text="…… 什么？")]),
              dict(lines=[dict(speaker="甲", replace="l1", text="什么？")]))
    result = story_outline.understand(c, [dict(content="……"), dict(outline=outline),
                                          dict(content="第1条加一句：什么？")])
    assert c.calls[0][0]["当前剧情条目"][0]["内容"] == "愣住"
    assert c.calls[0][0]["当前剧情条目"][0]["候选标点"] == dict(id="l1", text="……")
    assert result["material"]["lines"][0]["text"] == "什么？"


@pytest.mark.parametrize("mode, delivery", [("fantasy", "幻想内开口"), ("voiceover", "画外心声")])
def test_private_line_survives_review_and_performance_edit(client, monkeypatch, mode, delivery):
    from webapp.services import author_review, intake, story_outline
    quote = "不如明天再来"
    source = "阿宁心想" + quote
    old = material.merge({"lines": [dict(speaker="阿宁", text=quote)]}, [source])
    stage = dict(mode=mode, place="雨中", scene="窗外细雨", scene_en="Rain on glass.",
                 performance="垂下眼睛", performance_en="Character 1 looks down.",
                 resume="站在门口", resume_en="At the door.")
    current = dict(roles=[dict(name="阿宁")], intent=old, events=[
        dict(actor="阿宁", type="action", text="停步"),
        dict(actor="阿宁", type="thought", text=quote, staging=stage)])
    messages = [dict(role="user", content=source), dict(role="assistant", outline=current)]
    def ask(system, data, parse):
        row = data["当前事件表"][-1]
        assert row["类型"] == "心声" and row["发声方式"] == delivery
        return parse(dict(checks=[dict(status="ok", event=2, evidence_id=row["台词依据"], note="心声保留")]))
    monkeypatch.setattr(author_review, "_ask", ask)
    result = author_review.story(current, messages)
    assert [c["status"] for c in result["checks"]] == ["ok"]
    edit = "保留这句心声，只改变表情，让她皱眉。"
    model = Model(dict(directives=[dict(kind="action", evidence="让她难过")]),
                  dict(instruction_only="action"))
    monkeypatch.setattr(intake, "_connector", lambda: model)
    response = client.post("/api/scripts/chat", json=dict(mode="synopsis", phase="understand",
                           messages=messages + [dict(role="user", content=edit)]))
    assert response.status_code == 200
    updated = response.json["material"]
    line = model.calls[0][0]["当前剧情条目"][-1]
    assert line["类型"] == "心声" and line["发声方式"] == delivery
    assert line["演法"] == mode and line["原文编号"] == "l1"
    assert "原文编号" not in model.calls[0][0]["当前剧情条目"][-2]
    address = f"第{line['幕']}幕第{line['条']}条改为“明天见”"
    changes, _ = story_outline._revision_targets(address, story_outline._reading_refs(
        story_outline.checked(current)), current["events"])
    assert changes == {2: "明天见"}
    assert updated["lines"] == old["lines"]
    assert updated["directives"] == [dict(id="d1", kind="action", evidence=edit)]


@pytest.mark.parametrize("hint", [None, {"en": "softly"}, "轻声" * 50])
def test_optional_reading_hint_cannot_invalidate_or_unlock_a_quote(hint):
    quote = "已经来过了。"
    line = dict(speaker="甲", text=quote, locked=True)
    initial = material.merge(dict(lines=[dict(line, delivery=hint)]), [quote])
    assert initial["lines"] == [dict(line, id="l1", listener="", delivery="")]
    prior = material.merge(dict(lines=[dict(line, delivery="轻声")]), [quote])
    change = dict(lines=[dict(replace="l1", delivery=hint)])
    assert material.merge(change, ["保留原话，语气再无奈些。"], prior)["lines"] == prior["lines"]


def test_revise_delivery_without_retyping_source_or_adding_dialogue():
    quote = "已经来过了。"
    prior = material.merge(dict(lines=[dict(speaker="甲", text=quote, locked=True)]), [quote])
    edit = "保留原话，只把语气改成无奈。"
    delta = dict(lines=[dict(replace="l1", delivery="无奈")])
    result = material.interpret(Model(delta), edit, prior=prior)
    assert result["lines"] == [dict(prior["lines"][0], delivery="无奈")]
    for bad in (dict(instruction_only="speech", lines=[dict(speaker="甲", text="原文没有")]),
                dict(instruction_only="unknown"), dict(lines=[dict(replace="l1", text="新编的")])):
        with pytest.raises(ValueError):
            material.merge(bad, [edit], prior)


@pytest.mark.parametrize("field,key", [("lines", "text"), ("directives", "evidence")])
def test_revision_quote_failure_records_field_without_saving_text(client, tmp_path, monkeypatch, field, key):
    import sqlite3
    from webapp import config
    from webapp.services import intake

    prior = material.merge(dict(lines=[]), ["点子"])
    bad = {field: [{key: "虚构的原文"}]}
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(intake, "_connector", lambda: Model(bad, bad))
    old = dict(roles=[dict(name="甲")], intent=prior, events=[dict(actor="甲", type="dialogue", text="你好")])
    messages = [dict(role="user", content="点子"), dict(role="assistant", outline=old),
                dict(role="user", content="改成犹豫的语气")]
    trace = "ac"*16
    response = client.post("/api/scripts/chat", json=dict(mode="synopsis", phase="understand",
                           messages=messages, trace_id=trace))
    assert response.status_code == 200 and response.json["use_source"]
    assert response.json["material"] == prior
    with sqlite3.connect(tmp_path / "story-diagnostics.sqlite3") as db:
        records = [(e, json.loads(d)) for e, d in db.execute(
            "SELECT event,detail FROM story_steps WHERE trace=? ORDER BY id", (trace,))]
    assert [(e, d["field"], d["item"]) for e, d in records if "field" in d] == [
        ("retry", field, 1), ("error", field, 1)]
    assert "虚构的原文" not in str(records) and "犹豫" not in str(records)


@pytest.mark.parametrize("request_text,mode", [
    ("只要场景1和场景2，其他的想象场景都不需要", "voiceover"),
    ("取消幻想布景及幻想内开口，改为小王坐在工位的现实画外心声", "voiceover"),
    ("去掉第2幕的主观幻想场景，让人物直接回到故事现场说他的台词", "dialogue"),
])
def test_existing_thought_can_return_to_the_workplace_without_rewriting_lines(request_text, mode):
    from webapp.services import story_outline as story
    stage = dict(mode="fantasy", scene="深色布景", scene_en="A dark stage.",
                 resume="回到工位", resume_en="Back at the desk.")
    quote = "这样都会得罪人吗？"
    old = dict(roles=[dict(name="小王")], intent=material.merge(dict(lines=[]), ["故事"]),
               events=[dict(actor="小王", type="action", text="回到工位"),
                       dict(actor="小王", type="thought", text=quote, staging=stage,
                            during=dict(text="眉心微蹙", en="frowning slightly")),
                       dict(actor="小王", type="action", text="剥开蒜瓣")])
    turns = [dict(content="故事"), dict(outline=old), dict(content=request_text)]
    result = story.write(Model(dict(speech_edit=dict(events=[2], mode=mode))), turns)
    board = story.board_inputs(result["outline"])
    assert [e["text"] for e in board["events"]] == ["回到工位", quote, "剥开蒜瓣"]
    if mode == "voiceover":
        assert board["thought_staging"]["event_002"]["mode"] == mode
        assert "during" not in board["events"][1]
    else:
        assert board["thought_staging"] == {}
        assert board["events"][1]["type"] == "dialogue"
    assert old["events"][1]["staging"] == stage
    assert old["events"][1]["type"] == "thought"


def test_bad_revision_delta_goes_to_writer_then_produces_a_board(client, monkeypatch):
    from webapp.services import autodraft, intake
    who, quote = "小王", "这样都会得罪人吗？"
    scene = dict(name="工位", en="Office desk", blocking={who:"桌前"}, blocking_en={who:"at the desk"})
    cast = dict(roles=[dict(name=who)], scenes=[scene], setting="工位")
    line = dict(actor=who, type="thought", text=quote)
    prior = dict(cast, intent=material.merge(dict(lines=[]), ["职场故事"]),
                 events=[dict(actor=who, type="action", text="回到工位"),
                         dict(line, staging=dict(mode="fantasy", scene="迷宫", scene_en="A maze.",
                                                 resume="回到工位", resume_en="Back at the desk."))])
    edit = "去掉第2幕的主观幻想场景，让人物直接回到故事现场说他的台词"
    turns = [dict(role="user", content="职场故事"), dict(role="assistant", content=quote, outline=prior),
             dict(role="user", content=edit)]
    model = Model(dict(remove=[dict(scene=2,event=2)]), dict(remove=["2"]), cast,
                  dict(changes=[dict(event=2, replace=[dict(line, type="dialogue")])]))
    monkeypatch.setattr(intake, "_connector", lambda: model)
    args = dict(mode="synopsis", messages=turns)
    first = client.post("/api/scripts/chat", json=dict(args,phase="understand"))
    assert first.status_code==200 and first.json["use_source"]
    turns[-1].update(reading=first.json["material"], use_source=True)
    written = client.post("/api/scripts/chat", json=args)
    assert written.status_code==200, written.json
    assert model.calls[-1][0]["作者要求"]==edit
    assert written.json["outline"]["events"][1]["type"]=="dialogue"
    mirror = dict(visible_state="A desk.", setting="Character 1 is at the desk.",
                  directions={"event_001":"Character 1 returns to the desk."},
                  casting_defaults=dict(character_1=dict(appearance="成人",appearance_en="adult",
                                                        voice="低音",voice_en="low voice")))
    monkeypatch.setattr(autodraft, "_connector", lambda: Model(mirror))
    board = client.post("/api/scripts/auto", json=dict(mode="outline", outline=written.json["outline"]))
    assert board.status_code==200, board.json
    assert [e["text"] for s in board.json["json"]["shots"] for e in s["events"]]==["回到工位",quote]


@pytest.mark.parametrize("offline", [False, True])
def test_initial_read_and_optional_fantasy_can_fail_without_losing_private_speech(offline):
    from webapp.services import story_outline as story
    who, quote = "小王", "难道这就是职场？"
    cast = dict(roles=[dict(name=who)], scenes=[dict(name="工位", en="Office desk", blocking={who:"桌前"})])
    rows = [dict(actor=who, type="action", text="回到工位"), dict(actor=who, type="thought", text=quote)]
    class Writer(Model):
        def invoke(self, messages, **kwargs):
            if offline and len(self.calls) == 4:
                raise TimeoutError()
            return super().invoke(messages, **kwargs)
    model = Writer({}, {}, cast, dict(events=rows), {}, {}, {})
    source = "小王回到工位，心想：" + quote
    result = story.write(model, [dict(role="user",content=source)])
    assert "画外音" in result["review_warning"]
    assert model.calls[2][0]["素材"] == source
    board = story.board_inputs(result["outline"])
    assert board["events"][1]["text"] == quote
    assert board["thought_staging"]["event_002"]["mode"] == "voiceover"


def test_instruction_only_cannot_discard_image_or_replace_initial_analysis():
    raw = dict(instruction_only="speech")
    prior = material.merge(dict(lines=[]), ["点子"])
    for sources, old in [(["新素材"], None), (["改语气", "图片文字"], prior),
                         (["改语气", "", "补充要求"], prior), (["字"*501], prior)]:
        with pytest.raises(ValueError, match="instruction_only"):
            material.merge(raw, sources, old)


def test_image_correction_preserves_actor_and_updates_followup_context():
    from webapp.services import story_outline
    raw = "我拿了蓝杯。\n好。"
    lines = [dict(speaker=n, text=t, locked=True) for n,t in zip(("小林","小川"),raw.splitlines())]
    old = material.merge(dict(lines=lines), [raw])
    o = dict(roles=[dict(name=r["speaker"]) for r in lines], intent=old, events=[
        dict(actor=r["speaker"], type="dialogue", text=r["text"]) for r in lines])
    history = [dict(role="user",content="照图写",image_text=raw),dict(role="assistant",outline=o)]
    edit = dict(role="user",content="你看错了，第一句话写的是绿杯，不是蓝杯")
    delta = dict(correction=dict(line="l1",old="蓝杯",new="绿杯"))
    corrected = story_outline.understand(Model(delta),history+[edit])
    assert corrected["image_correction"] and corrected["image_text"] == raw.replace("蓝","绿")
    assert corrected["material"]["lines"][0] == dict(old["lines"][0],text="我拿了绿杯。")
    assert corrected["outline"]["events"][0] == dict(o["events"][0],text="我拿了绿杯。")
    assert o["events"][0]["text"] == "我拿了蓝杯。"
    followup = history+[dict(edit,image_correction=True,image_text=corrected["image_text"]),
                        dict(role="assistant",outline=corrected["outline"])]
    model = Model(dict(instruction_only="action"))
    story_outline.understand(model,followup+[dict(role="user",content="让小林点头")])
    assert model.calls[0][0]["图片识读原文"] == corrected["image_text"]
    with pytest.raises(ValueError,match="指出图片"):
        story_outline.understand(Model(dict(correction=None)),history+[dict(edit,content="你看错了")])
    with pytest.raises(ValueError,match="正确原文"):
        story_outline.understand(Model(delta,delta),history+[dict(edit,content="你看错了，是红杯")])


@pytest.mark.parametrize("name", ["我（顾客）","顾客（我）","本人(顾客)","顾客"])
def test_reader_and_cast_use_the_same_role_label(name):
    assert material.role_name(name) == "顾客"


def test_mark_candidate_is_context_only_and_requires_one_action_between_quotes():
    lines = material.merge(dict(lines=[dict(speaker="甲", text=t)
                                       for t in ("喂", "？？？", "在吗")]), ["喂？？？在吗"])["lines"]
    action = dict(actor="乙", type="action", text="皱眉")
    for gap in ([], [action], [action, action]):
        events = [dict(actor="甲", type="dialogue", text="喂"), *gap,
                  dict(actor="甲", type="dialogue", text="在吗")]
        entries = [{"事件": i+1} for i in range(len(events))]
        material.annotate_cues(entries, lines, events)
        assert [row["事件"] for row in entries if "候选标点" in row] == ([2] if len(gap) == 1 else [])
    assert lines[1]["speaker"] == "甲" and lines[1]["text"] == "？？？"


def test_net_floor_does_not_shorten_other_shots():
    board = {
        "timing_mode": "net_v1",
        "target_duration_seconds": 12,
        "shots": [
            {"duration_seconds": 158 / 24, "events": [{"type": "action", "id": "a"}]},
            {
                "duration_seconds": 90 / 24,
                "events": [{"type": "dialogue", "id": "b", "text": "人" * 40}],
            },
        ],
    }
    director.fit_initial_budget(board)
    assert [round(s["duration_seconds"] * 24) for s in board["shots"]] == [158, 192]
    assert board["target_duration_seconds"] == pytest.approx(350 / 24)


def test_auto_budget_counts_parallel_events_once_with_pauses_and_delivery():
    data = dict(events=[dict(type="action"), dict(type="dialogue", text="好。", during={"text":"微笑"}),
                        dict(type="dialogue", text="是。")],
                event_beats={"event_001":"a","event_002":"a","event_003":"b"},
                beat_pauses={"a":2}, thought_staging={"event_003":{"performance":"抬眼"}})
    # Two 1.2 s beats and one 2 s pause, snapped up once.
    assert director.initial_duration(data) == pytest.approx(107/24)
    data["event_beats"].clear()
    data["beat_pauses"].clear()
    assert director.initial_duration(data) == pytest.approx(90/24)


@pytest.mark.parametrize("sizes,parallel,expected", [
    ([0,11,16,0,5,7,4,0,12], False, 362),
    ([12,5,0,2,16,1,0,12,0], True, 328),
])
def test_auto_budget_does_not_force_an_extra_sample(sizes,parallel,expected):
    rows=[dict(type="dialogue",text="字"*n) if n else dict(type="action") for n in sizes]
    data=dict(events=rows, event_beats={"event_007":"b","event_008":"b"} if parallel else {})
    assert director.initial_duration(data)*24 == pytest.approx(expected)
    shot=dict(duration_seconds=447/24,events=[dict(e,id=f"event_{i:03d}") for i,e in enumerate(rows,1)])
    board=dict(timing_mode="net_v1",event_beats=data["event_beats"],shots=[shot],target_duration_seconds=447/24)
    director.fit_initial_budget(board)
    assert board["target_duration_seconds"]*24 == pytest.approx(expected)


def test_auto_budget_does_not_hide_overload_or_change_locked_length():
    data=dict(events=[dict(type="dialogue",text="字"*46)]*2)
    assert director.initial_duration(data)*24 > 362
    shot=dict(duration_seconds=430/24,events=[dict(e,id=str(i)) for i,e in enumerate(data["events"])])
    board=dict(timing_mode="net_v1",shots=[shot],target_duration_seconds=430/24)
    assert director.fit_initial_budget(board)
    assert shot["duration_seconds"]*24 == pytest.approx(430)
    shot["events"].pop()
    director.fit_initial_budget(board,fixed=True)
    assert shot["duration_seconds"]*24 == pytest.approx(430)


def test_outline_api_uses_beats_unless_the_author_sets_duration(client, monkeypatch):
    from webapp.services import story_outline, autodraft
    def inputs(_):
        return dict(author_intent={"directives":[]}, events=[
            dict(type="action"), dict(type="dialogue",text="好。")],
            event_beats={"event_001":"x","event_002":"x"}, beat_pauses={"x":1})
    monkeypatch.setattr(story_outline, "board_inputs", inputs)
    monkeypatch.setattr(autodraft, "storyboard_script", lambda **kwargs: kwargs)
    request = dict(mode="outline", outline={})
    auto = client.post("/api/scripts/auto", json=request).get_json()
    assert not auto["fixed_duration"]
    assert auto["target_duration_seconds"] == pytest.approx(56 / 24)
    fixed = client.post("/api/scripts/auto", json=dict(request, target_duration_seconds=18)).get_json()
    assert fixed["fixed_duration"] and fixed["target_duration_seconds"] == 18


@pytest.mark.parametrize("mode,h", [("hard_cut",0), ("video_only",22), ("audio_video",39)])
def test_automatic_budget_accounts_for_history_once(mode, h):
    a = dict(duration_seconds=124/24, events=[dict(type="action", id="a")])
    b = dict(duration_seconds=(430-h)/24, connection=dict(mode=mode),
             events=[dict(type="dialogue", text="字"*33, id=k) for k in ("b","c")])
    board = dict(timing_mode="net_v1", shots=[a,b],target_duration_seconds=(554-h)/24)
    director.fit_initial_budget(board)
    # The midpoint is 14.65 s. Only the two continuations hit the raw limit.
    raw = 362 if h else 345
    assert b["duration_seconds"] * 24 + h == pytest.approx(raw)
    assert director.contract.allocate_frames(board) == [124, raw-h]


def test_single_speech_cap_stays_valid_if_normal_speed_does_not_fit():
    event = dict(type="dialogue", id="a", text="字"*50)
    t = director.initial_duration(dict(events=[event]))
    board = dict(timing_mode="net_v1", shots=[dict(duration_seconds=t, events=[event])], target_duration_seconds=t)
    assert director.fit_initial_budget(board)
    assert director.contract.allocate_frames(board) == [round(t*24)]


def test_slow_beats_use_directed_delivery_not_punctuation(monkeypatch):
    from webapp.services import beat_edit, author_review, story_outline
    from tela_production.preflight import pacing
    o = dict(roles=[dict(name="甲")],events=[
        dict(actor="甲",type="dialogue",text="一二三四五六七八九十"*2),
        dict(actor="甲",type="dialogue",text="不……我……要……走……了！")])
    monkeypatch.setattr(author_review, "_ask", lambda rules,payload,parse,**kw:
                        parse(dict(join_previous=[],slow=[1])))
    result = beat_edit.arrange(o,[])
    assert result["slow_events"] == ["event_001"]
    inputs = story_outline.board_inputs(result)
    normal = dict(inputs,slow_events=[])
    assert director.initial_duration(inputs) > director.initial_duration(normal)
    shot = dict(events=[dict(e,id=beat_edit.eid(i)) for i,e in enumerate(inputs["events"],1)])
    board = dict(inputs,timing_mode="net_v1")
    base = pacing(board,[shot],10)
    timed = pacing(board,[shot],10,slow_events=inputs["slow_events"])
    assert timed["beats"][0]["seconds"] > base["beats"][0]["seconds"]
    assert timed["beats"][1] == base["beats"][1]
    with pytest.raises(ValueError,match="慢速"):
        beat_edit.validate(dict(result,slow_events=["event_999"]))


def test_fixed_duration_not_overridden():
    board = {
        "timing_mode": "net_v1",
        "target_duration_seconds": 4,
        "shots": [
            {
                "duration_seconds": 90 / 24,
                "events": [{"type": "dialogue", "id": "b", "text": "人" * 40}],
            }
        ],
    }
    notes = director.fit_initial_budget(board, fixed=True)
    assert (
        notes
        and board["target_duration_seconds"] == 4
        and board["shots"][0]["duration_seconds"] == 90 / 24
    )


def test_unresolved_person_requires_reader_to_choose_a_role():
    def spoken(name):
        return {"lines": [{"speaker": name, "text": "喂"}], "directives": []}

    c = Model(spoken("我"), spoken("来电者"))
    assert material.interpret(c, "我说喂")["lines"][0]["speaker"] == "来电者"


def test_locks_cannot_be_weakened_by_boolean_strings():
    c = Model(
        {
            "lines": [{"speaker": "甲", "text": "喂", "locked": "true"}],
            "directives": [],
        },
        {"lines": [{"speaker": "甲", "text": "喂", "locked": True}], "directives": []},
    )
    r = material.interpret(c, "甲：喂。原话保留")
    with pytest.raises(ValueError):
        material.check_locks(r, [{"type": "dialogue", "actor": "甲", "text": "喂！"}])


def test_direct_cut_cannot_be_replaced_with_same_segment_closeup():
    asset = {
        "shots": [
            {
                "events": [{"id": "a"}, {"id": "b"}],
                "duration_seconds": 5,
                "camera_cuts": [{"before_event": "b", "framing": "close_up"}],
            }
        ]
    }
    director.bind_cuts(asset, {"d1": 2})
    assert len(asset["shots"]) == 2
    assert asset["shots"][1]["connection"]["mode"] == "hard_cut"
    assert not any(s.get("camera_cuts") for s in asset["shots"])


def test_only_restore_unique_source_span_without_mutating_locks():
    result = material.merge(
        {"directives": [{"kind": "cut", "evidence": "硬切，门开"}], "lines": []},
        ["先转身，硬切门开。"],
    )
    assert result["directives"][0]["evidence"] == "硬切门开"
    bad = {
        "lines": [{"speaker": "甲", "locked": True, "text": "喂！"}],
        "directives": [],
    }
    with pytest.raises(ValueError):
        material.merge(bad, ["喂。"])


def test_opening_precedes_dependent_dialogue():
    intent = {
        "directives": [
            {
                "kind": "cut",
                "id": "d1",
                "opening_action": "展示",
                "after_opening": ["丢掉"],
            }
        ]
    }
    line = {"type": "dialogue", "text": "丢掉"}
    action = {"type": "action", "text": "展示"}
    with pytest.raises(ValueError):
        material.cut_points(intent, {"d1": 2}, [line, action])
    assert material.cut_points(intent, {"d1": 2}, [action, action, line]) == {"d1": 2}


def test_old_dependent_line_is_retired_when_replaced():
    old = material.merge(
        {
            "directives": [
                {
                    "kind": "cut",
                    "evidence": "硬切后展示",
                    "opening_action": "展示",
                    "after_opening": ["丢掉"],
                }
            ],
            "lines": [{"speaker": "甲", "text": "丢掉"}],
        },
        ["硬切后展示，说丢掉"],
    )
    new = material.merge(
        {
            "lines": [{"replace": "l1", "speaker": "甲", "text": "留下"}],
            "directives": [],
        },
        ["改说留下"],
        old,
    )
    assert new["directives"][0]["after_opening"] == ["留下"]


def test_opening_may_be_quoted_from_a_different_span():
    proposal = {
        "viewpoint": "师傅提醒徒弟",
        "lines": [],
        "directives": [
            {"kind": "cut", "evidence": "另起一幕", "opening_action": "举起画布"}
        ],
        "narrator_scenes": [1],
    }
    result = material.merge(proposal, ["另起一幕，然后举起画布。"])
    assert result["narrator_scenes"] == []
    assert result["viewpoint"] == proposal["viewpoint"]
    assert result["directives"][0]["opening_action"] == "举起画布"
    with pytest.raises(ValueError, match="开场动作"):
        material.merge(proposal, ["另起一幕。"])


def test_inline_cut_is_bound_to_the_opening_not_a_guessed_index():
    rows = [
        {"type": "dialogue"},
        {"type": "action", "starts_cut": "d3"},
        {"type": "dialogue"},
    ]
    assert material.event_cuts(rows, {}) == {"d3": 2}
    assert "starts_cut" not in rows[1]
    with pytest.raises(ValueError, match="重复"):
        material.event_cuts([{"starts_cut": "d1"}, {"starts_cut": "d1"}], {})


def test_structured_dialogue_only_bypasses_first_read():
    model = Model({"lines": [], "directives": []})
    reading = material.interpret(
        model, "character_1 dialogue：你说。\ncharacter_2 dialogue: 我来。"
    )
    assert not model.calls
    assert [r["text"] for r in reading["lines"]] == ["你说。", "我来。"]
    material.interpret(model, "第一幕自言自语。\ncharacter_1 dialogue：你说。")
    assert len(model.calls) == 1


def test_only_caller_can_change_target_duration():
    from test_api import SCRIPT
    from webapp.services.autodraft import _StoryboardConnector

    prompt = [
        {"role": "system", "content": ""},
        {
            "role": "user",
            "content": json.dumps(
                {"mode": "script", "asset_header": {"target_duration_seconds": 10}}
            ),
        },
    ]
    response = _StoryboardConnector(
        Model(dict(SCRIPT, target_duration_seconds=30))
    ).invoke(prompt)
    assert json.loads(response)["target_duration_seconds"] == 10


def test_bilingual_locations_own_the_confirmed_setting():
    from test_api import SCRIPT
    from webapp.services.autodraft import _StoryboardConnector
    request = dict(mode="script",asset_header=dict(setting="室内，双方相隔一臂。"),
                   confirmed_event_locations={"event_001":{"en":"Room.","name":"室内"}})
    def written():
        response = _StoryboardConnector(Model(dict(SCRIPT,setting="室内，双方相隔一米。"))).invoke(
            [dict(role="system",content=""),dict(role="user",content=json.dumps(request))])
        return json.loads(response)["setting"]
    assert written() == request["asset_header"]["setting"]
    del request["confirmed_event_locations"]
    assert written() == "室内，双方相隔一米。"


def test_premise_is_not_an_implicitly_locked_line():
    with pytest.raises(ValueError, match="单纯点子"):
        material.merge(
            {
                "form": "idea",
                "lines": [{"text": "凌晨的教室", "speaker": "旁白", "locked": True}],
                "directives": [],
            },
            ["凌晨的教室"],
        )


def test_delta_can_change_opening_without_restating_text_or_cut():
    old = material.merge(
        {
            "lines": [{"speaker": "甲", "text": "收到", "locked": True}],
            "directives": [
                {"kind": "cut", "evidence": "硬切", "opening_action": "捡起笔"}
            ],
            "conditions": ["先拿到笔"],
        },
        ["收到，硬切，捡起笔"],
    )
    new = material.merge(
        {
            "directives": [
                {
                    "kind": "cut",
                    "replace": "d1",
                    "evidence": "硬切",
                    "opening_action": "拿包",
                }
            ]
        },
        ["改成拿包"],
        old,
    )
    assert new["directives"] == [
        {
            "kind": "cut",
            "id": "d1",
            "evidence": "硬切",
            "opening_action": "拿包",
            "after_opening": [],
        }
    ]
    assert new["lines"] == old["lines"] and not new["conditions"]
    assert old["directives"][0]["opening_action"] == "捡起笔"
    with pytest.raises(ValueError):
        material.merge(
            {"directives": [{"kind": "cut", "replace": "d1", "evidence": "不存在"}]},
            ["改成拿包"],
            old,
        )


def test_replaced_opening_does_not_repeat_old_action_in_cut_evidence():
    source = "硬切到第二幕，小禾剪断绳子。"
    original = material.merge(
        {
            "lines": [],
            "directives": [
                {"kind": "cut", "evidence": source, "opening_action": "小禾剪断绳子"}
            ],
        },
        [source],
    )
    revised = material.merge(
        {
            "directives": [
                {
                    "kind": "cut",
                    "replace": "d1",
                    "evidence": source,
                    "opening_action": "小禾把绳子收进抽屉",
                }
            ]
        },
        ["改成小禾把绳子收进抽屉"],
        original,
    )
    assert "剪断" not in str(revised)
    assert revised["directives"][0]["kind"] == "cut"
    assert "剪断" in str(original)


def test_partial_approval_is_a_question_even_when_reader_collapsed_turns(monkeypatch):
    from webapp.services import author_review

    text = "你看窗外。我问：“在哪？”他答：“树上。”"
    old = {"lines": [{"speaker": "甲", "text": text}], "directives": []}
    outline = {
        "events": [{"type": "dialogue", "actor": "甲", "text": text}],
        "roles": [{"name": "甲"}],
        "setting": "",
        "language": "zh",
        "intent": material.merge(old, [text]),
    }
    turns = [
        {"role": "user", "content": text},
        {"role": "assistant", "outline": outline},
    ]

    def answer(system, data, parse):
        return parse(
            {
                "checks": [
                    {
                        "turn": 1,
                        "event": 1,
                        "status": "ok",
                        "evidence": "你看窗外。",
                        "note": "完整",
                    }
                ]
            }
        )

    monkeypatch.setattr(author_review, "_ask", answer)
    assert author_review.story(outline, turns)["checks"][0]["status"] == "ask"


def test_missing_cut_id_only_maps_an_exact_unique_action():
    row = {"kind": "cut", "evidence": "硬切", "opening_action": "拿着票"}
    plan = material.merge({"lines": [], "directives": [row]}, ["硬切，拿着票"])
    events = [
        {"type": "dialogue", "text": "出发"},
        {"type": "action", "text": "拿着票"},
    ]
    assert material.draft_cuts(plan, {}, events) == {"d1": 2}
    with pytest.raises(ValueError):
        material.draft_cuts(plan, {}, events + events)
    with pytest.raises(ValueError):
        material.cut_points(plan, {}, events)


def test_blocking_must_not_bind_an_offscreen_target(monkeypatch):
    from webapp.services import beat_edit, author_review

    first = {
        "name": "前厅",
        "blocking": {"甲": "望向画外的乙"},
        "blocking_en": {"甲": "facing <Character 2>"},
    }
    second = {
        "name": "后院",
        "blocking": {"甲": "左", "乙": "右"},
        "blocking_en": {"甲": "facing <Character 2>", "乙": "right"},
    }
    known = {"blocking": {"甲": "独自正面居中"}}
    board = {
        "roles": [{"name": "甲"}, {"name": "乙"}],
        "event_locations": {"event_001": first, "event_002": second},
        "thought_staging": {"event_003": known},
    }

    def translate(system, data, parse):
        assert data["positions"] == [first["blocking"]]
        assert data["各场可见人物"] == [{"甲": "<Character 1>"}]
        with pytest.raises(ValueError):
            parse({"positions": [{"甲": "facing Character 2"}]})
        return parse({"positions": [{"甲": "looking off-screen"}]})

    monkeypatch.setattr(author_review, "_ask", translate)
    beat_edit.fill_positions(board)
    assert known["blocking_en"] == {"甲":"alone at center facing the camera"}
    assert first["blocking_en"] == {"甲": "looking off-screen"}
    assert first["blocking"] == {"甲": "望向画外的乙"}
    assert second["blocking_en"]["甲"] == "facing <Character 2>"


def test_direction_repair_is_scoped_to_invalid_execution_fields(monkeypatch):
    from webapp.services import beat_edit, author_review, script_application

    event = {
        "id": "event_001",
        "type": "action",
        "character": "character_1",
        "text": "看向画外的乙",
    }
    directions = {
        "event_001": "<Character 1> faces <Character 2>.",
        "event_002": "<Character 1> waves.",
    }
    board = {
        "roles": [{"id": "character_1"}, {"id": "character_2"}],
        "execution": {"directions": directions},
        "shots": [{"events": [event, dict(event, id="event_002")]}],
    }
    monkeypatch.setattr(
        script_application,
        "breakdown",
        lambda b, split: (
            [],
            [
                {
                    "event_ids": list(directions),
                    "present": ["character_1"],
                    "offscreen_speakers": [],
                }
            ],
        ),
    )
    monkeypatch.setattr(script_application, "_split_visits", lambda b: (b, ()))

    def translate(system, data, parse):
        assert set(data) == {"event_001"}
        with pytest.raises(ValueError):
            parse({"event_001": directions["event_001"]})
        return parse({"event_001": "<Character 1> looks off-screen."})

    monkeypatch.setattr(author_review, "_ask", translate)
    beat_edit.repair_directions(board)
    assert directions == {
        "event_001": "<Character 1> looks off-screen.",
        "event_002": "<Character 1> waves.",
    }
    assert event["text"] == "看向画外的乙"


def test_delta_splits_a_misread_quote_in_place_with_verbatim_provenance():
    lines = [
        {"speaker": "甲", "text": "等一下。乙说：“好。”"},
        {"speaker": "丙", "text": "结束。"},
    ]
    old = material.merge(
        {"lines": lines, "directives": []}, ["等一下。乙说：“好。”结束。"]
    )
    patch = {
        "lines": [
            {"replace": "l1", "speaker": "甲", "text": "等一下。"},
            {"replace": "l1", "speaker": "乙", "text": "好。"},
        ]
    }
    now = material.merge(patch, ["分成甲乙两句"], old)
    assert [(r["id"], r["speaker"], r["text"]) for r in now["lines"]] == [
        ("l1", "甲", "等一下。"),
        ("l3", "乙", "好。"),
        ("l2", "丙", "结束。"),
    ]
    patch["lines"][1]["text"] = "改写的话。"
    with pytest.raises(ValueError, match="逐字"):
        material.merge(patch, ["分成甲乙两句"], old)


def test_full_line_is_verified_internally_before_asking(monkeypatch):
    from webapp.services import author_review
    text = "我都不用方言，怕你听不懂"
    intent = material.merge(dict(lines=[dict(speaker="甲", text=text)]), [text])
    outline = dict(roles=[dict(name="甲")], events=[dict(type="dialogue", actor="甲", text=text)], intent=intent)
    monkeypatch.setattr(author_review, "_ask", lambda system, data, parse: parse(dict(
        checks=[dict(turn=1, event=1, status="ok", note="符合", evidence="我都不用方言")])))
    result = author_review.story(outline, [dict(role="user", content=text), dict(role="assistant")])
    assert [(c["status"], c["evidence"]) for c in result["checks"]] == [("ok", text)]


@pytest.mark.parametrize("kind, wording", [("action", "皱眉，保持沉默"), ("dialogue", "什么意思？")])
def test_author_interpretation_survives_review_and_new_location(monkeypatch, kind, wording):
    from webapp.services import author_review
    source = "甲：真的？\n甲：？？？"
    intent = material.merge(dict(lines=[dict(speaker="甲", text=t) for t in ("真的？", "？？？")]), [source])
    outline = dict(roles=[dict(name="甲")], intent=intent,
                   events=[dict(actor="甲", type="dialogue", text=t) for t in ("真的？", "？？？")])
    monkeypatch.setattr(author_review, "_ask", lambda system, data, parse: parse(dict(
        checks=[dict(turn=1, event=2, status="ask", note="含义不清", evidence="？？？")])))
    turns = [dict(role="user", content=source), dict(role="assistant")]
    [question] = author_review.story(outline, turns)["checks"]
    assert "甲" in question["note"] and "？？？" in question["note"]
    decision = dict(event=2, type=kind, actor="甲", source="？？？", text=wording)
    result = author_review.confirm_reading(outline, decision)
    current = result["outline"]
    assert outline["events"][1]["text"] == "？？？"
    assert current["events"][1]["text"] == wording
    current["intent"] = material.merge({"directives":[dict(kind="camera", evidence="拍近景")]}, ["拍近景"], current["intent"])
    assert current["intent"]["directives"][0]["confirmation"]["text"] == wording
    assert all(c["status"] == "ok" for c in author_review.story(current, turns)["checks"])
    assert not any(r["note"] for r in material.coverage(current["intent"]["lines"], current["events"]))
    with pytest.raises(ValueError):
        author_review.confirm_reading(current, decision)
    with pytest.raises(ValueError):
        author_review.confirm_reading(outline, dict(decision, text="？？？"))
    changed = material.merge({"remove":["d1"]}, ["取消之前的表演"], current["intent"])
    assert not any("confirmation" in d for d in changed["directives"])


def test_reviewer_failure_does_not_let_punctuation_be_spoken(monkeypatch):
    from webapp.services import author_review, story_outline
    outline = dict(roles=[dict(name="甲")], events=[dict(actor="甲", type="dialogue", text="？？？")])

    def fail(*args):
        raise ValueError("暂时不可用")

    monkeypatch.setattr(author_review, "_ask", fail)
    result = author_review.story(outline, [dict(role="user", content="甲：？？？"), dict(role="assistant")])
    assert result["warning"] and result["checks"][0]["marks"]
    with pytest.raises(ValueError, match="？？？"):
        story_outline.board_inputs(outline)


def test_unchanged_action_decision_is_scoped_to_its_evidence(monkeypatch):
    from webapp.services import author_review
    outline = dict(roles=[dict(name="甲")], events=[dict(actor="甲", type="action", text="举起手")])
    turns = [dict(role="user", content="甲举手示意"), dict(role="assistant")]

    def ask(system, data, parse):
        return parse(dict(checks=[dict(turn=1, event=1, status="ask", note="需要挥手吗？", evidence="举手")]))

    monkeypatch.setattr(author_review, "_ask", ask)
    question = author_review.story(outline, turns)["checks"][0]
    updated = author_review.confirm_reading(outline, question["retain"])["outline"]
    assert author_review.story(updated, turns)["checks"][0]["status"] == "ok"
    updated["events"][0]["text"] = "低头微笑"
    assert author_review.story(updated, turns)["checks"][0]["status"] == "ask"


@pytest.mark.parametrize("kind", ["camera", "split", "action", "order", "speech"])
def test_directing_notes_do_not_change_chat_owners(kind):
    bubbles = [dict(sender=s, text=t) for s,t in zip("XYYX", ["钥匙呢", "在门上", "别拔", "……"])]
    note = "用近景" if kind == "camera" else "调整表演"
    def answer(people):
        return dict(lines=[dict(speaker=s,text=b["text"]) for s,b in zip(people,bubbles)],
                    directives=[dict(kind=kind,evidence=note)])
    c = Model(answer("甲乙乙乙"), answer("甲乙乙甲"))
    read = material.interpret(c, note, "\n".join(b["text"] for b in bubbles), bubbles=bubbles)
    assert [line["speaker"] for line in read["lines"]] == list("甲乙乙甲")
    events = [dict(type="dialogue",actor=r["speaker"],text=r["text"]) for r in read["lines"]]
    events[1]["actor"] = "甲"
    with pytest.raises(ValueError, match="乙"):
        material.check_replies(material.checked(read)["lines"], events)


def test_chat_reassignment_is_scoped_and_requires_author_evidence():
    bubbles = [dict(sender=s, text=t) for s,t in zip("ABAA", ["哪天", "周末", "周六", "！"])]
    note = "第三句交给乙"
    def answer(people):
        return dict(lines=[dict(speaker=s,text=b["text"]) for s,b in zip(people,bubbles)],
                    directives=[dict(kind="speech",evidence=note,reassign=[3])])
    c = Model(answer("甲乙乙乙"),answer("甲乙乙甲"))
    result = material.interpret(c,note,"哪天\n周末\n周六\n！",bubbles=bubbles)
    assert [r["speaker"] for r in result["lines"]] == list("甲乙乙甲")
    bad = answer("甲乙乙甲")
    bad["directives"][0].update(evidence="周六")
    with pytest.raises(ValueError):
        material.interpret(Model(bad,bad),"按图写作","哪天\n周末\n周六\n！",bubbles=bubbles)


def test_partial_or_repeated_text_does_not_prove_a_sender_swap():
    rows = [dict(speaker="甲", sender="X", text="好"), dict(speaker="乙", sender="Y", text="你好")]
    events = [dict(type="dialogue", actor="甲", text="可以"), dict(type="dialogue", actor="乙", text="你好")]
    assert material.coverage(rows, events)[0]["note"]
    material.check_replies(rows, events)
    # A reply reassigned by the author and an unchanged one can have the same text.
    material.check_replies(rows[:1], [dict(type="dialogue", actor=actor, text="好") for actor in "乙甲"])


def test_style_only_revision_keeps_story_and_uses_author_evidence(monkeypatch):
    from webapp.services import story_outline
    original = "甲：你好"
    intent = material.merge(dict(lines=[dict(speaker="甲", text="你好")]), [original])
    old = dict(roles=[dict(name="甲")], events=[dict(type="dialogue", actor="甲", text="你好")],
               setting="客厅", language="zh", intent=intent)
    request = "把全片改成可爱的3D动画"
    change = dict(visual_style="可爱 3D 卡通", style_evidence=request, style_only=True)
    provider = Model(change)
    provider.invoke = lambda messages, **kw: json.dumps(next(provider.outputs))
    result = story_outline.understand(provider, [dict(content=original),dict(outline=old),dict(content=request)])
    assert result["outline"]["intent"]["visual_style"] == "可爱 3D 卡通"
    assert result["outline"]["events"] == old["events"] and "visual_style" not in old["intent"]
    assert "visual_style" not in material.merge(change, ["更改角色站位"], intent)
    assert "visual_style" not in material.merge(change, ["读图",request,""], intent)
