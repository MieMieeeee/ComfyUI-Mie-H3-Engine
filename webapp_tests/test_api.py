"""The HTTP surface: every page and every API route."""

from __future__ import annotations

import io
import json
import pathlib

import pytest

from webapp import config
from webapp.services import comfy, library

from conftest import PNG_1x1
from conftest import PNG_1x1, WAV_1S
from test_library import SCRIPT


def test_every_page_serves(client):
    for path in ("/", "/llm", "/assets", "/scripts", "/video"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert b"ComfyUI-Mie" in response.data, path


def test_the_health_check_names_the_running_version(client):
    """F01: a long-lived workbench can outlive its files. The health
    answer has to say WHICH code the process is, so a mixed instance
    (new static files, old routes) can be told apart."""
    data = client.get("/api/health").get_json()
    assert data["status"] == "ok"
    version = data.get("version") or ""
    assert version, "the health check must carry the process's version"


def test_static_files_carry_the_process_version(client):
    """The page stamps its static URLs with the SAME version the health
    check reports: files swapped under a live process stop matching the
    stamp, and the mismatch is visible from the page source alone.

    The front end is split into one file per page/infrastructure, so
    every one of them has to carry the stamp - not just the first."""
    body = client.get("/").data.decode("utf-8")
    import re
    names = ("api", "shell", "llm", "assets", "scripts-intake",
             "scripts-editor", "video", "history")
    versions = set()
    for name in names:
        stamped = re.findall(r"/static/js/%s\.js\?v=([^\"']+)" % name, body)
        assert stamped, "%s must be stamped with the process version" % name
        versions.update(stamped)
        assert client.get("/static/js/%s.js" % name).status_code == 200
    assert len(versions) == 1, versions
    assert "v%s" % versions.pop() in body  # the footer shows the same one


def test_the_theme_is_in_the_page(client):
    body = client.get("/").data.decode("utf-8")
    assert "theme-injector" in body
    assert "--bg-app" in body, "the design tokens must be injected"


def test_the_theme_is_not_double_wrapped(client):
    """A nested <style> is parsed as an invalid selector and dropped, so
    the page would render with the default tokens."""
    body = client.get("/").data.decode("utf-8")
    injector = body.split('<style id="theme-injector">')[1].split("</style>")[0]
    assert "<style" not in injector, injector[:120]
    assert injector.strip().startswith(":root")


def test_the_theme_can_be_chosen(client):
    response = client.post("/api/theme", json={"theme": "cyber-blue"})
    assert response.get_json()["theme"] == "cyber-blue"
    assert 'data-theme="cyber-blue"' in client.get("/").data.decode("utf-8")


def test_an_unknown_theme_falls_back(client):
    assert client.post("/api/theme", json={"theme": "nope"}).get_json()[
        "theme"] == "forest-island"


def test_the_asset_listing(client):
    payload = client.get("/api/assets").get_json()
    assert payload["ok"] is True
    assert "characters" in payload and "scenes" in payload


def test_a_character_can_be_created_and_read_back(client):
    response = client.post(
        "/api/assets/character",
        data={"name": "接口角色", "description": "描述", "voice": "male voice",
              "image": (io.BytesIO(PNG_1x1), "portrait.png")},
        content_type="multipart/form-data")
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["status"] == "created"

    data = client.get("/api/assets/character/接口角色").get_json()
    assert data["description"] == "描述"
    assert data["image"].startswith("data:image/png;base64,")


def test_a_missing_asset_is_a_404(client):
    assert client.get("/api/assets/character/不存在").status_code == 404


def test_script_chat_uses_current_connector_and_preserves_turn_order(client, monkeypatch):
    from webapp.services import intake

    calls = []

    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages)
            return "先确认是否保留狮子的原话。"

    monkeypatch.setattr(intake, "_connector", Connector)
    turns = [{"role": "user", "content": "小兔子问幸福。"},
             {"role": "assistant", "content": "保留原话吗？"},
             {"role": "user", "content": "保留。"}]
    response = client.post("/api/scripts/chat", json={"messages": turns})
    assert response.status_code == 200
    assert response.get_json()["reply"] == "先确认是否保留狮子的原话。"
    assert calls[0][1:] == turns
    assert client.post("/api/scripts/chat", json={"messages": [dict(turns[0], role="system")]}).status_code == 400
    assert len(calls) == 1


def test_recommended_solo_retries_invisible_cast_and_grouped_questions(client, monkeypatch):
    from webapp.services import intake
    cast = {"roles": [{"name":"演员"}],
            "scenes":[{"name":"舞台", "en":"stage", "blocking":{"演员":"台中"}}]}
    rows = [{"actor":"演员", "type":kind, "text":text} for kind, text in [
        ("action", "托腮"), ("dialogue", "夜店？酒店？"), ("action", "眯眼"), ("dialogue", "晒太阳？")]]
    results = iter([{"lines":[],"directives":[]},{"roles":[{"name":"旁白", "presence":"off_screen"}]}, cast,
                    {"events": [rows[0], dict(rows[1], text="夜店？酒店？晒太阳？")]}, {"events":rows}, {"issue":""}])
    calls = []

    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages)
            return json.dumps(next(results))

    monkeypatch.setattr(intake, "_connector", Connector)
    request = {"mode":"synopsis","messages":[{"role":"user", "content":"夜店？酒店？\n晒太阳？\u200b",
               "performance":{"mode":"solo","note":"站在舞台中央"}}]}
    result = client.post("/api/scripts/chat",json=request).get_json()
    assert result["outline"]["events"] == rows
    assert "出镜" in calls[2][-1]["content"] and "逐条提问" in calls[4][-1]["content"]
    assert json.loads(calls[3][1]["content"])["补充演法"] == "站在舞台中央"
    assert "performance" not in result["outline"]


def test_direction_guards_keep_author_choices_and_silent_reactions():
    from webapp.services import performance as p
    cast = [{"name":"甲","presence":"on_screen"},{"name":"乙","presence":"on_screen"}]
    line = {"type":"dialogue","actor":"甲","text":"为什么？"}
    beat = {"type":"action","actor":"乙","text":"沉默对视一秒"}
    p.check_events([line,beat],cast,"duo",["为什么？"])
    with pytest.raises(ValueError,match="无声回应"):
        p.check_events([line],cast,"duo",["为什么？"])
    with pytest.raises(ValueError,match="逐条提问"):
        p.check_events([line],cast,"solo",["谁？"])
    p.check_events([line],cast,"solo",["为什么？"])
    context = {}
    mode, questions = p.prepare({"content":"“为什么？”........“不是…充1W…”","performance":{"mode":"dialogue"}}, context, "")
    assert "停顿" not in context and "结尾" not in context
    p.check_events([line, dict(line,actor="乙",text="不是…充1W…")],cast,mode,questions)
    with pytest.raises(ValueError,match="出镜"):
        p.check_cast([{"name":"旁白","presence":"off_screen"}])
    with pytest.raises(ValueError,match="演法"):
        p.direction({"performance":{"mode":"custom"}})


def test_first_synopsis_requires_cast_before_writing_events(client, monkeypatch):
    from webapp.services import intake

    roles = {"roles": [{"name": "顾客"}, {"name": "大姐"}],
             "scenes": [{"name": "柜台", "en": "counter", "blocking": {"顾客":"柜台前","大姐":"顾客身后"}}]}
    event = {"actor": "顾客", "type": "action", "text": "转头回敬插队的大姐。"}
    responses = iter([{"lines":[],"directives":[]},roles, {"events": [{**event, "actor":"我"}]}, {"events": [event]},
                      {"issue":""}, {"lines":[],"directives":[]}, roles, {}, {}, {}])
    calls = []

    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages)
            return json.dumps(next(responses))

    monkeypatch.setattr(intake, "_connector", Connector)
    request = {"mode": "synopsis", "messages": [{"role": "user", "content": "红豆派的故事"}]}
    response = client.post("/api/scripts/chat", json=request)
    result = response.get_json()
    assert result["reply"] == "顾客转头回敬插队的大姐。"
    assert result["outline"]["events"] == [event] and len(result["outline"]["roles"]) == 2
    assert [r["name"] for r in json.loads(calls[2][1]["content"])["人物表"]] == ["顾客", "大姐"]
    invalid = client.post("/api/scripts/chat", json=request)
    assert invalid.status_code == 400
    assert "##" not in invalid.get_json()["error"]


def test_cast_first_rename_and_late_entry_remain_bound_from_first_material(client, monkeypatch):
    from webapp.services import intake, story_outline

    scene = {"name":"车站", "en":"station", "blocking":{"售票员":"售票窗口内"}}
    queue = iter([
        {"lines":[{"speaker":"售票员","text":"我在。"}],"directives":[]},
        {"roles": [{"name": "售票员"}, {"name": "小林（我）", "presence": "off_screen"}], "scenes":[scene]},
        {"events": [{"actor": "小林", "type": "enter", "text": "推门进站"},
                    {"actor": "售票员", "type": "dialogue", "text": "我在。"}]},
        {"issue":""},
        {"lines":[],"directives":[]},
        {"roles": [{"name": "阿林", "was": "小林"}, {"name": "售票员"}], "scenes":[scene]},
        {"changes": []},
    ])
    class Connector:
        def invoke(self, messages, **options):
            return json.dumps(next(queue))

    monkeypatch.setattr(intake, "_connector", Connector)
    turns = [{"role": "user", "content": "我是小林，刚推门进站，售票员说：“我在。”"}]
    def ask():
        result = client.post("/api/scripts/chat", json={"mode":"synopsis", "messages":turns})
        assert result.status_code == 200, result.get_json()
        return result.get_json()
    first = ask()
    turns.extend([{"role":"assistant", "content":first["reply"], "outline":first["outline"]},
                  {"role":"user", "content":"把小林改名为阿林。"}])
    plan = story_outline.board_inputs(ask()["outline"])
    assert plan["event_locations"]["event_001"] == scene
    assert [r["name"] for r in plan["roles"]] == ["售票员", "阿林"]
    assert plan["roles"][1] == {"name":"阿林", "presence":"on_screen", "initially_visible":False}
    assert [(e["role"], e["text"]) for e in plan["events"]] == [(1, "推门进站"), (0, "我在。")]


def test_synopsis_revision_preserves_unedited_dialogue_and_recovers_from_invalid_edits(client, monkeypatch):
    from webapp.services import intake

    opening = "女顾客正在面包店点餐，"
    dialogue = "催服务员拿两个红豆派。服务员提醒大姐先来后到。"
    ending = "女顾客本想全买走，一听还有九十五个，转头问大姐急什么。"
    base = opening + "大姐插队，" + dialogue + "大姐排在她后面。" + ending
    turns = [{"role": "user", "content": "请根据图写作。", "image_text": "两个红豆派，快点我赶时间。"},
             {"role": "assistant", "content": base},
             {"role": "user", "content": "不需要描述大姐插队和排在我后面的部分"}]
    calls = []
    patch = json.dumps({"edits": [{"part": 2, "text": "大姐催服务员拿两个红豆派。"}, {"part": 4, "text": ""}]})
    replies = iter([patch, '{"edits":[{"part":99,"text":""}]}', patch,
                    '{"edits":[{"part":2,"text":""}]}', patch,
                    '{"edits":[{"part":2,"text":"催服务员拿两个红豆派。"}]}', patch])

    class Connector:
        def invoke(self, messages, **kwargs):
            assert turns[-1]["content"] in messages[3]["content"]
            assert turns[0]["image_text"] in messages[1]["content"]
            assert messages[2] == turns[-2]
            calls.append(messages[-1]["content"])
            if len(messages) > 4:
                assert messages[-2]["role"] == "assistant"
                assert "请修正" in messages[-1]["content"]
            return next(replies)

    monkeypatch.setattr(intake, "_connector", Connector)
    for expected_count in (1, 3, 5, 7):
        result = client.post("/api/scripts/chat", json={"mode": "synopsis", "messages": turns})
        assert result.get_json() == {"reply": opening + "大姐" + dialogue + ending, "image_text": ""}
        assert len(calls) == expected_count


def test_compound_synopsis_edit_keeps_speaker_and_conveys_intent(client, monkeypatch):
    from webapp.services import intake

    base = "点餐者正在柜台点餐时，一大姐突然插到前面，催服务员拿两个红豆派，她才不情愿地排到点餐者后面。点餐者本想直接把红豆派全买走，便大声问还有几个，服务员回答有九十五个。"
    instruction = "1 不需要大姐插队和排到后面的部分\n2 点餐者本想直接把红豆派全买走，需要具体的动作来展示"
    action = "点餐者拿出钱包，手指从第一盘红豆派一直划到最后一盘，"
    edits = [{"part": 2, "text": "大姐"}, {"part": 3, "text": ""}, {"part": 4, "text": action},
             {"part": 6, "text": ""}]

    class Connector:
        def invoke(self, messages, **kwargs):
            assert instruction in messages[-1]["content"]
            assert "2. 一大姐突然插到前面，【固定续文：催服务员拿两个红豆派，】" in messages[-1]["content"]
            return json.dumps({"edits": edits})

    monkeypatch.setattr(intake, "_connector", Connector)
    turns = [{"role": "user", "content": "红豆派"}, {"role": "assistant", "content": base},
             {"role": "user", "content": instruction}]
    response = client.post("/api/scripts/chat", json={"mode": "synopsis", "messages": turns})
    assert response.get_json()["reply"] == "点餐者正在柜台点餐时，大姐催服务员拿两个红豆派，" + action + "便大声问还有几个，服务员回答有九十五个。"


def test_synopsis_edit_keeps_complete_quotation_when_changing_its_lead():
    from webapp.services import intake

    quote = "说：“听见没有，还有这么多，急什么？”"
    parts = intake._synopsis_parts("点餐者转向身后的大姐" + quote)
    anchors = intake._dialogue_to_keep(parts, "不需要排到后面的部分")
    reply = json.dumps({"edits": [{"part": 1, "text": "点餐者转向大姐"}]})
    assert intake._apply_synopsis_edits(reply, parts, anchors, False)["reply"] == "点餐者转向大姐" + quote


def test_two_quoted_inner_monologues_preserve_previous_turn_and_viewpoint(client, monkeypatch):
    from webapp.services import intake

    opening = "点餐者在柜台点单，大姐催要两个红豆派，服务员提醒她排队。"
    gesture = "把装豆派的盘子往自己这边拖了拖"
    stock = "服务员回答有九十五个"
    middle = "便大声问还有几个，" + stock + "，"
    ending = "点餐者对大姐说：“听见没有，急什么？”"
    base = opening + gesture + "，作出要把它们全买走的样子，" + middle + ending
    request = f"1 “{gesture}”，我希望是用点餐者的内心戏来表达\n2 “{stock}”之后，需要先焦急再窃喜"
    intro = "点餐者暗想：“我全买走，看她买什么！”"
    reaction = "点餐者心头一紧，转念有了主意，偷偷一笑。"
    replies = iter([["我盯着红豆派。", reaction], [intro, "她十分焦虑。"], [intro, reaction]])

    class Connector:
        def invoke(self, messages, **kwargs):
            return json.dumps({"changes": next(replies)})

    monkeypatch.setattr(intake, "_connector", Connector)
    turns = [{"role": "user", "content": "红豆派"}, {"role": "assistant", "content": base},
             {"role": "user", "content": request}]
    result = client.post("/api/scripts/chat", json={"mode": "synopsis", "messages": turns})
    assert result.get_json()["reply"] == opening + intro + middle + reaction + ending


def test_insert_before_and_after_dialogue_keeps_actions_outside_the_spoken_line():
    from webapp.services import intake

    base = "小谷坐下。小夏说：“我到了。”小谷点头。"
    for direction, expected in (("前", "小谷坐下。小夏挥手。小夏说：“我到了。”小谷点头。"),
                                ("后", "小谷坐下。小夏说：“我到了。”小夏挥手。小谷点头。")):
        spans = intake._quoted_edit_spans(base, f"“我到了”之{direction}，加一个挥手动作。")
        result = intake._apply_quoted_changes(json.dumps({"changes": ["小夏挥手。"]}), base, spans)
        assert result["reply"] == expected


def test_unquoted_reaction_is_inserted_after_the_count_and_before_the_response():
    from webapp.services import intake

    base = "她原想全部买下。听服务员说还有九十五个后，她转身回敬大姐。"
    spans = intake._quoted_edit_spans(base, "听见九十五个后，再加一句点餐者的内心独白。")
    assert len(spans) == 1
    start, end, _ = spans[0]
    assert start == end and base[start:] == "她转身回敬大姐。"


def test_joining_edits_does_not_duplicate_an_untouched_beat():
    from webapp.services import intake

    parts = ["她问库存。", "得知有九十五个后，", "她转过头。"]
    patch = json.dumps({"edits": [{"part": 3, "text": "得知有九十五个后，她笑了。"}]})
    assert intake._apply_synopsis_edits(patch, parts, {}, False)["reply"] == "她问库存。得知有九十五个后，她笑了。"


def test_transition_note_follows_the_unique_event_and_keeps_unrelated_constraints():
    from webapp.services.autodraft import _align_transition_notes

    asset = {"roles": [{"id": "a", "name": "外婆"}, {"id": "b", "name": "小宁"}],
             "shots": [{"events": []}, {"events": [{"type": "exit", "character": "b"}]}],
             "constraints": "围巾仍由小宁持有。外婆在第二镜末尾离场，第三镜仅外婆在场。"}
    _align_transition_notes(asset)
    assert asset["constraints"] == "围巾仍由小宁持有。小宁在第二镜离场，第三镜仅外婆在场。"


def test_failed_contract_replans_from_author_brief_without_bypassing_validation(monkeypatch):
    from mie_craft.script import generator
    from webapp.services import autodraft

    calls = []
    class Planner:
        warnings = []

        def __init__(self, connector, timeout):
            pass

        def __call__(self, brief, count, **options):
            calls.append((brief, count, options))
            if len(calls) == 1:
                raise RuntimeError("storyboard asset validation failed after 3 attempts: wrong source actor")
            return {**SCRIPT, "name": "草稿"}

    monkeypatch.setattr(generator, "AssetStoryboardEnhancer", Planner)
    monkeypatch.setattr(autodraft, "_connector", lambda: object())
    assert autodraft.storyboard("concept", "父女一起撑伞。")["json"]["name"] == "草稿"
    assert calls[1][0].startswith(calls[0][0]) and "wrong source actor" in calls[1][0]
    assert calls[0][1:] == calls[1][1:]


def test_planner_repairs_punctuation_and_execution_without_reauthoring_events(monkeypatch):
    from webapp.services import autodraft
    from mie_craft.script.contract import validate_v2

    draft = json.loads(json.dumps(SCRIPT))
    draft["source_script"] = "甲：你好！"
    draft["execution"]["visible_state"] = "Character 1 does not move."
    class Connector:
        def invoke(self, messages, **kwargs):
            return json.dumps(draft)

    monkeypatch.setattr(autodraft, "execution_mirror", lambda *a, **kw: {"execution": SCRIPT["execution"]})
    connector = autodraft._StoryboardConnector(Connector())
    repaired = json.loads(connector.invoke([], max_tokens=8192))
    assert validate_v2(repaired)["shots"][0]["events"][0]["text"] == "你好！"
    draft["shots"][0]["events"][0]["text"] = "再见"
    assert json.loads(connector.invoke([], max_tokens=8192)) == draft


def test_dialogue_is_not_repeated_in_execution_directions(monkeypatch):
    from webapp.services import autodraft
    draft = json.loads(json.dumps(SCRIPT))
    draft["execution"]["directions"] = {"event_001":"Character 1 greets the viewer."}

    class Connector:
        def invoke(self, messages, **kwargs):
            return json.dumps(draft)

    monkeypatch.setattr(autodraft,"execution_mirror",lambda *a,**kw: pytest.fail("unexpected rewrite"))
    actual = json.loads(autodraft._StoryboardConnector(Connector()).invoke([]))
    assert not actual["execution"]["directions"]
    assert actual["shots"] == draft["shots"]


def test_review_of_inner_thought_cannot_replay_an_old_deleted_action():
    from webapp.services import intake

    turns = [{"role": "user", "content": "女孩在柜台点餐。"}, {"role": "assistant", "content": "她把盘子拉过来。她问价。"},
             {"role": "user", "content": "删掉拉盘子，换成内心独白。"}]
    draft = {"reply": "她心想：“我都要。”她问价。", "image_text": ""}

    class Connector:
        def invoke(self, messages, **kwargs):
            assert json.loads(messages[1]["content"])["待校梗概"] == draft["reply"]
            return json.dumps({"edits": [{"part": 1, "text": "她心想：“我全买走！”"}]})

    result = intake._review_story_beats(Connector(), turns, draft, {})
    assert result["reply"] == "她心想：“我全买走！”她问价。"
    with pytest.raises(ValueError, match="第三人称"):
        intake._check_narrator(turns[1]["content"], "我看向柜台。", turns[2]["content"])


def test_normalizing_old_synopsis_removes_duplicate_narrator_and_keeps_speech(client, monkeypatch):
    from webapp.services import intake

    text = "点餐者盯着红豆派，我盯着红豆派，服务员说：“我数过了。”我转过头。"
    class Connector:
        def invoke(self, messages, **kwargs):
            assert json.loads(messages[1]["content"])["可改"] == [2, 4]
            return json.dumps({"edits": [{"part": 2, "text": ""}, {"part": 4, "text": "点餐者转过头。"}]})

    monkeypatch.setattr(intake, "_connector", Connector)
    result = client.post("/api/scripts/chat", json={"mode": "role_names", "synopsis": text})
    assert result.get_json()["reply"] == "点餐者盯着红豆派，服务员说：“我数过了。”点餐者转过头。"


@pytest.mark.parametrize(("text", "expected"), [
    ("“我”走进店，小雨看向我。", True), ("小雨说：“我”。", False),
    ("Ben freezes. I cover the lamp.", True), ('Ada says, "I can see my reflection."', False),
    ("小雨自我介绍，指着《我和你》说：『我读过。』", False),
])
def test_first_person_only_in_stage_directions(text, expected):
    from webapp.services.intake import _first_person
    assert bool(_first_person(text)) is expected


def test_typed_inner_beats_keep_the_actual_question_outside_the_monologue():
    from webapp.services import intake

    base = "小唐盯着票箱，伸手摸了摸钱包，问还剩几张。老板回答九十九张。小唐转身对小林说话。"
    request = "1 “伸手摸了摸钱包”改成内心戏。\n2 “老板回答九十九张”之后补内心戏，从发愁到得意。"
    spans = intake._quoted_edit_spans(base, request)
    passages = [{"actor": "小唐", "beats": [{"expression": "眼睛一亮", "thought": "我全要了。"}]},
                {"actor": "小唐", "beats": [{"expression": "皱眉", "thought": "这么多！"},
                                         {"expression": "偷笑", "thought": "有主意了。"}]}]
    actual = intake._inner_beat_changes(json.dumps({"passages": passages}), base, spans)["reply"]
    assert actual.count("问还剩几张") == 1
    assert "心想：“我全要了。”问还剩几张。老板回答九十九张。" in actual
    assert actual.endswith("偷笑，心想：“有主意了。”小唐转身对小林说话。")


def test_merged_inner_passages_recover_each_requested_location(client, monkeypatch):
    from webapp.services import intake

    base = "小唐盯着票箱，伸手摸钱包，抬头问价。售票员报出价格。小唐转身一笑。"
    turns = [{"role": "user", "content": base}, {"role": "assistant", "content": base},
             {"role": "user", "content": "1 “伸手摸钱包”换成小唐的内心戏。\n2 “售票员报出价格”之后加小唐的内心戏，先发愁再释然。"}]
    responses = iter(['{"passages":[]}', '{"passages":[]}', "小唐｜挑眉｜我全要！",
                      "小唐｜皱眉｜好贵。", "小唐｜舒眉｜那就再等等。"])
    class Connector:
        def invoke(self, messages, **kwargs):
            return next(responses)

    monkeypatch.setattr(intake, "_connector", Connector)
    result = client.post("/api/scripts/chat", json={"mode": "synopsis", "messages": turns}).get_json()
    assert result["reply"] == "小唐盯着票箱，小唐挑眉，心想：“我全要！”抬头问价。售票员报出价格。小唐皱眉，心想：“好贵。”舒眉，心想：“那就再等等。”小唐转身一笑。"


def test_a_script_can_be_saved_and_validated(client):
    response = client.post("/api/scripts", json={"json": json.dumps(SCRIPT)})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["status"] == "created"

    listing = client.get("/api/scripts").get_json()
    assert "测试剧本" in listing["names"]
    # items 是给列表页的元数据：正常板有摘要，坏的也能看到原因。
    row = next(i for i in listing["items"] if i["name"] == "测试剧本")
    assert row["roles"] == 1 and row["shots"] == 1
    assert row["audio_mode"] == "generated"

    check = client.post("/api/scripts/validate", json={"json": json.dumps(SCRIPT)})
    assert check.get_json()["ok"] is True
    assert check.get_json()["json"]["shots"][0]["duration_seconds"] > 0


@pytest.mark.parametrize("mode", ["fantasy", "voiceover"])
def test_private_speech_survives_save_and_compiles_with_its_scene(client, mode):
    from mie_craft.script.contract import to_runtime
    from mie_craft.script.critic_llm import _asset_view
    stage = dict(character="character_1", mode=mode, scene="柜台特写", resume="原站位",
                 scene_en="A close shot at the counter.", resume_en="The original counter framing resumes.")
    asset = {**SCRIPT, "thought_staging": {"event_001": stage}}
    assert client.post("/api/scripts", json={"json":asset}).status_code == 200
    saved = client.get("/api/scripts/" + asset["name"]).get_json()["json"]
    assert saved["thought_staging"] == asset["thought_staging"]
    assert _asset_view(saved)["confirmed_private_scenes_by_event"] == asset["thought_staging"]
    prompt = to_runtime(saved, wired_character_slots=[1], wired_scene=True)["shots"][0]["prompt"]
    assert stage["scene_en"] in prompt and stage["resume_en"] in prompt
    assert "(S1)" in prompt and "<d>[Chinese] 你好</d>" in prompt
    assert ("subjective fantasy insert" if mode == "fantasy" else "keeps their lips closed") in prompt
    assert "lips move naturally with this line" not in prompt


def test_private_line_is_authored_once_and_legacy_cues_stay_playable():
    from mie_craft.script.contract import to_runtime, validate_v2
    from webapp.services.story_outline import _events
    line = "我要直接全买走"
    stage = dict(character="character_1", mode="fantasy", scene="双手把点心揽入袋里，豪迈地说道：“我要直接全买走”。",
                 resume="柜台边，两手仍然空着。", scene_en='Character 1 raises a bag and says, "I will buy them all!"',
                 resume_en="Character 1 stands empty-handed.")
    event = dict(actor="甲", type="thought", text=line, staging=stage)
    with pytest.raises(ValueError, match="台词"):
        _events([event], [{"name": "甲"}], require_staging=True)
    legacy = _events([event], [{"name": "甲"}])[0]
    assert legacy["text"] == line and legacy["staging"]["scene"] == "双手把点心揽入袋里，豪迈地开口。"
    asset = json.loads(json.dumps(SCRIPT, ensure_ascii=False).replace("你好", line))
    asset["thought_staging"] = {"event_001": stage}
    stored = validate_v2(asset)
    assert line not in stored["thought_staging"]["event_001"]["scene"]
    prompt = to_runtime(stored)["shots"][0]["prompt"]
    assert "raises a bag" in prompt and "I will buy them all" not in prompt
    assert prompt.count(line) == 1 and f"<d>[Chinese] {line}</d>" in prompt


def test_chinese_scene_directions_display_cast_names_next_to_chinese_characters():
    from webapp.services.story_outline import _events
    roles = [{"name": "点餐者"}, {"name": "服务员"}]
    stage = dict(mode="fantasy", blocking={"点餐者":"柜台前"}, scene="柜台边Character 1突然抬头", resume="转回Character 2身旁",
                 scene_en="Character 1 looks up.", resume_en="Return to Character 2.")
    event = {"type": "thought", "actor": "点餐者", "text": "有了！", "staging": stage}
    cue = _events([event], roles, require_staging=True)[0]["staging"]
    assert cue["scene"] == "柜台边点餐者突然抬头" and cue["resume"] == "转回服务员身旁"
    assert cue["scene_en"] == "<Character 1> looks up."


def test_outline_revision_retains_events_outside_the_requested_changes():
    from webapp.services.story_outline import _apply_event_changes, _events
    roles = [{"name": "甲"}]
    previous = [dict(actor="甲", type="action", text=s) for s in ("点餐", "排队", "抬头")]
    thought = dict(actor="甲", type="thought", text="有了！")
    edits = [{"event": 2, "replace": [], "after": [thought]}]
    assert _events(_apply_event_changes(edits, previous), roles, previous) == [previous[0], thought, previous[2]]


def test_outline_uses_per_line_dialogue_language_with_script_fallback():
    from webapp.services.story_outline import board_inputs
    lines = ["Can you help?", "可以。", "But I'm not Chinese.", "真的吗？", "AI", "123", "说 OK"]
    beats = [dict(actor="甲", type="dialogue", text=line) for line in lines]
    beats.append(dict(actor="甲", type="action", text="Smiles"))
    data = dict(roles=[{"name":"甲"}], events=beats, language="zh")
    result = board_inputs(data)["events"]
    assert [e["language"] for e in result] == ["en","zh","en","zh","zh","zh","zh","zh"]
    assert [e["text"] for e in result] == [e["text"] for e in beats]
    assert board_inputs(dict(data, language="en"))["events"][3]["language"] == "zh"


def test_declared_scene_changes_control_visible_speakers_and_opening_positions():
    from mie_craft.script.contract import to_runtime
    from webapp.services.story_outline import board_inputs
    places = [{"name":"柜台", "en":"the counter", "blocking":{"甲":"柜台前"}},
              {"name":"站台", "en":"the platform", "blocking":{"乙":"站牌边"}}]
    roles = [{"name":"甲"}, {"name":"乙"}]
    beats = [{"actor":who, "type":"dialogue", "text":line, "location":place}
             for who, line, place in zip(["甲","乙","甲"], ["你好","再见","晚安"], [*places, places[0]])]
    inputs = board_inputs({"roles":roles, "scenes":places, "events":beats})
    assert [r["initially_visible"] for r in inputs["roles"]] == [True, False]
    asset = json.loads(json.dumps(SCRIPT))
    asset["roles"].append(dict(asset["roles"][0], name="乙", id="character_2", initially_visible=False))
    asset["roles"][0]["name"] = "甲"
    asset["execution"]["voices"]["character_2"] = asset["execution"]["voices"]["character_1"]
    asset["source_script"] = "\n".join(e["actor"] + "：" + e["text"] for e in beats)
    asset["shots"][0]["events"] = [dict(asset["shots"][0]["events"][0], id=f"event_{i:03d}",
        text=e["text"], character="character_1" if e["actor"] == "甲" else "character_2") for i,e in enumerate(beats, 1)]
    asset["shots"][0]["duration_seconds"] = asset["target_duration_seconds"] = 5
    asset["event_locations"] = inputs["event_locations"]
    prompt = to_runtime(asset)["shots"][0]["prompt"]
    assert "甲 · 柜台前" in inputs["setting"]
    assert "Visible at the cut: Character 2." in prompt and "Visible at the cut: Character 1." in prompt
    assert "Character 2 speaks as (S2)" in prompt


@pytest.mark.parametrize("position", ["尚未入场。", "开场不在柜台现场；从场外进入后走到柜台前。"])
def test_scene_declaration_excludes_people_waiting_off_screen(position):
    from webapp.services.story_outline import _blocking
    with pytest.raises(ValueError, match="移除"):
        _blocking({"乙": position}, [{"name":"乙"}])


def test_first_arrival_is_performed_once_and_the_opening_stays_empty():
    from webapp.services.story_outline import _stage
    events = [{"actor":"乙", "type":"action", "text":"走进车站"}]
    roles = _stage([{"name":"乙", "presence":"on_screen"}], events,
                   [{"name":"车站", "blocking":{}}], encode_arrivals=True)
    assert not roles[0]["initially_visible"]
    assert events == [{"actor":"乙", "type":"enter", "text":"走进车站"}]


def test_cast_declaration_keeps_first_real_location_when_the_story_cuts_back():
    from webapp.services.story_outline import _declarations
    first = {"name":"柜台", "en":"the counter", "blocking":{"甲":"柜台前"}}
    fantasy = {"name":"主观幻想", "en":"Fantasy", "blocking":{"甲":"正面居中"}}
    returned = {**first, "blocking":{"甲":"柜台侧面"}}
    assert _declarations([first, fantasy, returned], [{"name":"甲"}], cast_response=True) == [first]


def test_picture_intake_repairs_only_invalid_scene_fields_before_writing_events():
    import base64
    from webapp.services.story_outline import write

    scene = {"name":"柜台", "en":"柜台", "blocking":{"甲":"面朝柜台"}}
    responses = iter([{"image_text":"甲端起点心。"},{"lines":[],"directives":[]},
        {"roles":[{"name":"甲"}], "image_text":"故意不同的文字", "scenes":[scene, dict(scene, blocking={})]},
        {"fields":{"柜台":{"en":"the counter","blocking":{}}}},
        {"fields":{"柜台":{"en":"the counter"}}},
        {"events":[{"actor":"甲","type":"action","text":"端起点心","location":{"name":"柜台"}}]},
        {"issue":""}])
    calls = []

    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages.copy())
            return json.dumps(next(responses))

    response = write(Connector(), [{"role":"user","content":"根据图片写剧本。"}],
                     "data:image/png;base64," + base64.b64encode(PNG_1x1).decode())
    assert isinstance(calls[0][1]["content"], list)
    assert all(isinstance(c[1]["content"], str) for c in calls[1:])
    assert response["image_text"] == "甲端起点心。"
    assert response["outline"]["scenes"] == [dict(scene, en="the counter")]
    assert response["outline"]["events"][0]["location"]["en"] == "the counter"


def test_narration_does_not_close_the_lips_of_a_silent_mime():
    from mie_craft.script.contract import to_runtime
    asset = json.loads(json.dumps(SCRIPT))
    actor = asset["roles"][0]
    narrator = dict(actor, name="旁白", id="character_2", presence="off_screen",
                    initially_visible=False, position="none")
    asset["roles"].append(narrator)
    asset["source_script"] = "甲动作：无声地做口型\n旁白：昨晚他们碰了面。"
    shot = asset["shots"][0]
    dialogue = dict(shot["events"][0], id="event_002", character="character_2", text="昨晚他们碰了面。")
    shot["events"] = [dict(shot["events"][0], type="action", text="无声地做口型"), dialogue]
    asset["execution"]["directions"] = {"event_001":"Character 1 silently mouths a few words."}
    asset["execution"]["voices"]["character_2"] = "Dry narrator voice."
    runtime = to_runtime(asset)["shots"][0]
    assert runtime["lines"] == [{"speaker":"Character 2", "lang":"zh", "text":"昨晚他们碰了面。"}]
    assert "specified silent lip movement for Character 1" in runtime["prompt"]
    assert "Character 1's lips remain completely closed" not in runtime["prompt"]


def test_shared_action_has_one_number_and_keeps_both_roles_on_revision():
    from webapp.services.story_outline import _events, _reading_refs, board_inputs, checked
    outline = checked(dict(roles=[dict(name="甲"), dict(name="乙")],
                           events=[dict(actors=["甲", "乙"], type="action", text="一起喝酒"),
                                   dict(actors=["甲", "乙"], type="action", text="甲摆手，乙点头")]))
    assert [r["人物"] for r in _reading_refs(outline)] == ["甲、乙", "甲、乙"]
    confirmed = board_inputs(outline)
    assert confirmed["action_participants"] == {
        "event_001": ["character_1", "character_2"], "event_002": ["character_1", "character_2"]}
    revised, = _events([dict(keep=2)], [dict(name="甲"), dict(name="丙")], outline["events"], {"乙":"丙"})
    assert revised["actors"] == ["甲", "丙"] and revised["text"] == "甲摆手，丙点头"
    for actors in (["甲", "甲"], ["甲", "丙"], ["甲"]):
        with pytest.raises(ValueError, match="多人动作"):
            _events([dict(actors=actors, type="action", text="喝酒")], outline["roles"])
    with pytest.raises(ValueError, match="多人动作"):
        _events([dict(actors=["甲", "乙"], type="dialogue", text="你好")], outline["roles"])
    with pytest.raises(ValueError, match="乙尚未进入"):
        checked({**outline, "scenes":[dict(name="客厅", en="living room", blocking={"甲":"左侧"})]})


def test_shared_actions_follow_reader_without_keyword_matching():
    from webapp.services.story_outline import _locked_performance
    scenes = [dict(name="餐厅", blocking={"甲":"左侧", "乙":"右侧"})]
    responses = iter([[dict(actors=["甲", "乙"], text="一起喝水")],
                      [dict(actor="甲", text="喝水"), dict(actor="乙", text="喝水")]])
    class Connector:
        def invoke(self, *args, **kwargs):
            return json.dumps({"actions":[dict(a, scene="餐厅") for a in next(responses)]})
    action, = _locked_performance(Connector(), "场景1：两个人在喝水。", scenes)
    assert action["actors"] == ["甲", "乙"]
    assert len(_locked_performance(Connector(), "甲和乙轮流喝水。", scenes)) == 2


def test_shared_action_secondary_actor_can_mime_under_narration():
    from mie_craft.script.contract import to_runtime
    asset = json.loads(json.dumps(SCRIPT))
    actor = asset["roles"][0]
    asset["roles"].extend([dict(actor, name="乙", id="character_2", position="right"),
                           dict(actor, name="旁白", id="character_3", position="none",
                                presence="off_screen", initially_visible=False)])
    asset["source_script"] = "甲动作：甲点头，乙无声地做口型\n旁白：昨晚他们碰了面。"
    shot = asset["shots"][0]
    base = shot["events"][0]
    shot["events"] = [dict(base, type="action", text="甲点头，乙无声地做口型"),
                      dict(base, id="event_002", character="character_3", text="昨晚他们碰了面。")]
    asset["execution"]["directions"] = {"event_001":"Character 1 nods as Character 2 silently mouths a few words."}
    asset["execution"]["voices"].update(character_2="Soft voice.", character_3="Dry narrator voice.")
    asset["action_participants"] = {"event_001":["character_1", "character_2"]}
    prompt = to_runtime(asset)["shots"][0]["prompt"]
    assert prompt.count("perform one shared action simultaneously") == 1
    assert "specified silent lip movement for Character 2" in prompt
    assert "Character 2's lips remain completely closed" not in prompt
    assert "Character 1's lips remain completely closed" in prompt
    asset["roles"][1]["initially_visible"] = False
    with pytest.raises(ValueError, match="every participant"):
        to_runtime(asset)
    asset["roles"][1]["initially_visible"] = True
    asset["execution"]["directions"]["event_001"] = "Character 1 nods."
    with pytest.raises(ValueError, match="simultaneous actor Character 2"):
        to_runtime(asset)
    asset["source_script"] = "甲动作：喝酒\n旁白：昨晚他们碰了面。"
    shot["events"][0]["text"] = "喝酒"
    asset["execution"]["directions"]["event_001"] = "Character 1 drinks as Character 2 watches."
    with pytest.raises(ValueError, match="BOTH perform"):
        to_runtime(asset)
    asset["execution"]["directions"]["event_001"] = "Character 1 and Character 2 drink together."
    assert "Character 1 and Character 2 drink together." in to_runtime(asset)["shots"][0]["prompt"]


def test_required_screen_actions_cannot_be_satisfied_by_narration_or_another_role():
    from webapp.services.story_outline import _check_required_performance
    scenes = [{"name":"客厅"}]
    expected = [dict(scene="客厅", actor="乙", text="端杯喝水")]
    dialogue = dict(actor="旁白", type="dialogue", text="乙端杯喝水。")
    other_actor = dict(actor="甲", type="action", text="端杯喝水。")
    with pytest.raises(ValueError, match="乙缺少锁定的 action"):
        _check_required_performance([dialogue, other_actor], scenes, expected)
    _check_required_performance([dialogue, other_actor, dict(other_actor, actor="乙")], scenes, expected)


@pytest.mark.parametrize("request_text",["去掉柜台和红豆派，只留顾客正面居中","不要空白背景","Only the customer is visible"])
def test_solo_fantasy_requires_a_set_unless_author_requests_blank(request_text):
    from webapp.services.story_outline import _check_fantasy_set
    stage = dict(mode="fantasy",scene="顾客独自正面居中。",scene_en="Against a blank background, Character 1 stands alone.")
    with pytest.raises(ValueError,match="缺少幻想布景"):
        _check_fantasy_set(stage,request_text,"2","顾客")
    with pytest.raises(ValueError,match="scene_en"):
        _check_fantasy_set(dict(stage,scene="蓝雾笼罩剧场。"),request_text,"2","顾客")
    _check_fantasy_set(stage,"背景保持纯白","2","顾客")
    _check_fantasy_set(dict(stage,mode="voiceover"),request_text,"2","顾客")


def test_redesign_retries_only_staging_for_blank_or_colliding_sets():
    from webapp.services.story_outline import write
    old = dict(mode="fantasy", place="星幕", blocking={"甲":"正面居中"}, scene="紫色星幕。",
               scene_en="Purple stars overhead.", performance="抬头。", performance_en="Character 1 looks up.",
               resume="回到门口。", resume_en="Back at the door.")
    outline = dict(setting="门口", roles=[{"name":"甲"}],
        scenes=[{"name":"门口","en":"Doorway","blocking":{"甲":"门前"}}],
        events=[dict(actor="甲", type="action", text="停下脚步"),
                dict(actor="甲", type="thought", text="怎么办？", staging=old),
                dict(actor="甲", type="dialogue", text="现在几点了？"),
                dict(actor="甲", type="thought", text="有了！", staging=old)])
    new = dict(old,scene="金色光束穿过云层。",scene_en="Golden rays pierce the clouds.")
    replies = iter([{"lines":[],"directives":[]},outline, {"changes":[],"restage":[4]},
                    {"stages":{"4":dict(new,scene_en="Against a blank background, Character 1 stands alone.")}},
                    {"stages":{"4":new}}, {"stages":{"4":dict(new,place="金色云层")}}])
    calls=[]
    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages[-1]["content"])
            return json.dumps(next(replies))
    result = write(Connector(), [dict(role="user",content="门口的故事"),
        dict(role="assistant",content="旧稿",outline=outline),
        dict(role="user",content="第4幕只留甲正面居中，重做布景。")])["outline"]
    assert "缺少幻想布景" in calls[-2] and "同名却有不同布景" in calls[-1]
    assert result["events"][1]["staging"] == dict(old, performance_en="<Character 1> looks up.")
    assert result["events"][3]["staging"]["place"]=="金色云层"


def test_numbered_fantasy_replacement_does_not_move_after_the_stock_reply():
    from webapp.services.story_outline import write

    def beat(actor, kind, text):
        return dict(actor=actor, type=kind, text=text)

    def stage(place, view, performance):
        return dict(mode="fantasy", place=place, blocking={"顾客":"正面居中"}, scene=view,
                    performance=performance, resume="回到原位。", scene_en="Red light radiates across a curved wall.",
                    performance_en="Character 1 looks up and speaks.", resume_en="Back at the counter.")

    old_line = beat("顾客", "thought", "直接全买走")
    old_stage = stage("堆满红豆派的柜台", "柜台堆满红豆派。", "伸手去拿红豆派。")
    replacement = beat("顾客", "thought", "我要把剩下的全买完！")
    addition = beat("顾客", "thought", "我可买不起，怎么办啊？有了！")
    outline = dict(setting="点心店", roles=[{"name":"顾客"}, {"name":"店员"}],
        scenes=[{"name":"柜台", "en":"Counter", "blocking":{"顾客":"柜台前", "店员":"柜台内"}}],
        events=[beat("顾客","action","看向店员"), dict(old_line, staging=old_stage),
                beat("顾客","dialogue","还有几个？"), beat("店员","dialogue","九十五个"),
                beat("顾客","dialogue","急什么？")])
    fixed = {"changes":[{"event":2, "replace":[replacement]}, {"event":4, "after":[addition]}]}
    first_stage = stage("独白空间","弧形墙面辐射出红光。","抬起下巴开口。")
    second_stage = dict(stage("冷色空间","蓝雾笼罩弧形墙面。","垂肩皱眉，随后抬头。"),
                        scene_en="Blue mist surrounds the curved wall.")
    answers = iter([{"lines":[],"directives":[]},outline, {"changes":[{"event":4,"after":[replacement, addition]}]}, fixed,
                    {"stages":{"2":old_stage, "5":old_stage}},
                    {"stages":{"2":first_stage, "5":dict(second_stage, mode="voiceover")}},
                    {"stages":{"2":first_stage, "5":second_stage}}])
    calls = []

    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages[-1]["content"])
            return json.dumps(next(answers))

    user = '第2幕第2条，不需要柜台、红豆派，只有顾客正面居中，对白换成「我要把剩下的全买完！」。\n听说还有九十五个之后再次进入内心戏，说「我可买不起，怎么办啊？」然后说「有了！」'
    result = write(Connector(), [{"role":"user","content":"点心店的故事"},
        {"role":"assistant","content":"上一稿","outline":outline}, {"role":"user","content":user}])["outline"]
    assert [e["text"] for e in result["events"]] == [
        "看向店员", replacement["text"], "还有几个？", "九十五个", addition["text"], "急什么？"]
    assert "替换须留在原处" in calls[3]
    assert "移除的" in calls[5]
    assert "请使用 fantasy" in calls[6]
    assert result["events"][1]["staging"]["place"] == "独白空间"


def test_a_broken_script_reports_the_contract_error(client):
    broken = json.loads(json.dumps(SCRIPT))
    broken["shots"][0]["events"][0]["text"] = "别的"
    result = client.post("/api/scripts/validate",
                          json={"json": json.dumps(broken)}).get_json()
    assert result["ok"] is False
    assert "source events differ" in result["errors"][0]


def test_a_punctuation_line_reports_a_render_risk(client):
    """Punctuation-only dialogue is contract-valid but renders as a chime:
    the risk list must flag it while validation still passes."""
    risky = json.loads(json.dumps(SCRIPT))
    risky["source_script"] = "甲：？？？"
    risky["shots"][0]["events"][0]["text"] = "？？？"
    result = client.post("/api/scripts/validate",
                          json={"json": json.dumps(risky)}).get_json()
    assert result["ok"] is True
    assert result["errors"] == []
    assert any("notification chime" in w for w in result["warnings"])


# --------------------------------------------------------------------------- #
# auto drafts (stub connector: no real LLM is ever called)
# --------------------------------------------------------------------------- #

class _StubConnector:
    timeout = 30

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def invoke(self, messages, **kwargs):
        self.calls.append(messages)
        if not self.replies:
            return "ok"
        return self.replies.pop(0)


def test_a_concept_draft_lands_in_the_editor_not_the_library(client, monkeypatch):
    from webapp.services import autodraft
    draft = json.loads(json.dumps(SCRIPT))
    draft["continuation_overlap_frames"] = 22  # concept 模式的 caller-owned 默认值
    draft["casting_defaults"] = {"character_1":{"appearance":"橘猫","appearance_en":"an orange cat"}}
    stub = _StubConnector([json.dumps(draft)])
    monkeypatch.setattr(autodraft, "_connector", lambda: stub)

    response = client.post("/api/scripts/auto", json={
        "mode": "concept", "concept": "一只猫打车", "name": "测试剧本",
        "shot_count": 1, "critic": "off"})
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data["json"]["name"] == "测试剧本"
    assert data["notes"] == []
    assert len(stub.calls) == 1  # critic 关掉后只有一次生成调用
    request_brief = json.loads(stub.calls[0][1]["content"])["concept"]
    assert "一只猫打车" in request_brief and "保留沉默在场者" in request_brief
    assert "编剧审阅要求" not in json.dumps(data["json"], ensure_ascii=False)
    # 草稿不落库：库里还是空的，保存要用户确认后走正常保存。
    assert client.get("/api/scripts").get_json()["names"] == []


def test_a_revision_draft_keeps_the_base_wiring(client, monkeypatch):
    from webapp.services import autodraft
    stub = _StubConnector([json.dumps(SCRIPT)])
    monkeypatch.setattr(autodraft, "_connector", lambda: stub)

    response = client.post("/api/scripts/auto", json={
        "mode": "revise", "concept": "结尾改成她笑而不语",
        "name": "测试剧本", "base_asset": SCRIPT, "critic": "off"})
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    # 接线事实从底稿继承，草稿原样带回。
    assert data["json"]["audio_mode"] == SCRIPT["audio_mode"]
    assert data["json"]["continuation_overlap_frames"] == \
        SCRIPT["continuation_overlap_frames"]
    revision = json.loads(stub.calls[0][1]["content"])["revision"]
    assert "结尾改成她笑而不语" in revision and "修订只改用户指定之处" in revision


def test_an_empty_concept_is_a_friendly_error(client):
    response = client.post("/api/scripts/auto", json={"mode": "concept", "concept": "  "})
    assert response.status_code == 400
    assert "空" in response.get_json()["error"]


def test_asset_auto_drafts_only_empty_fields(client, monkeypatch):
    from webapp.services import autodraft
    stub = _StubConnector(["adult male, warm timbre, unhurried pace"])
    monkeypatch.setattr(autodraft, "_connector", lambda: stub)

    response = client.post("/api/assets/auto", json={
        "kind": "character", "name": "卖家", "hint": "胖胖的中年男人",
        "current": {"description": "已有描述", "voice": ""}})
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data["description"] == "已有描述"      # 作者写过的字不动
    assert "adult male" in data["voice"]         # 空的被起草
    assert data["drafted"] == ["voice"]
    assert len(stub.calls) == 1


def test_scene_auto_drafts_the_ambience(client, monkeypatch):
    from webapp.services import autodraft
    stub = _StubConnector(["Quiet room tone, faint clock ticking"])
    monkeypatch.setattr(autodraft, "_connector", lambda: stub)

    response = client.post("/api/assets/auto", json={
        "kind": "scene", "name": "客厅",
        "current": {"description": "夜晚的客厅", "ambience": ""}})
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data["description"] == "夜晚的客厅"
    assert "clock" in data["ambience"]
    assert data["drafted"] == ["ambience"]


def test_auto_without_a_platform_is_a_friendly_error(client, monkeypatch):
    from webapp.services import autodraft
    monkeypatch.setattr(autodraft.llm, "current_platform", lambda: "")
    for path, body in (
            ("/api/scripts/auto", {"mode": "concept", "concept": "点子"}),
            ("/api/assets/auto", {"kind": "character", "name": "卖家"})):
        response = client.post(path, json=body)
        assert response.status_code == 400, (path, response.get_json())
        assert "大模型页" in response.get_json()["error"]


def test_the_page_can_ask_which_run_name_a_submit_would_use(client):
    """The video page shows the name the engine will actually get - a
    Chinese script name has to become a legal one."""
    response = client.post("/api/render/run_name",
                           json={"script": "股神", "run_name": ""})
    assert response.status_code == 200
    name = response.get_json()["run_name"]
    assert name and len(name) <= 96
    assert all(ch.isalnum() or ch in "._-" for ch in name), name
    assert name[0].isalnum() and name[-1].isalnum(), name

    typed = client.post("/api/render/run_name",
                        json={"script": "股神", "run_name": "my_run-1"})
    assert typed.get_json()["run_name"] == "my_run-1"


def test_the_platforms_are_listed(client):
    payload = client.get("/api/llm/platforms").get_json()
    assert len(payload["platforms"]) >= 20
    assert payload["keys_file"].endswith("mie_llm_keys.json")
    models = {row["key"]: row["models"] for row in payload["platforms"]}
    for key in ("minimax_open_platform", "minimax"):
        assert "MiniMax-M4" in models[key]


def test_a_key_is_saved_through_the_api(client):
    response = client.post("/api/llm/key", json={"key": "minimax", "token": "sk-x"})
    assert response.get_json()["has_key"] is True
    assert client.post("/api/llm/model",
                       json={"key": "minimax", "model": "MiniMax-M3"}).get_json()[
                           "model"] == "MiniMax-M3"
    assert client.post("/api/llm/current",
                       json={"key": "minimax"}).get_json()[
                           "current_platform"] == "minimax"


def test_the_plan_preview_lists_the_roles(client):
    library.save_storyboard(dict(SCRIPT))
    response = client.post("/api/scripts/测试剧本/plan",
                           json={"role_assets": {"character_1": "甲"}})
    assert response.status_code == 200
    body = response.get_json()
    assert body["nodes"] > 20
    sockets = [r["socket"] for r in body["requirements"]]
    assert "character_1" in sockets


def test_a_reference_voice_role_must_be_wired(client):
    """The rule the assembler enforces: a role that borrows its voice
    from an asset needs that asset. A generated-voice role does not."""
    reference = json.loads(json.dumps(SCRIPT))
    reference["audio_mode"] = "reference"
    library.save_storyboard(reference)
    response = client.post("/api/render/submit",
                           json={"script": "测试剧本", "role_assets": {}})
    assert response.status_code == 400
    assert "character_1" in response.get_json()["error"]


def test_a_generated_render_without_role_assets_can_preview_and_submit(client, monkeypatch):
    from webapp.services import runner

    library.save_storyboard(dict(SCRIPT))
    plans = []

    def queue(graph, **kwargs):
        plans.append(graph)
        return {"prompt_id": "generated-without-assets", "number": 1}

    monkeypatch.setattr(runner.comfy, "submit", queue)
    preview = client.post("/api/scripts/测试剧本/plan", json={"role_assets": {}}).get_json()
    assert preview["nodes"] > 20
    assert preview["compiled_plan"]["shots"]
    response = client.post("/api/render/submit",
                           json={"script": "测试剧本", "role_assets": {}})
    assert response.status_code == 200
    assert response.get_json()["role_assets"] == {}
    assert plans[0]["901"]["inputs"].keys() == {"storyboard"}


def test_the_runs_on_disk_are_listed(client, tmp_path, monkeypatch):
    """The live job table is in memory, so a restart empties it. The
    renders are on disk and do not go anywhere, so they are indexed from
    there."""
    import json as _json
    root = tmp_path / "comfy"
    run = root / "output" / "h3_chains" / "sb_web_test" / "final"
    run.mkdir(parents=True)
    (run / "sb_web_test.mp4").write_bytes(b"movie")
    (run.parent.parent / "manifest.json").write_text(
        _json.dumps({"shots": [{"id": "scene_01"}]}), encoding="utf-8")
    monkeypatch.setattr(config, "COMFYUI_ROOT", root)

    runs = comfy.recent_runs()
    assert len(runs) == 1
    assert runs[0]["run_name"] == "sb_web_test"
    assert runs[0]["status"] == "success"
    assert runs[0]["video"].endswith("sb_web_test.mp4")


def test_the_launcher_script_is_in_the_codepage_cmd_reads():
    """cmd.exe reads a .bat in the system ANSI codepage (GBK on a Chinese
    Windows). A UTF-8 file gets its Chinese comments parsed as commands
    and the script falls apart before it starts anything."""
    script = pathlib.Path(__file__).resolve().parents[1] / "start_webui.bat"
    raw = script.read_bytes()
    with pytest.raises(UnicodeDecodeError):
        raw.decode("utf-8")
    text = raw.decode("gbk")
    assert "webapp" in text
    # The script must use ComfyUI's own interpreter and must run the
    # web app as a FILE: the embedded python is in isolated mode, where
    # "-m webapp" cannot find the package.
    assert "python_embeded" in text
    assert "__main__.py" in text
    # Only the lines that actually run matter: the comment that explains
    # why "-m webapp" does not work mentions it too.
    commands = "\n".join(
        line for line in text.splitlines()
        if not line.strip().startswith("REM"))
    assert " -m webapp" not in commands


def test_editing_only_the_description_keeps_the_voice(client):
    """A partial update must not wipe the fields the caller did not send.

    The library requires a non-empty voice, so sending an empty one
    instead of "keep what is on disk" turned an edit into a 400.
    """
    created = client.post(
        "/api/assets/character",
        data={"name": "部分更新", "description": "第一版", "voice": "male voice",
              "image": (io.BytesIO(PNG_1x1), "portrait.png")},
        content_type="multipart/form-data")
    assert created.status_code == 200, created.get_json()

    edited = client.post("/api/assets/character",
                         json={"name": "部分更新", "description": "第二版"})
    assert edited.status_code == 200, edited.get_json()
    data = client.get("/api/assets/character/部分更新").get_json()
    assert data["description"] == "第二版"
    assert data["voice"] == "male voice", "the voice must survive a text-only edit"
    assert data["image_count"] == 1, "the portrait must survive too"


# --------------------------------------------------------------------------- #
# the English mirror can be brought back in step, and only on request
# --------------------------------------------------------------------------- #

def test_the_mirror_draft_carries_the_difference(client, monkeypatch):
    """The author sees what would change before anything is replaced."""
    from webapp.services import autodraft
    script = json.loads(json.dumps(SCRIPT))
    script["look"] = "手绘动画风格"
    script["setting"] = "角色1站在中间"
    script["source_script"] = "角色1：你好"
    script["shots"] = [{"id": "shot_1", "events": [
        {"id": "event_001", "type": "dialogue", "character": "character_1",
         "text": "你好", "language": "zh"}]}]
    script["execution"] = {
        "look": "An old look.", "setting": "Character 1 stands at center.",
        "visible_state": "Character 1 stands at center.",
        "voices": {"character_1": "young female, clear timbre"},
        "directions": {},
    }
    stub = _StubConnector([json.dumps({
        "look": "A hand-drawn animation look.",
        "setting": "Character 1 stands at center.",
        "visible_state": "Character 1 stands at center, facing the camera.",
        "voices": {"character_1": "young female, clear timbre"},
        "directions": {},
    })])
    monkeypatch.setattr(autodraft, "_connector", lambda: stub)

    response = client.post("/api/scripts/测试剧本/execution/draft",
                           json={"json": script})
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data["execution"]["look"] == "A hand-drawn animation look."
    fields = {row["field"]: row for row in data["diff"]}
    assert "look" in fields, data["diff"]
    assert fields["look"]["before"] == "An old look."
    assert fields["look"]["after"] == "A hand-drawn animation look."
    # 没变的字段不进差异表。
    assert "setting" not in fields, data["diff"]


def test_a_mirror_that_breaks_the_contract_is_refused(client, monkeypatch):
    """An English mirror the contract rejects would be rejected by the
    engine later, with a message nobody here would understand."""
    from webapp.services import autodraft
    script = json.loads(json.dumps(SCRIPT))
    script["shots"] = [{"id": "shot_1", "events": [
        {"id": "event_001", "type": "action", "character": "character_1",
         "text": "他挥了挥手", "language": "zh"}]}]
    stub = _StubConnector([json.dumps({
        "look": "", "setting": "",
        "visible_state": "Character 1 stands at center.",
        "voices": {"character_1": ""},
        "directions": {},          # the action event has no direction
    })])
    monkeypatch.setattr(autodraft, "_connector", lambda: stub)

    response = client.post("/api/scripts/测试剧本/execution/draft",
                           json={"json": script})
    assert response.status_code == 400, response.get_json()
    assert "契约" in response.get_json()["error"], response.get_json()


def test_the_draft_never_writes_to_the_library(client, monkeypatch):
    from webapp.services import autodraft
    script = json.loads(json.dumps(SCRIPT))
    script["shots"] = [{"id": "shot_1", "events": [
        {"id": "event_001", "type": "dialogue", "character": "character_1",
         "text": "你好", "language": "zh"}]}]
    script["execution"] = {
        "look": "Old.", "setting": "Character 1 stands at center.",
        "visible_state": "Character 1 stands at center.",
        "voices": {"character_1": "young female, clear timbre"},
        "directions": {},
    }
    stub = _StubConnector([json.dumps({
        "look": "New.", "setting": "Character 1 stands at center.",
        "visible_state": "Character 1 stands at center.",
        "voices": {"character_1": "young female, clear timbre"},
        "directions": {},
    })])
    monkeypatch.setattr(autodraft, "_connector", lambda: stub)

    client.post("/api/scripts/测试剧本/execution/draft", json={"json": script})
    # 库里还是空的：草稿要作者看过、再按正常的保存走。
    assert client.get("/api/scripts").get_json()["names"] == []


# --------------------------------------------------------------------------- #
# the mirror's staleness is the server's truth, not the page's memory
# --------------------------------------------------------------------------- #

def test_editing_the_source_after_the_confirmation_makes_it_stale(client):
    """The complaint this answers: "I changed the look, saved, and the
    stale notice went away - but the English never changed."

    The confirmation is bound to the version it was made against, so
    the state stays "changed" no matter what the page remembers.
    """
    script = json.loads(json.dumps(SCRIPT))
    script["look"] = "手绘动画风格"
    # 英文镜像留着旧文案：这就是作者改完中文、还没更新英文的那份。
    script["execution"]["look"] = "An older animation look."
    saved = client.post("/api/scripts", json={"json": script}).get_json()
    assert saved.get("name"), saved
    name = saved["name"]

    confirmed = client.post("/api/scripts/%s/confirm_execution" % name, json={"expected_revision": saved["revision"]})
    assert confirmed.status_code == 200, confirmed.get_json()
    state = client.get("/api/scripts/%s" % name).get_json()
    assert state["execution_state"] == "confirmed", state["execution_state"]

    moved = json.loads(json.dumps(script))
    moved["look"] = "换成了另一种画风"
    client.post("/api/scripts", json={"json": moved})
    state = client.get("/api/scripts/%s" % name).get_json()
    assert state["execution_state"] == "changed", state["execution_state"]
    assert "旧" in state["execution_reason"], state["execution_reason"]


def test_saving_alone_does_not_confirm_the_mirror(client):
    """Saving writes the source. It says nothing about the English."""
    script = json.loads(json.dumps(SCRIPT))
    script["look"] = "手绘动画风格"
    script["execution"]["look"] = "An older animation look."
    saved = client.post("/api/scripts", json={"json": script}).get_json()
    assert saved.get("name"), saved
    name = saved["name"]
    client.post("/api/scripts/%s/confirm_execution" % name, json={"expected_revision": saved["revision"]})

    moved = json.loads(json.dumps(script))
    moved["look"] = "又改了"
    client.post("/api/scripts", json={"json": moved})
    state = client.get("/api/scripts/%s" % name).get_json()
    assert state["execution_state"] != "confirmed"


# --------------------------------------------------------------------------- #
# every generation is a version of its own
# --------------------------------------------------------------------------- #

def test_two_generations_get_two_run_names(client, monkeypatch):
    from webapp.services import runner
    script = json.loads(json.dumps(SCRIPT))
    client.post("/api/scripts", json={"json": script})
    name = client.get("/api/scripts").get_json()["names"][0]

    calls = {"n": 0}

    def submit(graph, client_id=""):
        calls["n"] += 1
        return {"prompt_id": "p-%d" % calls["n"], "number": calls["n"]}

    monkeypatch.setattr(runner.comfy, "submit", submit)
    runner._jobs.clear()
    runner._reserved.clear()

    first = client.post("/api/render/submit", json={
        "script": name, "role_assets": {"character_1": "甲"}}).get_json()
    second = client.post("/api/render/submit", json={
        "script": name, "role_assets": {"character_1": "甲"}}).get_json()
    assert first["run_name"] != second["run_name"], \
        "the second generation overwrites the first"
    assert "第 2 版" in second["title"], second["title"]
    runner._jobs.clear()
    runner._reserved.clear()


def test_a_continuation_keeps_the_name_and_the_inputs(client, monkeypatch):
    from webapp.services import runner
    script = json.loads(json.dumps(SCRIPT))
    client.post("/api/scripts", json={"json": script})
    name = client.get("/api/scripts").get_json()["names"][0]
    monkeypatch.setattr(runner.comfy, "submit",
                        lambda graph, client_id="": {"prompt_id": "p-1",
                                                     "number": 1})
    runner._jobs.clear()
    runner._reserved.clear()

    first = client.post("/api/render/submit", json={
        "script": name, "role_assets": {"character_1": "甲"},
        "width": 960, "height": 544, "steps": 20, "duration": 18}).get_json()
    runner._jobs[first["job_id"]]["status"] = "error"
    again = client.post("/api/render/submit", json={
        "script": name, "role_assets": {"character_1": "甲"},
        "run_name": first["run_name"], "continue_run": True,
        "width": 960, "height": 544, "steps": 20, "duration": 18}).get_json()
    assert again["run_name"] == first["run_name"]
    assert again["params"]["duration"] == 18
    runner._jobs.clear()
    runner._reserved.clear()


# --------------------------------------------------------------------------- #
# the history is paged, and the author can keep or put away a run
# --------------------------------------------------------------------------- #

def _make_jobs(client, monkeypatch, count):
    """A run's worth of job records, on the disk as well."""
    from webapp.services import runner
    monkeypatch.setattr(runner.comfy, "submit",
                        lambda graph, client_id="": {"prompt_id": "p-1",
                                                     "number": 1})
    runner._jobs.clear()
    runner._reserved.clear()
    for index in range(count):
        runner._jobs["job-%d" % index] = {
            "job_id": "job-%d" % index, "number": index, "script": "测试剧本",
            "run_name": "sb_run_%d" % index, "title": "测试剧本 · 第 %d 版" % index,
            "attempt": index + 1, "submitted_at": 1000.0 + index,
            "status": "success", "error": "", "nodes": 33,
            "role_assets": {}, "params": {"width": 960, "height": 544},
        }
    return runner._jobs


def test_the_history_is_paged(client, monkeypatch):
    """The history grows with every render; the page asks for the part
    it shows."""
    from webapp.services import runner
    monkeypatch.setattr(runner.comfy, "recent_runs", lambda limit=20: [])
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])
    _make_jobs(client, monkeypatch, 25)

    first = client.get("/api/render/jobs?page=1&per_page=10").get_json()
    assert first["total"] == 25, first["total"]
    assert first["pages"] == 3, first["pages"]
    assert len(first["items"]) == 10

    third = client.get("/api/render/jobs?page=3&per_page=10").get_json()
    assert len(third["items"]) == 5
    # 新的在前：第三页是最旧的那五条。
    assert third["items"][0]["run_name"] == "sb_run_4", third["items"][0]
    assert third["items"][-1]["run_name"] == "sb_run_0", \
        "the oldest run is missing from the last page"

    # 页码越界不会翻车。
    beyond = client.get("/api/render/jobs?page=99&per_page=10").get_json()
    assert beyond["page"] == 3, beyond["page"]
    runner._jobs.clear()


def test_history_can_separate_recorded_tasks_from_preexisting_output(client, monkeypatch):
    from webapp.services import runner

    monkeypatch.setattr(runner.comfy, "recent_runs", lambda: [{
        "run_name": "old-disk-film", "status": "success",
        "video": "h3_chains/old-disk-film/final/old.mp4", "clips": 1,
    }])
    recorded = client.get("/api/render/jobs?source=tasks").get_json()
    assert recorded["total"] == 0
    disk = client.get("/api/render/jobs?source=disk").get_json()
    assert [item["run_name"] for item in disk["items"]] == ["old-disk-film"]
    assert disk["items"][0]["from_disk"] is True

    _make_jobs(client, monkeypatch, 1)
    recorded = client.get("/api/render/jobs?source=tasks").get_json()
    assert [item["run_name"] for item in recorded["items"]] == ["sb_run_0"]
    assert client.get("/api/render/jobs?source=disk").get_json()["total"] == 1
    assert client.get("/api/render/jobs").get_json()["total"] == 2


def test_a_run_can_be_favourited_and_unfavourited(client, monkeypatch):
    from webapp.services import history, runner
    monkeypatch.setattr(runner.comfy, "recent_runs", lambda limit=20: [])
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])
    _make_jobs(client, monkeypatch, 3)

    response = client.post("/api/render/favorites", json={"run_name": "sb_run_1"})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["favorite"] is True
    assert history.is_favorite("sb_run_1")

    only = client.get("/api/render/jobs?favorites=1").get_json()
    assert [j["run_name"] for j in only["items"]] == ["sb_run_1"], only["items"]

    response = client.post("/api/render/favorites", json={"run_name": "sb_run_1"})
    assert response.get_json()["favorite"] is False
    runner._jobs.clear()


def test_a_run_can_be_taken_out_of_the_history(client, monkeypatch):
    """Out of the list, but the files stay on disk: a finished film is
    the one thing here that cannot be written again."""
    from webapp.services import history, runner
    monkeypatch.setattr(runner.comfy, "recent_runs", lambda limit=20: [])
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])
    _make_jobs(client, monkeypatch, 3)

    response = client.post("/api/render/jobs/job-1/delete", json={})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["files_kept"] is True

    listed = client.get("/api/render/jobs").get_json()
    names = [j["run_name"] for j in listed["items"]]
    assert "sb_run_1" not in names, names
    assert history.is_dismissed("sb_run_1")
    # 记录本身也不在了。
    assert "job-1" not in runner._jobs
    runner._jobs.clear()


def test_deleting_the_files_is_a_separate_ask(client, monkeypatch):
    """Removing a row and deleting a film are two different acts."""
    from webapp.services import runner
    monkeypatch.setattr(runner.comfy, "recent_runs", lambda limit=20: [])
    monkeypatch.setattr(runner.comfy, "collect_artifacts",
                        lambda name, index=None: [])
    removed = []
    monkeypatch.setattr(runner.comfy, "delete_run_files",
                        lambda name, relpaths=None: removed.append(name) or ["x.mp4"])
    _make_jobs(client, monkeypatch, 2)

    response = client.post("/api/render/jobs/job-0/delete", json={"files": True})
    assert response.status_code == 200, response.get_json()
    assert removed == ["sb_run_0"], removed
    assert response.get_json()["files_removed"] == ["x.mp4"]
    runner._jobs.clear()


# --------------------------------------------------------------------------- #
# a render risk can be acted on
# --------------------------------------------------------------------------- #

#: A line long enough to need a slow delivery.
TIGHT_LINE = "这是一句需要慢慢说的台词"


def _tight_script():
    """A script whose shot is too short for the lines it has to say.

    Three lines, one shot: a shot that holds more than one line is not
    capped the way a lone line is, so the clock can still settle this
    one.
    """
    script = json.loads(json.dumps(SCRIPT))
    script["source_script"] = "\n".join("甲：" + TIGHT_LINE for _ in range(3))
    script["shots"] = [{"id": "scene_01", "duration_seconds": 6.5, "events": [
        {"id": "event_%03d" % (index + 1), "type": "dialogue",
         "character": "character_1", "text": TIGHT_LINE, "language": "zh"}
        for index in range(3)]}]
    script["target_duration_seconds"] = 6.5
    script["execution"] = {
        "look": "", "setting": "",
        "visible_state": "Character 1 stands at center.",
        "voices": {"character_1": "male voice"}, "directions": {},
    }
    return script


def _one_long_line_script():
    """A script whose ONE line is too long for the shot it is in.

    The contract caps a lone dialogue line near its own floor, so this
    one cannot be given the room it needs: it has to be split.
    """
    script = json.loads(json.dumps(SCRIPT))
    line = "这是一句很长很长的台词" * 4
    script["source_script"] = "甲：" + line
    script["shots"] = [{"id": "scene_01", "duration_seconds": 6.5, "events": [
        {"id": "event_001", "type": "dialogue", "character": "character_1",
         "text": line, "language": "zh"}]}]
    script["target_duration_seconds"] = 6.5
    return script


def test_a_tight_shot_is_fixed_by_arithmetic(client):
    """Some risks are arithmetic: the shot is too short for its lines.
    The app works that out from the contract's own numbers."""
    from webapp.services import library, riskfix
    script = _tight_script()
    warnings = library.validate_storyboard(script)["warnings"]
    assert warnings, "the fixture does not produce a risk"
    risky = [w for w in warnings if "budget" in w]
    assert risky, warnings

    plan = riskfix.plan(script, risky[0])
    assert plan["kind"] == "duration", plan
    assert plan["target_duration_seconds"] > script["target_duration_seconds"]

    # 用这个方案改一遍，那条风险就没了 —— 而且这一版契约还收。
    fixed = json.loads(json.dumps(script))
    fixed["target_duration_seconds"] = plan["target_duration_seconds"]
    for shot, seconds in zip(fixed["shots"], plan["shot_durations"]):
        shot["duration_seconds"] = seconds
    after = library.validate_storyboard(fixed)
    assert after["ok"], after["errors"]
    assert not [w for w in after["warnings"] if "budget" in w], after["warnings"]


def test_a_lone_long_line_is_not_stretched_past_the_contract(client):
    """The contract caps a lone dialogue line near its own floor, so a
    line that is too long has to be split. The app says so instead of
    handing back a board the contract rejects."""
    from webapp.services import library, riskfix
    script = _one_long_line_script()
    warnings = library.validate_storyboard(script)["warnings"]
    risky = [w for w in warnings if "budget" in w]
    assert risky, warnings

    plan = riskfix.plan(script, risky[0])
    assert plan["kind"] == "model", plan
    assert "拆成两句" in plan["request"], plan["request"]

    # 就算按算出来的时长改下去，这一版契约也得收得住。
    fixed = riskfix.fix_all(script, warnings)
    after = library.validate_storyboard(fixed["json"])
    assert after["ok"], after["errors"]
    assert after["warnings"], "the risk is still there - and the page says so"


def test_a_risk_that_needs_a_decision_goes_to_the_model(client):
    """Splitting a shot or rewriting a line is a decision, not a sum."""
    from webapp.services import riskfix
    script = _tight_script()
    warning = ("scene_01 有同一角色连续 5 句台词的连珠炮：末句口型可能漂到对面角色嘴上"
               " · long same-speaker burst")
    plan = riskfix.plan(script, warning)
    assert plan["kind"] == "model", plan
    assert "拆散" in plan["request"], plan["request"]
    assert "scene_01" in plan["request"], plan["request"]


def test_the_page_can_ask_what_to_do_about_a_risk(client):
    from webapp.services import library
    script = _tight_script()
    warnings = library.validate_storyboard(script)["warnings"]
    response = client.post("/api/scripts/risk/plan",
                           json={"json": script, "warning": warnings[0]})
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data["kind"] in ("duration", "model"), data
    if data["kind"] == "duration":
        assert data["target_duration_seconds"] > 0
        assert len(data["shot_durations"]) == len(script["shots"])


def test_every_risk_of_one_script_is_planned_in_one_go(client):
    """One script, several risks: one plan, one request to the model -
    not a request per risk."""
    from webapp.services import library, riskfix
    script = _tight_script()
    warnings = library.validate_storyboard(script)["warnings"]
    burst = ("scene_01 有同一角色连续 5 句台词的连珠炮：末句口型可能漂到对面角色嘴上"
             " · long same-speaker burst")
    every = list(warnings) + [burst]

    plan = riskfix.plan_all(script, every)
    assert plan["count"] == len(every)
    assert plan["duration"] is not None, "the clock can settle part of it"
    assert plan["model"] is not None, "the rest needs a decision"
    assert "拆散" in plan["model"]["request"], plan["model"]["request"]
    # 两条风险合成一次请求：改法出现两次，但只有一段要求。
    assert plan["model"]["request"].count("按下面这") == 1, plan["model"]["request"]


def test_the_page_can_fix_every_risk_at_once(client):
    """The button behind 「全部按建议改」.

    The arithmetic lands, the rest is asked for in one request, and
    nothing is written to the library: the result is a draft.
    """
    from webapp.services import library
    script = _tight_script()
    warnings = library.validate_storyboard(script)["warnings"]
    response = client.post("/api/scripts/risk/fix",
                           json={"json": script, "warnings": warnings})
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    after = library.validate_storyboard(data["json"])
    assert after["ok"], after["errors"]
    assert data["json"]["target_duration_seconds"] > script["target_duration_seconds"]
    assert library.list_storyboards() == [], "the library must not be touched"


def test_the_arithmetic_runs_before_the_model_and_again_after_it(client):
    """The order is the whole point: the model is handed a board that
    already fits, and the time it wrote is measured afterwards."""
    from webapp.services import library, riskfix
    script = _one_long_line_script()
    warnings = library.validate_storyboard(script)["warnings"]
    seen = {"requests": []}

    def fake_model(request, board):
        """The model splits the long line into three shorter ones."""
        seen["requests"].append(request)
        seen["target"] = board["target_duration_seconds"]
        line = board["shots"][0]["events"][0]["text"]
        parts = [line[index:index + 15] for index in range(0, len(line), 15)]
        out = json.loads(json.dumps(board))
        out["source_script"] = "\n".join("甲：" + part for part in parts)
        out["shots"] = [
            {"id": "scene_%02d" % (index + 1), "duration_seconds": 6.0,
             "events": [{"id": "event_%03d" % (index + 1), "type": "dialogue",
                         "character": "character_1", "text": part, "language": "zh"}]}
            for index, part in enumerate(parts)]
        return out

    fixed = riskfix.fix_all(script, warnings, revise=fake_model)
    assert seen["requests"], "the model was never asked"
    assert "拆成两句" in seen["requests"][0], seen["requests"][0]
    assert seen["target"] > 0

    after = library.validate_storyboard(fixed["json"])
    assert after["ok"], after["errors"]
    assert len(fixed["json"]["shots"]) == 3, "the model's split was thrown away"
    # 改完再算一次时长：每一镜都装得下那句话了。
    assert not [w for w in after["warnings"] if "budget" in w], after["warnings"]
    # Three source shots in the same act do not introduce two history continuations.
    assert len(seen["requests"]) == 1, seen["requests"]
    assert not any("single-speaker continuation" in w for w in fixed["remaining"])


def test_a_rewrite_that_drops_the_lines_is_not_taken(client):
    """Fixing a risk is not rewriting the script: a model that loses
    the author's lines has not fixed anything."""
    from webapp.services import library, riskfix
    script = _one_long_line_script()
    warnings = library.validate_storyboard(script)["warnings"]

    def careless_model(request, board):
        """The model 'shortens' the line by throwing most of it away."""
        out = json.loads(json.dumps(board))
        out["source_script"] = "甲：这句话很短"
        out["shots"] = [{"id": "scene_01", "duration_seconds": 6.0, "events": [
            {"id": "event_001", "type": "dialogue", "character": "character_1",
             "text": "这句话很短", "language": "zh"}]}]
        return out

    fixed = riskfix.fix_all(script, warnings, revise=careless_model)
    after = library.validate_storyboard(fixed["json"])
    assert after["ok"], after["errors"]
    assert len(fixed["json"]["shots"][0]["events"]) == 1
    assert "这是一句很长很长的台词" in fixed["json"]["source_script"], \
        "the author's line was thrown away"
    assert any("少了内容" in note for note in fixed["notes"]), fixed["notes"]


# --------------------------------------------------------------------------- #
# Batch B (usability remediation): listening, media protection, readiness
# --------------------------------------------------------------------------- #

def _make_character_with_audio(client, name, with_audio=True):
    data = {"name": name, "description": "描述", "voice": "male voice",
            "image": (io.BytesIO(PNG_1x1), "portrait.png")}
    if with_audio:
        data["audio"] = (io.BytesIO(WAV_1S), "sample.wav")
    response = client.post("/api/assets/character", data=data,
                           content_type="multipart/form-data")
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def test_character_detail_lists_playable_samples(client):
    """U01: the detail names every sample with a playable URL, ordered
    the way the engine loads them."""
    _make_character_with_audio(client, "试听角色")
    detail = client.get("/api/assets/character/试听角色").get_json()
    assert detail["audio_count"] == 1
    assert detail["audios"] and detail["audios"][0]["index"] == 1
    assert detail["audios"][0]["url"].startswith("/library/characters/")
    response = client.get(detail["audios"][0]["url"])
    assert response.status_code == 200
    assert response.data[:4] == b"RIFF"   # it really is the WAV file


def test_a_character_without_samples_says_so(client):
    _make_character_with_audio(client, "无声角色", with_audio=False)
    detail = client.get("/api/assets/character/无声角色").get_json()
    assert detail["audio_count"] == 0
    assert detail["audios"] == []


def test_the_render_refuses_reference_audio_without_samples(
        client, monkeypatch):
    """F08: the page's check is a moment in time - the queue itself
    refuses a reference-audio render whose asset has no sample."""
    from webapp.services import runner
    _make_character_with_audio(client, "无声角色", with_audio=False)
    _make_character_with_audio(client, "有声角色", with_audio=True)
    # 一份 reference 配音的单角色剧本。
    script = json.loads(json.dumps(SCRIPT))
    script["audio_mode"] = "reference"
    from webapp.services import library
    monkeypatch.setattr(library, "get_storyboard",
                        lambda name: {"json": script})
    # 接到无样本资产：排队前拒绝，说清是谁缺。
    with pytest.raises(ValueError, match="无声角色.*没有声音样本"):
        runner.submit("测试剧本", {"character_1": "无声角色"},
                      run_name="ref_audio_probe")
    # 接到有样本资产：这道检查放行（后续管线错误与它无关）。
    try:
        runner.submit("测试剧本", {"character_1": "有声角色"},
                      run_name="ref_audio_probe2")
    except ValueError as exc:
        assert "声音样本" not in str(exc)   # 不是这道检查拦的
    except Exception:
        pass   # ComfyUI 不在线等下游错误都算：这道检查过了就行


# --------------------------------------------------------------------------- #
# Batch C: reference assets - create semantics, target read-back, scene wiring
# --------------------------------------------------------------------------- #

def test_create_semantics_refuses_a_same_named_character(client):
    """F06: the save-as flow means CREATE - a same-named asset is a 409
    with the existing one described, not a silent overwrite."""
    _make_character_with_audio(client, "同名角色")
    before = client.get("/api/assets/character/同名角色").get_json()
    response = client.post(
        "/api/assets/character",
        data={"name": "同名角色", "description": "新的描述",
              "voice": "another voice", "on_exists": "create"},
        content_type="multipart/form-data")
    assert response.status_code == 409, response.get_json()
    body = response.get_json()
    assert body["code"] == "exists"
    assert body["existing"]["description"] == "描述"
    # 原资产原封不动。
    after = client.get("/api/assets/character/同名角色").get_json()
    assert after["description"] == before["description"]
    assert after["voice"] == before["voice"]


def test_create_semantics_refuses_a_same_named_scene(client):
    response = client.post(
        "/api/assets/scene",
        data={"name": "客厅", "description": "第一份", "ambience": "quiet",
              "image": (io.BytesIO(PNG_1x1), "scene.png")},
        content_type="multipart/form-data")
    assert response.status_code == 200, response.get_json()
    clash = client.post(
        "/api/assets/scene",
        data={"name": "客厅", "description": "第二份", "on_exists": "create"},
        content_type="multipart/form-data")
    assert clash.status_code == 409
    kept = client.get("/api/assets/scene/客厅").get_json()
    assert kept["description"] == "第一份"


def test_explicit_overwrite_still_works_for_the_decided_flow(client):
    """The old upsert default is untouched (edit flows), and saying
    overwrite on purpose does overwrite."""
    _make_character_with_audio(client, "覆盖角色")
    response = client.post(
        "/api/assets/character",
        data={"name": "覆盖角色", "description": "改过的描述",
              "voice": "new voice"},
        content_type="multipart/form-data")
    assert response.status_code == 200
    assert response.get_json()["status"] == "overwritten"
    assert client.get("/api/assets/character/覆盖角色").get_json()[
        "description"] == "改过的描述"


def test_the_scene_asset_wires_into_the_plan_graph(plugin_root):
    """U02: a chosen scene becomes a LoadAsset node feeding the plan's
    scene_1 socket; without a choice nothing changes (old requests)."""
    from webapp.services import library, workflow
    script = json.loads(json.dumps(SCRIPT))
    graph = workflow.build("测试剧本", script, {"character_1": "甲"},
                           run_name="scene_probe")
    # 链路 preset 本来就有 Scene Prompt 等节点：按生成的资产节点号判断。
    assert workflow._ID_SCENE not in graph, "no scene loader expected"

    library.save_scene("天台", "夜晚的天台", ambience="wind",
                       image_raw=PNG_1x1)
    graph = workflow.build("测试剧本", script, {"character_1": "甲"},
                           run_name="scene_probe", scene_asset="天台")
    plan = graph[workflow._ID_PLAN]
    assert plan["inputs"]["scene_1"] == [workflow._ID_SCENE, 5]
    scene_node = graph[workflow._ID_SCENE]
    assert scene_node["class_type"] == "MieH3LoadAsset"
    assert scene_node["inputs"]["kind"] == "scene"
    assert scene_node["inputs"]["name"] == "天台"
    # The graph still verifies against the same rules (webapp 拼的图要用
    # ComfyUI 自己的校验验——计划 §10 的老规矩)。
    assert workflow.build("测试剧本", script, {"character_1": "甲"},
                          scene_asset="不存在的场景")  # build 不查库，接线层查


def test_a_scene_asset_choice_travels_to_the_plan_preview(client, monkeypatch):
    from webapp.services import runner, workflow
    calls = {}
    original = workflow.build

    def spy(script_name, script_json, role_assets, **kwargs):
        calls["scene"] = kwargs.get("scene_asset", "")
        return original(script_name, script_json, role_assets, **kwargs)

    monkeypatch.setattr(runner.workflow, "build", spy)
    client.post("/api/scripts", json={"json": json.dumps(SCRIPT)})
    response = client.post("/api/scripts/测试剧本/plan",
                           json={"role_assets": {"character_1": "甲"},
                                 "scene_asset": "天台"})
    assert response.status_code == 200, response.get_json()
    assert calls["scene"] == "天台"


# --------------------------------------------------------------------------- #
# Batch E backend: the history told as works (U06)
# --------------------------------------------------------------------------- #

def test_the_history_groups_attempts_by_run(plugin_root, monkeypatch):
    """One run_name is one WORK: attempts ride inside, totals count
    works, and paging cannot split a work across pages."""
    from webapp.services import runner

    def record(job_id, run_name, attempt, status, at):
        return {"job_id": job_id, "number": attempt, "script": "剧本A",
                "run_name": run_name, "title": "剧本A · 第 %d 版" % attempt,
                "attempt": attempt, "submitted_at": at, "status": status,
                "error": "", "role_assets": {}, "params": {},
                "artifacts": [], "segments": [], "audio": [], "technical": []}

    records = [
        record("a1", "work_one", 1, "interrupted", 100),
        record("a2", "work_one", 2, "success", 200),
        record("a3", "work_two", 1, "success", 300),
    ]
    monkeypatch.setattr(runner, "all_records", lambda: records)

    data = runner.jobs(grouped=True, per_page=2)
    assert data["total"] == 2, data["total"]        # 作品数，不是尝试数
    assert [w["run_name"] for w in data["groups"]] == ["work_two", "work_one"]
    one = data["groups"][1]
    assert one["attempt_count"] == 2
    assert one["latest_status"] == "success"         # 最新的尝试说话
    assert [a["job_id"] for a in one["attempts"]] == ["a2", "a1"]  # 新在前
    # 分页在作品级：每页 2 部刚好一页装下，work_one 的尝试不会被拆。
    assert data["pages"] == 1
    assert data["attempts"] == 3


def test_the_history_search_matches_whole_works(plugin_root, monkeypatch):
    from webapp.services import runner

    def record(job_id, run_name, script, status):
        return {"job_id": job_id, "number": 1, "script": script,
                "run_name": run_name, "title": script + " · 第 1 版",
                "attempt": 1, "submitted_at": 1, "status": status,
                "error": "", "role_assets": {}, "params": {},
                "artifacts": [], "segments": [], "audio": [], "technical": []}

    records = [
        record("a1", "sb_web_abc", "天台剧本", "success"),
        record("a2", "sb_web_def", "厨房剧本", "error"),
    ]
    monkeypatch.setattr(runner, "all_records", lambda: records)

    by_script = runner.jobs(grouped=True, query="天台")
    assert [w["run_name"] for w in by_script["groups"]] == ["sb_web_abc"]
    by_error_text = runner.jobs(grouped=True, query="厨房")
    assert [w["run_name"] for w in by_error_text["groups"]] == ["sb_web_def"]
    # 运行名的一部分也能搜到，整部作品一起命中。
    by_run = runner.jobs(grouped=True, query="sb_web_abc")
    assert len(by_run["groups"]) == 1


def test_a_film_lands_on_its_work(plugin_root, monkeypatch):
    """The finished film belongs to the work, whichever attempt
    delivered it - the work card carries it."""
    from webapp.services import runner

    records = [{
        "job_id": "a1", "number": 1, "script": "剧本A", "run_name": "film_run",
        "title": "剧本A · 第 1 版", "attempt": 1, "submitted_at": 1,
        "status": "success", "error": "", "role_assets": {}, "params": {},
        "artifacts": [], "segments": [], "audio": [], "technical": [],
    }]
    monkeypatch.setattr(runner, "all_records", lambda: records)

    monkeypatch.setattr(runner.comfy, "scan_output", lambda: [
        {"kind": "video", "name": "film.mp4", "size": 1,
         "parts": ("film_run", "film.mp4"),
         "relpath": "live_storyboards/film_run/film.mp4", "role": "final"},
    ])
    monkeypatch.setattr(runner.comfy, "run_manifest", lambda _: {})
    data = runner.jobs(grouped=True)
    work = data["groups"][0]
    assert work["film"] == "live_storyboards/film_run/film.mp4"


def test_board_discussion_separates_story_requests_from_shooting_advice(client, monkeypatch):
    from webapp.services import intake

    answers = iter(['{"story":"最后一句后让大鱼眨眼一次。"}',
                    '{"camera":"可以延长一秒，留出反应时间。"}',
                    '{"story":"","camera":"切特写。"}',
                    '{"story":"转身。","camera":" "}',
                    '{"camera":"已确认，修改完成。"}',
                    '{"story":"最后一句后停下。"}',
                    '缺少格式',
                    '{"camera":"建议延长一秒。"}',
                    '{"camera":"给特写","story":"加动作"}',
                    '已确认，动作已经添加。'])

    class Connector:
        def invoke(self, messages, **kwargs):
            assert "大鱼" in messages[1]["content"]
            return next(answers)

    monkeypatch.setattr(intake, "_connector", Connector)

    def discuss(text):
        return client.post("/api/scripts/chat", json=dict(
            mode="discuss", board_context='{"人物":["大鱼","小鱼"]}',
            messages=[dict(role="user", content=text)]))

    action = discuss("加个眨眼").get_json()
    assert action["story_request"] == "最后一句后让大鱼眨眼一次。"
    assert "返回剧情" in action["reply"] and "已确认" not in action["reply"]
    advice = discuss("结尾再多留一秒如何？").get_json()
    assert advice == {"reply":"可以延长一秒，留出反应时间。"}
    assert discuss("切特写").get_json() == {"reply":"切特写。"}
    assert discuss("转身").get_json()["story_request"] == "转身。"
    assert discuss("停下").get_json()["story_request"] == "最后一句后停下。"
    assert discuss("多一秒").get_json() == {"reply":"建议延长一秒。"}
    invalid = discuss("加个动作")
    assert invalid.status_code == 400
    assert "已确认" not in invalid.get_json()["error"]
