"""Semantic checks on the author's current version, before casting or rendering."""
from copy import deepcopy
import json

import pytest

from test_production_review import phone_call
from webapp.services import author_review as review


def story():
    return dict(roles=[dict(name="甲")], setting="", language="zh", events=[
        dict(actor="甲", type="action", text="转身"),
        dict(actor="甲", type="dialogue", text="我来吧。")])


def responses(monkeypatch, *outputs):
    seen = []

    class Connector:
        def invoke(self, messages, **kwargs):
            seen.append(json.loads(messages[1]["content"]))
            return json.dumps(outputs[min(len(seen), len(outputs))-1], ensure_ascii=False)

    monkeypatch.setattr(review.autodraft, "_connector", Connector)
    return seen


def test_requirements_trace_ocr_and_edits_not_assistant_guesses(client, monkeypatch):
    current = story()
    history = [dict(role="user", content="改编", image_text="甲说我来吧。"),
               dict(role="assistant", content="模型猜测", outline=current),
               dict(role="user", content="台词不变", performance={"note": "要微笑"}),
               dict(role="assistant", outline=current)]
    answer = dict(checks=[
        dict(turn=1, event=2, status="ok", note="保留原话", evidence="甲说我来吧"),
        dict(turn=2, event=2, status="issue", note="缺少表情", evidence="微笑", fix="加上微笑")])
    bad = deepcopy(answer)
    bad["checks"][0]["evidence"] = "模型猜测"
    seen = responses(monkeypatch, bad, answer)
    result = client.post("/api/scripts/review", json=dict(stage="story", messages=history, outline=current))
    assert result.status_code == 200
    assert result.json["checks"][1]["location"] == "第 1 幕第 2 条"
    assert len(seen) == 2 and "模型猜测" not in str(seen)


@pytest.mark.parametrize(("number", "classification", "expected"), [
    (1, "action", "action"), (1, "rewrite", "rewrite"), (2, "", "rewrite"), (0, "action", "rewrite"),
])
def test_only_scoped_action_repairs_offer_quick_preview(monkeypatch, number, classification, expected):
    history = [dict(role="user", content="甲微笑"), dict(role="assistant", outline=story())]
    row = dict(turn=1, event=number, status="issue", note="遗漏微笑", evidence="微笑",
               fix="补充微笑", repair=classification)
    responses(monkeypatch, dict(checks=[row]))
    assert review.story(story(), history)["checks"][0]["repair"] == expected


def test_wrong_turn_and_event_are_not_accepted(monkeypatch):
    history = [dict(role="user", content="甲转身"), dict(role="assistant", outline=story())]
    row = dict(turn=1, event=3, status="ok", note="保留原话", evidence="转身")
    responses(monkeypatch, dict(checks=[]), dict(checks=[dict(row, turn=2)]), dict(checks=[row]))
    with pytest.raises(ValueError, match="事件编号"):
        review.story(story(), history)


def phone_history():
    from webapp.services import material
    text = "在吗？\n在。\n？？？"
    lines = [dict(speaker=a, text=t) for a,t in zip("甲乙甲", text.splitlines())]
    initial = dict(roles=[dict(name="甲"), dict(name="乙")],
                   intent=material.merge(dict(lines=lines), [text]),
                   events=[dict(actor=r["speaker"], text=r["text"], type="dialogue") for r in lines])
    decision = review.confirm_reading(initial, dict(
        event=3, source="？？？", actor="甲", type="dialogue", text="啥？"))
    current = decision["outline"]
    history = [dict(role="user", content="根据图片写作", image_text=text),
               dict(role="assistant", outline=initial)]
    for note in (decision["evidence"], "两人分屏", "取消分屏，各在自己家中。保留‘在。’"):
        history.extend([dict(role="user", content=note), dict(role="assistant", outline=current)])
    return current, history


def test_marks_already_staged_as_action_ask_once_and_retain(monkeypatch):
    _, history = phone_history()
    initial = history[1]["outline"]
    initial["events"][-1].update(type="action", text="愣住")
    responses(monkeypatch, dict(checks=[dict(event=3, turn=1, evidence="？？？",
                                            status="ask", note="是否保持无声？")]))
    result = review.story(initial, history[:2])
    [question] = result["checks"]
    assert question["event"] == 3
    decision = review.confirm_reading(initial, question["retain"])
    assert [r["text"] for r in decision["outline"]["intent"]["lines"]] == ["在吗？", "在。"]
    assert decision["outline"]["events"][-1]["text"] == "愣住"


def test_review_original_and_confirmed_turns_stay_distinct(monkeypatch):
    current, history = phone_history()
    def check(system, data, parse):
        a, b, c, d = data["作者要求"]
        assert "？？？" in a["依据"].values() and "啥？" not in a["依据"].values()
        assert history[2]["content"] in b["依据"].values()
        assert "啥？" in b["依据"].values()
        keys = [r["台词依据"] for r in data["当前事件表"]]
        assert a["依据"][keys[1]] == "在。" and b["依据"][keys[2]] == "啥？"
        def row(key, event):
            return dict(evidence_id=key, event=event, status="ok", note="符合")
        rows = [row(keys[0],1), row(keys[2],3), row(next(iter(c["依据"])),0), row(next(iter(d["依据"])),0)]
        [old_key] = a["已替换标点"]
        assert a["已替换标点"][old_key] == keys[2]
        flagged = parse(dict(checks=[dict(row(old_key,3),status="issue",note="遗漏标点"),
                                     dict(rows[1],status="issue",note="当前台词语气不符"),*rows[2:]]))
        assert [c["status"] for c in flagged["checks"][:2]] == ["superseded","issue"]
        with pytest.raises(ValueError, match=keys[2]):
            parse(dict(checks=[rows[0],row(keys[1],3),*rows[2:]]))
        with pytest.raises(ValueError, match=keys[2]):
            parse(dict(checks=[rows[0], row("INVALID",3),*rows[2:]]))
        repeated = parse(dict(checks=[rows[0],dict(rows[1], status="ask"),*rows[2:]]))
        assert repeated["checks"][1]["status"] == "ok"
        return parse(dict(checks=rows))
    monkeypatch.setattr(review,"_ask",check)
    report = review.story(current,history)
    assert [c["turn"] for c in report["checks"]] == [1,2,3,4]
    assert history[1]["outline"]["events"][2]["text"] == "？？？"
    assert current["events"][2]["text"] == "啥？"


def test_review_invalid_id_is_logged_privately_and_cannot_pass(client, monkeypatch, tmp_path):
    import sqlite3
    from webapp import config
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path/"settings.json")
    rows = [dict(evidence_id="untrusted text", event=1, status="ok", note="保留")]
    seen = responses(monkeypatch, dict(checks=rows))
    history = [dict(role="user", content="私人剧情"),dict(role="assistant",outline=story())]
    result = client.post("/api/scripts/review", json=dict(stage="story", outline=story(), messages=history))
    assert len(seen) == 3
    assert result.json["incomplete"] and "编号" not in result.json["warning"]
    assert result.json["trace_id"] == result.headers["X-Story-Trace"]
    with sqlite3.connect(tmp_path/"story-diagnostics.sqlite3") as db:
        logs = db.execute("select event,detail from story_steps where trace=?", (result.json["trace_id"],)).fetchall()
    assert "invalid_reference" in str(logs)
    assert "私人剧情" not in str(logs) and "untrusted text" not in str(logs)


def test_issue_without_an_edit_does_not_discard_the_review(monkeypatch):
    seen = responses(monkeypatch, dict(checks=[
        dict(turn=1, event=1, evidence="微笑", status="issue", repair="action", note="没有微笑")]))
    result = review.story(story(), [dict(role="user", content="甲微笑"), dict(role="assistant")])
    assert len(seen) == 1
    [issue] = result["checks"]
    assert issue["status"] == "issue" and not issue["fix"] and not issue.get("repair")


def test_action_error_never_leaks_model_instructions(client, monkeypatch):
    def fail(*args):
        raise ValueError("事件 5 请重新生成 JSON")
    monkeypatch.setattr(review, "repair_actions", fail)
    res = client.post("/api/scripts/review", json=dict(stage="repair_actions", outline=story(), instruction="微笑"))
    assert res.status_code == 400 and "事件" not in res.json["error"] and "保留" in res.json["error"]


def test_small_patch_keeps_line_and_original(client, monkeypatch):
    original = story()
    responses(monkeypatch, dict(changes=[dict(event=1, op="delete"),
                                         dict(event=2, op="before", text="压低声音微笑")]))
    res = client.post("/api/scripts/review", json=dict(stage="repair_actions", outline=original, instruction="只微笑"))
    assert res.status_code == 200
    events = res.json["outline"]["events"]
    assert events[0]["text"] == "压低声音微笑" and events[1] == original["events"][1]
    assert original == story()


@pytest.mark.parametrize("change", [
    dict(event=2, op="delete"), dict(event=2, op="replace", text="改词"),
    dict(event=1, op="replace", actor="乙", text="微笑"),
    dict(event=2, op="before", text="笑着说我来吧。")])
def test_patch_cannot_change_voices_or_embed_dialogue(monkeypatch, change):
    responses(monkeypatch, dict(changes=[change]))
    with pytest.raises(ValueError):
        review.repair_actions(story(), "微笑")


def test_before_accepts_repeated_speaker_but_not_an_actor_change(monkeypatch):
    original = story()
    change = dict(event=2, op="before", text="甲转过身，直视乙", actors=["甲"])
    seen = responses(monkeypatch, dict(changes=[change]))
    result = review.repair_actions(original, "说话前转过身，直视乙")
    assert len(seen) == 1
    assert result["outline"]["events"][-2:] == [
        dict(actor="甲", type="action", text="转过身，直视乙"), original["events"][1]]
    for actors in (["乙"], ["甲", "乙"]):
        responses(monkeypatch, dict(changes=[dict(change, actors=actors)]))
        with pytest.raises(ValueError):
            review.repair_actions(original, "说话前转过身，直视乙")


def test_review_uses_current_row_for_quoted_inline_action(monkeypatch):
    current = story()
    current["events"][1]["during"] = dict(text="低头", en="lowering the head")
    responses(monkeypatch, dict(checks=[dict(turn=1, event=2, evidence="低头", status="issue",
        note="第1幕第3条仍写有“低头”", fix="删除第1幕第3条的“低头”，保留原话。")]))
    result = review.story(current, [dict(role="user", content="去掉低头"), dict(role="assistant")])
    issue = next(c for c in result["checks"] if c["status"] == "issue")
    assert issue["location"] == "第 1 幕第 2 条"
    assert "第1幕第2条" in issue["note"] and "第1幕第2条" in issue["fix"]


def test_camera_plan_is_only_advice(monkeypatch):
    board = phone_call()
    plan = dict(cuts=[dict(event=2, framing="close_up")])
    responses(monkeypatch, dict(checks=[dict(event=2, note="表情不清", fix="切近景")], plan=plan))
    result = review.camera(board, board["shots"][0]["id"])
    assert result["plan"] == plan
    assert result["checks"][0]["shot"] == 1
    assert board == phone_call()


def test_joint_reaction_must_use_declared_people(monkeypatch):
    base = story()
    base["roles"].append(dict(name="乙"))
    change = dict(event=1, op="replace", actors=["甲", "乙"], text="甲转身，乙毫无反应")
    responses(monkeypatch, dict(changes=[dict(change, actors=["甲", "丙"])]), dict(changes=[change]))
    events = review.repair_actions(base, "补上乙没有反应")["outline"]["events"]
    assert events[0]["actors"] == ["甲", "乙"]
    assert events[1] == base["events"][1]
    responses(monkeypatch, dict(changes=[dict(change, actors=["甲"], text="转身")]))
    single = review.repair_actions(dict(base, events=events), "去掉重复反应")["outline"]["events"]
    assert single == base["events"]


@pytest.mark.parametrize("plan", [dict(cuts=[dict(event=4, framing="close_up")]),
                                  dict(events=[]), dict(starts=[1]), dict(cuts=[dict(event=1, framing="close_up")])])
def test_camera_rejects_out_of_scope_and_unusable_plans(monkeypatch, plan):
    board = phone_call()
    seen = responses(monkeypatch, dict(checks=[dict(event=2, note="表情不清", fix="切近景")], plan=plan))
    result = review.camera(board, board["shots"][0]["id"])
    assert not result["plan"] and result["warning"] and result["checks"]
    assert len(seen) == 3
    assert board == phone_call()


def counter_story():
    story = dict(roles=[dict(name=n) for n in ("顾客", "插队大姐", "服务员")], setting="点餐柜台",
                 events=[dict(actor=actor, type=kind, text=text) for actor,kind,text in [
                     ("顾客", "action", "安静排在点餐柜台前，视线朝向柜台内的红豆派"),
                     ("插队大姐", "action", "突然从顾客身后窜到前面，探身越过顾客挤向点餐位置"),
                     ("顾客", "action", "身体重心一顿，点单的手从柜台前收回"),
                     ("插队大姐", "dialogue", "两个红豆派 快点我赶时间"),
                     ("服务员", "dialogue", "不好意思 是这位女士先来的 请您排队"),
                     ("插队大姐", "action", "肩膀后缩，撇着嘴，不情愿地退到顾客身后"),
                     ("顾客", "thought", "直接全买走"),
                     ("顾客", "dialogue", "红豆派还有几个"),
                     ("服务员", "dialogue", "九十五个")]])
    story["events"][6]["staging"] = dict(
        mode="fantasy", place="红豆派穹顶", scene="红豆派铺满托盘", scene_en="Trays of red bean pies.",
        performance="下颌绷紧，眉头压低，目光直直望向前方。", performance_en="Character 1 clenches her jaw.",
        resume="回到点餐柜台", resume_en="Back at the counter.")
    return story


def test_keep_counter_opening_is_scoped_reversible_and_survives_unrelated_edits(client, monkeypatch):
    current = counter_story()
    history = [dict(role="user", content="正在点餐，大姐插队"), dict(role="assistant", outline=current)]
    issue = dict(turn=1, event=1, evidence="正在点餐", status="issue", repair="action",
                 note="顾客安静排在柜台前，未明确其正在点餐。", fix="让顾客伸手点餐。")
    other = dict(issue, note="顾客视线偏离柜台。", fix="让顾客看向柜台。")
    seen = responses(monkeypatch, dict(checks=[issue, other]))
    check = review.story(current, history)["checks"][0]
    response = client.post("/api/scripts/review", json=dict(stage="keep_review", outline=current, choice=check))
    assert response.status_code == 200 and len(seen) == 1
    kept = response.json["outline"]
    assert kept["events"] == review.story_outline.checked(current)["events"]
    decision, = kept["intent"]["kept_reviews"]
    assert decision["location"] == "第 1 幕第 1 条" and decision["note"] == check["note"]
    assert not kept["intent"]["directives"]
    kept["intent"] = review.material.merge({"directives":[{"kind":"action", "evidence":"让大姐退后"}],
                                            "kept_reviews":[]}, ["让大姐退后"], kept["intent"])
    kept["events"][5]["text"] = "大姐退后一步"
    report = review.story(kept, history)
    assert [c["status"] for c in report["checks"]] == ["kept", "issue"]
    assert seen[-1]["作者已确认保留"][0]["位置"] == decision["location"]
    assert "kept_reviews" not in seen[-1]["当前稿"]["intent"]
    issue["note"] = "顾客还没有开始点餐。"
    assert review.story(kept, history)["checks"][0]["status"] == "kept"
    restored = review.keep_review(kept, {"undo":decision["key"]})["outline"]
    assert "kept_reviews" not in restored["intent"]
    assert review.story(restored, history)["checks"][0]["status"] == "issue"
    kept["events"][0]["text"] = "顾客转身离开柜台"
    assert "kept_reviews" not in review.story_outline.checked(kept)["intent"]
    assert review.story(kept, history)["checks"][0]["status"] == "issue"
    assert "作者已确认保留" not in seen[-1]


def test_keep_whole_story_question_cannot_hide_another_source_or_changed_script(monkeypatch):
    current = story()
    history = [dict(role="user", content="停下，然后问好"), dict(role="assistant", outline=current)]
    ask = dict(event=0, turn=1, status="ask", note="是否需要停顿？", evidence="停下")
    other = dict(ask, evidence="问好")
    responses(monkeypatch, dict(checks=[ask, other]))
    check = review.story(current, history)["checks"][0]
    kept = review.keep_review(current, check)["outline"]
    assert [c["status"] for c in review.story(kept, history)["checks"]] == ["kept", "ask"]
    kept["events"][1]["text"] = "您好。"
    assert "kept_reviews" not in review.story_outline.checked(kept)["intent"]


@pytest.mark.parametrize("extra", [{"source":"？", "marks":True}, {"source":"你好"}, {"location":"第 3 幕第 1 条"}])
def test_keep_review_does_not_replace_required_readings_or_bind_stale_rows(extra):
    check = dict(event=1, status="ask", evidence="问好", note="是否问好", location="第 1 幕第 1 条")
    with pytest.raises(ValueError):
        review.keep_review(story(), {**check, **extra})


def test_one_thought_can_occupy_two_visible_rows_without_renumbering(monkeypatch):
    current = counter_story()
    history = [dict(role="user", content="顾客心想直接全买走"), dict(role="assistant", outline=current)]
    bad = dict(turn=1, event=7, evidence="直接全买走", status="issue",
               note="第2幕条1与条2均标为事件7，导致事件序号重复；条2应承接为下一事件，后续序号也应顺延。",
               fix="将第2幕条2标为事件8，并将后续事件号依次顺延为9—12；剧情内容和先后不变。")
    good = dict(turn=1, event=7, evidence="直接全买走", status="ok", note="顾客的心声已保留。")
    seen = responses(monkeypatch, dict(checks=[bad]), dict(checks=[good]))
    result = review.story(current, history)
    rows = seen[0]["当前事件表"]
    assert [r["事件"] for r in rows] == list(range(1, 10))
    assert rows[6]["配套动作"] == {"条":1, "内容":current["events"][6]["staging"]["performance"]}
    assert rows[6]["幕"] == rows[6]["条"] == 2 and rows[6]["内容"] == "直接全买走"
    assert len(seen) == 2 and result["checks"][0]["status"] == "ok"
    assert result["checks"][0]["location"] == "第 2 幕第 2 条"
    assert current == counter_story()


def test_unusable_review_is_not_presented_as_failure_or_success(client, monkeypatch):
    current = counter_story()
    history = [dict(role="user", content="顾客压着火"), dict(role="assistant", outline=current)]
    finding = dict(turn=1, event=7, evidence="压着火", status="issue", note="表情不符", fix="调整 event_007")
    seen = responses(monkeypatch, dict(checks=[finding]))
    response = client.post("/api/scripts/review", json=dict(stage="story", messages=history, outline=current))
    assert response.status_code == 200 and response.json["incomplete"] and response.json["checks"] == []
    assert len(seen) == 3
    real = dict(finding, entry=1, fix="顾客收紧下颌，压住火气。")
    responses(monkeypatch, dict(checks=[real]))
    check = review.story(current, history)["checks"][0]
    assert check["status"] == "issue" and check["location"] == "第 2 幕第 1 条"


def test_camera_uses_one_row_per_performance_and_retries_internal_ids(monkeypatch):
    from test_story_cases import load_board
    invalid = dict(event=8, note="请看event_008", fix="切近景")
    valid = dict(event=8, entry=1, note="顾客皱眉时可以拉近", fix="切近景")
    seen = responses(monkeypatch, dict(checks=[invalid]), dict(checks=[valid]))
    result = review.camera(load_board("counter"))
    assert len(seen) == 2
    assert len(seen[0]["审核表"]) == len(seen[0]["全局事件"]) == 14
    assert result["checks"][0]["location"] == "第 2 幕第 1 条"
    assert result["checks"][0]["shot"] == 2
    responses(monkeypatch, dict(checks=[invalid]))
    result = review.camera(load_board("counter"))
    assert result["incomplete"] and not result["checks"] and not result["plan"]


def test_a_literal_in_a_script_is_not_an_internal_label(monkeypatch):
    current = story()
    current["events"][1]["text"] = "还有事件7的记录吗？"
    history = [dict(role="user", content="问起档案"), dict(role="assistant", outline=current)]
    issue = dict(turn=1, evidence="问起档案", event=2, status="ask", note="「事件7」指的是哪份档案？")
    seen = responses(monkeypatch, dict(checks=[issue]))
    assert review.story(current, history)["checks"][0]["status"] == "ask" and len(seen) == 1


def moved_action():
    old = story()
    current = deepcopy(old)
    current["events"][:0] = [
        dict(actor="甲", type="action", text="停在门前"),
        dict(actor="甲", type="thought", text="要进去吗？", staging=dict(
            mode="fantasy", scene="空房间", scene_en="An empty room.",
            performance="抬头", performance_en="Character 1 looks up.",
            resume="回到门前", resume_en="Back at the door."))]
    history = [dict(role="user", content="在门口转身"), dict(role="assistant", outline=old),
               dict(role="user", content="在第1幕的第1条前面加一段心声"), dict(role="assistant", outline=current)]
    return current, history


@pytest.mark.parametrize("order", [{}, dict(anchor_event=1, relation="before"),
                                  dict(anchor_event=3, relation="before")])
def test_stale_order_finding_rechecked_against_moved_action(monkeypatch, order):
    current, history = moved_action()
    base = dict(status="ok", turn=1, event=3, evidence="转身", note="保留")
    false = dict(status="issue", turn=2, event=2, evidence="加一段心声",
                 note="站在门前出现在心声之前", fix="把心声移到原第1条前", **order)
    fixed = dict(status="ok", turn=2, event=2, evidence="加一段心声", note="心声已在转身之前")
    seen = responses(monkeypatch, dict(checks=[base, false]), dict(checks=[base, fixed]))
    result = review.story(current, history)
    assert len(seen) == 2
    move = seen[0]["作者要求"][1]["条目移位"]
    assert move["当前事件"] == 3 and "第3幕第1条" in move["现位置"] and "转身" in move["原位置"]
    assert "要进去吗" in move["当前上一条"]
    assert [c["status"] for c in result["checks"]] == ["ok","ok"]
    assert "停在门前" not in str(seen[0]["作者要求"][1]["依据"])


@pytest.mark.parametrize("problem", ["", "wrong_actor", "missing", "duplicate", "same_source"])
def test_new_quote_before_an_older_line_keeps_source_checks(monkeypatch, problem):
    current, history = moved_action()
    original = dict(id="l1", speaker="甲", text="我来吧。")
    added = dict(id="l2", speaker="甲", text="要进去吗？")
    history[0]["content"] += "，我来吧。"
    history[1]["outline"]["intent"] = dict(lines=[original], directives=[])
    history[2]["content"] += "，要进去吗？"
    current["intent"] = dict(lines=[original, added], directives=[])
    if problem == "wrong_actor":
        added["speaker"] = "乙"
    elif problem == "missing":
        current["events"][1]["text"] = "别过去。"
    elif problem == "duplicate":
        current["events"].append(dict(actor="甲", type="dialogue", text=added["text"]))
    elif problem == "same_source":
        history[0]["content"] += added["text"]
        history[1]["outline"]["intent"]["lines"].append(added)
    checks = [dict(status="ok", turn=1, event=3, evidence="转身", note="保留"),
              dict(status="ok", turn=2, event=2, evidence="加一段心声", note="心声在转身前")]
    responses(monkeypatch, dict(checks=checks))
    result = review.story(current, history)
    note = result["speech"][1]["note"]
    expected = {"wrong_actor":"发言人", "missing":"未找到", "duplicate":"次数", "same_source":"顺序"}
    if problem:
        assert expected[problem] in note
        assert any(c["status"] in ("ask", "issue") for c in result["checks"])
    else:
        assert not note
        assert all(c["status"] == "ok" for c in result["checks"])


def test_relocating_a_previous_turns_quote_does_not_pin_it_to_the_end(monkeypatch):
    current, history = moved_action()
    old = history[1]["outline"]
    history[0]["content"] += "，我来吧。"
    old["intent"] = dict(lines=[dict(id="l1", speaker="甲", text="我来吧。")], directives=[])
    interim = deepcopy(old)
    interim["events"].append(dict(actor="甲", type="dialogue", text="要进去吗？"))
    interim["intent"]["lines"].append(dict(id="l2", speaker="甲", text="要进去吗？"))
    current["intent"] = deepcopy(interim["intent"])
    history[2:2] = [dict(role="user", content="加一句要进去吗？"), dict(role="assistant", outline=interim)]
    checks = [dict(status="ok", turn=1, event=3, evidence="转身", note="保留"),
              dict(status="superseded", turn=2, event=2, evidence="要进去吗？", note="改为心声"),
              dict(status="ok", turn=3, event=2, evidence="加一段心声", note="心声已在转身前")]
    seen = responses(monkeypatch, dict(checks=checks))
    result = review.story(current, history)
    assert seen[0]["作者要求"][-1]["条目移位"]["当前事件"] == 3
    assert [r["event"] for r in result["speech"]] == [4, 2]
    assert [c["status"] for c in result["checks"]] == ["ok", "superseded", "ok"]


def test_repeated_stale_advice_cannot_pass_or_mutate_the_draft(monkeypatch):
    current, history = moved_action()
    before = deepcopy(current)
    checks = [dict(status="ok", turn=1, event=3, evidence="转身", note="保留"),
              dict(status="issue", turn=2, event=2, evidence="加一段心声", note="顺序不对",
                   fix="把心声移到原第1条前", anchor_event=3, relation="before")]
    seen = responses(monkeypatch, dict(checks=checks))
    with pytest.raises(review.ReviewIncomplete):
        review.story(current, history)
    assert len(seen) == 3
    assert current == before


@pytest.mark.parametrize("relation", ["after", "other"])
def test_real_order_or_content_problem_is_still_reported(monkeypatch, relation):
    current, history = moved_action()
    history[2]["content"] = "在第1幕第1条后面加一段心声，演得紧张些"
    checks = [dict(status="ok", turn=1, event=3, evidence="转身", note="保留"),
              dict(status="issue", turn=2, event=2, evidence="加一段心声", note="仍需修改",
                   fix="调整", anchor_event=3, relation=relation)]
    seen = responses(monkeypatch, dict(checks=checks))
    assert review.story(current, history)["checks"][1]["status"] == "issue"
    assert len(seen) == 1


def test_never_guess_an_edited_or_duplicate_row():
    from webapp.services.material import row_guide
    from webapp.services.story_outline import _reading_refs
    current, history = moved_action()
    old = _reading_refs(history[1]["outline"])
    rows = _reading_refs(current)
    text = history[2]["content"]
    assert "条目移位" in row_guide(text, old, rows)
    assert "条目移位" not in row_guide(text, old, rows + [rows[-2]])
    assert "条目移位" not in row_guide(text, old, old)
    assert "条目移位" not in row_guide("第1条到第2条", old, rows)
    assert "条目移位" not in row_guide(text, old, [dict(r, 内容="慢慢转身") for r in rows])
    assert "条目移位" not in row_guide(text, old, [dict(r, 人物="乙") for r in rows])
