"""Fault injection for phone-call revisions, independent of the live provider."""

import copy
import json

import pytest
from mie_craft.script import contract

from webapp.services import autodraft, story_outline, story_revision

names = ["人物A", "人物B"]
roles = [
    {
        "id": "character_" + str(i + 1),
        "name": n,
        "presence": "on_screen",
        "initially_visible": True,
        "position": ["left", "right"][i],
        "voice": "adult voice",
    }
    for i, n in enumerate(names)
]
a, b, c, d = [
    "人物A：你每次骂我的时候你考虑过我的感受吗？",
    "人物B：我考虑你了呀",
    "人物B：我都不用方言，怕你听不懂",
    "人物A：哈？",
]


def board(lines):
    source = "\n".join(lines)
    events = contract.parse_script(source, roles, "zh")
    t = 8.708333333333334 if len(events) == 4 else 18
    desc = {
        e["id"]: "Character " + e["character"][-1] + " holds the phone."
        for e in events
        if e["type"] != "dialogue"
    }
    return {
        "version": 2,
        "name": "对话草稿",
        "language": "zh",
        "roles": roles,
        "source_script": source,
        "camera": {"framing": "medium_shot", "movement": "locked", "perspective": "observer"},
        "look": "",
        "setting": "客厅",
        "constraints": "",
        "target_duration_seconds": t,
        "continuation_overlap_frames": 22,
        "shots": [{"id": "scene_01", "duration_seconds": t, "events": events}],
        "execution": {
            "look": "",
            "setting": "A living room.",
            "visible_state": "Character 1 and Character 2 sit on a sofa.",
            "voices": {r["id"]: "adult voice" for r in roles},
            "directions": desc,
        },
    }


def test_cached_phone_outline_fits_after_craft_tags_cast(monkeypatch, tmp_path):
    from webapp import config

    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    raw = "Split screen: Character 1 holds a phone in a cozy left living room, Character 2 holds a phone in the right living room."
    assert len(raw) == 119 and len(contract.character_refs(raw)) == 123
    scene = dict(name="两家客厅分屏", en=raw, blocking={"人物A":"左侧", "人物B":"右侧"})
    src = board([a, b, c, d])
    events = [dict(actor=names[int(e["character"][-1])-1], type="dialogue", text=e["text"])
              for e in src["shots"][0]["events"]]
    draft = dict(roles=roles, scenes=[scene], events=events)
    confirmed = story_outline.board_inputs(draft)
    src["event_locations"] = confirmed["event_locations"]
    result = contract.validate_v2(contract.tag_cast(src))
    en = result["event_locations"]["event_001"]["en"]
    assert all(cue in en for cue in ("Split screen", "<Character 1>", "<Character 2>", "left", "right"))
    assert scene["en"] == raw
    assert story_outline._complete_declarations(None, [scene], roles, {})[0]["en"] == en

    class Shorten:
        def invoke(self, messages, **kwargs):
            missing = json.loads(messages[1]["content"])["待修字段"]
            assert list(missing["两家客厅分屏"]) == ["en"]
            return json.dumps({"fields":{"两家客厅分屏":{"en":"Split screen: Character 1 left, Character 2 right, phones in living rooms at dusk."}}})

    monkeypatch.setattr(autodraft, "_connector", Shorten)
    scene["en"] = "Split screen: Character 1 left living room,Character 2 right living room,both holding phones up,evening,fixed wide shot"
    restored = story_outline.board_inputs(draft)
    location = restored["event_locations"]["event_001"]
    assert "fixed camera" in location["en"] and "wide shot" in location["en"]
    assert len(location["en"]) <= 120 and location["blocking"] == scene["blocking"]
    assert confirmed["events"] == restored["events"]
    unchanged = copy.deepcopy(draft)
    monkeypatch.setattr(Shorten, "invoke", lambda *args, **kwargs: "{}")
    with pytest.raises(ValueError, match="两家客厅分屏.*剧情已保留"):
        story_outline.board_inputs(draft)
    assert draft == unchanged


def test_revision_keeps_normalized_location_after_adding_layout():
    place = story_revision._scene(dict(name="客厅", en="The warmly lit living room with a window on the left and a wooden shelf near the door in the background",
                                       blocking={"人物A":"左", "人物B":"右"}, split={"left":"人物A","right":"人物B"},
                                       framing="medium_shot"), roles)
    assert place["en"].startswith("Split screen") and place["en"].endswith("medium shot")
    assert len(place["en"]) <= 120


def test_inline_performance_keeps_dialogue_and_independent_edits():
    from webapp.services import story_revision, story_outline
    src = board([a,b,c,d])
    delivery = {"text":"放轻音量","en":"softly"}
    during = {"text":"微笑","en":"smiling"}
    update, _ = story_revision.apply_plan(src, {"edits":[{"event":2,"delivery":delivery,"during":during}]})
    assert update["source_script"] == src["source_script"]
    update = contract.validate_v2(update)
    assert update["shots"][0]["events"][1]["delivery"] == delivery
    again, _ = story_revision.apply_plan(update, {"edits":[{"event":2,"text":"嗯。"}]})
    assert again["shots"][0]["events"][1]["during"] == during
    assert contract.estimate_shot_seconds(src["shots"][0]) == contract.estimate_shot_seconds(update["shots"][0])
    entry = dict(actor="助手",type="dialogue",text="是。",delivery=delivery,during=during)
    [row] = story_outline._apply_event_changes([dict(event=1,replace=[dict(actor="助手",type="dialogue",text="好。")])], [entry])
    assert row["delivery"] == delivery and row["during"] == during
    with pytest.raises(ValueError, match="同步发生"):
        contract.speech_cues(dict(type="dialogue",during=dict(text="说完合嘴",en="closing the mouth after speaking")))
    with pytest.raises(ValueError, match="仅用于"):
        contract.speech_cues(dict(type="action",delivery=delivery))


def test_unusable_tone_does_not_discard_an_edit_or_its_motion():
    from webapp.services import story_revision
    src = board([a,b,c,d])
    motion = {"text":"微笑", "en":"smiling"}
    edited, _ = story_revision.apply_plan(src, {"edits":[{"event":2, "text":"好。",
        "delivery":{"text":"轻声"}, "during":motion}]})
    row = contract.validate_v2(edited)["shots"][0]["events"][1]
    assert row["text"] == "好。" and row["during"] == motion and "delivery" not in row


def phone_plan():
    return {
        "visits": [
            {"start": 1, "name": "甲家", "en": "First home", "blocking": {"人物A": "沙发旁"}},
            {"start": 2, "name": "乙家", "en": "Second home", "blocking": {"人物B": "窗边"}},
            {
                "start": 4,
                "name": "分屏",
                "en": "Split screen",
                "blocking": {"人物A": "右", "人物B": "左"},
                "split": {"left": "人物B", "right": "人物A"},
                "transition": "dissolve",
            },
        ],
        "edits": [
            {"event": i, "before": [{"type": "action", "actor": "人物" + who, "text": t} for t in texts]}
            for i, who, texts in [
                (1, "A", ["举着手机"]),
                (2, "B", ["接听电话", "抬头", "握住手机"]),
                (3, "B", ["挑眉"]),
                (4, "A", ["听着电话", "愣住"]),
            ]
        ],
    }


def test_repair_only_invalid_step_and_save_unchanged_lines(monkeypatch):
    base = board([a, b, c, d])
    original = copy.deepcopy(base)
    plan = phone_plan()
    invalid = copy.deepcopy(plan)
    invalid["edits"][1]["before"][0]["type"] = "enter"
    with pytest.raises(ValueError, match="进出场冲突"):
        story_revision.apply_plan(base, invalid)
    directions = {
        f"event_{i:03}": f"Character {who} holds the phone."
        for i, who in [(1, 1), (3, 2), (4, 2), (5, 2), (7, 2), (9, 1), (10, 1)]
    }
    mirror = {
        "directions": directions,
        "setting": "First home.",
        "visible_state": "Character 1 stands by the sofa.",
        "look": "Unwanted style",
    }
    missing = copy.deepcopy(mirror)
    del missing["directions"]["event_010"]
    responses = iter([invalid, plan, missing, mirror])
    calls = []

    class Connector:
        def invoke(self, messages, **kwargs):
            calls.append(messages)
            return json.dumps(next(responses), ensure_ascii=False)

    monkeypatch.setattr(autodraft, "_connector", Connector)
    result = story_revision.revise(
        base, {"edit_story": True, "turns": [{"role": "user", "content": "按刚才讨论的电话方案改。"}]}
    )["json"]
    assert len(calls) == 4
    assert "进出场冲突" in calls[1][-1]["content"]
    assert "模板" in calls[3][-1]["content"]
    assert calls[2][0] == calls[3][0] and calls[0][0] != calls[2][0]
    assert base == original
    assert result["execution"]["look"] == ""
    assert result["execution"]["directions"] == {k:contract.character_refs(v) for k,v in directions.items()}
    assert result["event_locations"]["event_011"]["split"]["left"] == "人物B"
    assert [e["text"] for s in result["shots"] for e in s["events"] if e["type"] == "dialogue"] == [
        v.split("：")[1] for v in (a, b, c, d)
    ]
    assert len(result["shots"]) == 3
    contract.validate_v2(result)


def test_cuts_follow_old_anchors_and_keep_shared_action():
    base = board([a, b, c, d])
    plan = {
        "edits": [
            {"event": 2, "framing": "medium_close_up"},
            {"event": 3, "framing": "close_up"},
            {"event": 4, "framing": "close_up"},
        ]
    }
    camera, changed = story_revision.apply_plan(base, plan)
    assert not changed
    assert camera["execution"] == base["execution"]
    camera = contract.validate_v2(camera)
    actor_names = ["人物A", "人物B"]
    draft, _ = story_revision.apply_plan(
        camera,
        {"edits": [{"event": 1, "after": [{"type": "action", "actors": actor_names, "text": "同时点头"}]}]},
    )
    assert draft["action_participants"] == {"event_002": ["character_1", "character_2"]}
    assert [c["before_event"] for c in draft["shots"][0]["camera_cuts"]] == [
        "event_003",
        "event_004",
        "event_005",
    ]
    draft["execution"]["directions"]["event_002"] = "Character 1 and Character 2 nod together."
    valid = contract.validate_v2(draft)
    updated, _ = story_revision.apply_plan(valid, {"edits": [{"event": 1, "text": "你听见了吗？"}]})
    assert updated["action_participants"] == draft["action_participants"]
    assert updated["execution"] == draft["execution"]


def test_ambiguous_or_out_of_scope_edits_are_rejected():
    base = board([a, b, c, d])
    for edits in [[{"event": 1}, {"event": 1}], [{"event": 0}], [{"event": 1, "remove": "false"}]]:
        with pytest.raises(ValueError):
            story_revision.apply_plan(base, {"edits": edits})
    staged, _ = story_revision.apply_plan(base, phone_plan())
    with pytest.raises(ValueError, match="范围"):
        story_revision.apply_plan(staged, {"edits": [{"event": 1, "text": "改错了"}]}, "scene_02")
    plan = phone_plan()
    plan["visits"][-1]["split"]["left"] = "人物A"
    with pytest.raises(ValueError, match="分屏"):
        story_revision.apply_plan(base, plan)


def test_narrated_pair_resolves_anonymous_reactions_before_drafting():
    text = "场景1：只有旁白说话，两个角色在喝酒，其中一个角色口型动，一个角色猛猛点头"
    scenes = [{"name": "出租屋", "blocking": {"张某": "左", "刘某": "右"}}]

    class Reader:
        def invoke(self, messages, **kwargs):
            assert json.loads(messages[1]["content"]) == {"作者要求": text, "确认的场景": scenes}
            return json.dumps({"actions": [
                {"scene":"出租屋","actors":["张某","刘某"],"text":action}
                for action in ("喝酒","张某无声地动嘴做口型，刘某猛猛点头")
            ]})

    cues = story_outline._locked_performance(Reader(), text, scenes)
    assert [row["actors"] for row in cues] == [["张某","刘某"]] * 2
    assert [row["text"] for row in cues] == ["喝酒", "张某无声地动嘴做口型，刘某猛猛点头"]
    with pytest.raises(ValueError, match="逐条一致"):
        story_outline._check_required_performance(cues[:1], scenes, cues, locked_sequence=True)


def test_narrator_backstory_cannot_add_a_preparatory_action():
    actors = ["张某", "刘某"]
    scenes = [{"name": "解放路"}]
    selling = {"type": "action", "actor": actors[0], "actors": actors, "text": "卖早饭"}
    staging = [{**selling, "scene": "解放路"}]
    narration = {"type": "dialogue", "actor": "旁白", "text": "早餐摊支起来了。"}
    story_outline._check_required_performance([narration, selling], scenes, staging, locked_sequence=True)
    with pytest.raises(ValueError, match="旁白"):
        story_outline._check_required_performance(
            [narration, {**selling, "text": "把早餐摊支起来"}, selling], scenes, staging, locked_sequence=True
        )


def test_explicit_address_and_other_dialogue_survive_corrections(monkeypatch):
    changes = iter(
        [
            [{"event": 3, "text": "等一下。"}],
            [{"event": 4, "text": "等一下。"}, {"event": 1, "text": "错误改动"}],
            [{"event": 4, "text": "等一下。"}],
        ]
    )

    class Connector:
        def invoke(self, messages, **kwargs):
            return json.dumps({"edits": next(changes)})

    monkeypatch.setattr(autodraft, "_connector", Connector)
    base = board([a, b, c, d])
    result = story_revision.revise(base, {"edit_story": True, "instruction": "第1幕第4条换成「等一下。」保留其他台词。"})
    events = result["json"]["shots"][0]["events"]
    assert events[:-1] == base["shots"][0]["events"][:-1]
    assert events[-1]["text"] == "等一下。"


def test_auto_group_only_narrated_shared_actions_by_location():
    asset = copy.deepcopy(board([a, b, c, d]))
    asset["roles"].append(
        dict(
            asset["roles"][0],
            id="character_3",
            name="旁白",
            position="none",
            presence="off_screen",
            initially_visible=False,
        )
    )
    asset["execution"]["voices"]["character_3"] = "adult voice"
    asset["source_script"] = "人物A动作：喝酒\n旁白：昨晚两人在喝酒。\n旁白：天亮了。\n人物A动作：卖早饭"
    events = contract.parse_script(asset["source_script"], asset["roles"], "zh")
    asset["shots"] = [
        {"id": f"scene_{i:02d}", "duration_seconds": 3.0, "events": [e]} for i, e in enumerate(events, 1)
    ]
    asset["target_duration_seconds"] = 12
    asset["event_locations"] = {
        "event_001": {"name": "出租屋", "en": "Rental room", "blocking": {"人物A": "左", "人物B": "右"}},
        "event_003": {"name": "摊位", "en": "Street stall", "blocking": {"人物A": "左", "人物B": "右"}},
    }
    asset["execution"]["directions"] = {
        "event_001": "Character 1 and Character 2 drink together.",
        "event_004": "Character 1 and Character 2 sell breakfast together.",
    }
    asset["action_participants"] = {
        key: ["character_1", "character_2"] for key in asset["execution"]["directions"]
    }
    grouped = autodraft._group_narrated_actions(asset)
    assert [s["events"] for s in grouped["shots"]] == [events[:2], events[2:]]
    assert len(asset["shots"]) == 4
    asset["shots"][1]["events"][0]["character"] = "character_1"
    assert autodraft._group_narrated_actions(asset) is asset


def test_locked_phone_views_rebudget_and_keep_performances():
    original = board([a, b, c, d])
    original["timing_mode"] = "net_v1"
    base = contract.validate_v2(original)
    visits = phone_plan()["visits"]
    result, changed = story_revision._locked_panels(base, {"visits":visits}, "")
    assert changed
    assert [len(shot["events"]) for shot in result["shots"]] == [1, 2, 1]
    assert [e for shot in result["shots"] for e in shot["events"]] == base["shots"][0]["events"]
    assert result["event_locations"]["event_004"]["split"]["left"] == "人物B"
    assert not any(result["event_locations"][f"event_{n:03}"].get("split") for n in range(1,4))
    assert sum(contract.allocate_frames(result)) == round(24*result["target_duration_seconds"])
    assert len(base["shots"]) == 1
    with pytest.raises(ValueError):
        story_revision._locked_panels(base, {"visits": [dict(visits[0], edits=[]), *visits[1:]]}, "")


def test_discussed_split_is_camera_only_even_when_first_response_is_blocked(monkeypatch):
    base = board([a, b, c, d])
    base["timing_mode"] = "net_v1"
    split = dict(name="双方客厅分屏", en="Split-screen, separate living rooms",
                 blocking={"人物A":"左侧客厅", "人物B":"右侧客厅"},
                 blocking_en={"人物A":"left panel", "人物B":"right panel"})
    base["event_locations"] = {e["id"]:split for e in base["shots"][0]["events"]}
    original = copy.deepcopy(base)
    visits = phone_plan()["visits"]
    for visit in visits[:-1]:
        visit["blocking_en"] = {name:"by a window" for name in visit["blocking"]}
    replies = iter([{"blocked":"story"}, {"visits": visits},
                    dict(setting="First home.", visible_state="Character 1 sits by the window.", directions={})])

    class Model:
        def invoke(self, *args, **kwargs):
            return json.dumps(next(replies), ensure_ascii=False)

    monkeypatch.setattr(autodraft, "_connector", Model)
    intent = dict(lines=[],directives=[dict(id="d1", kind="split", evidence="全程分屏"),
                                       dict(id="d2", kind="action", evidence="确认只做表情",
                                            confirmation=dict(actor="人物A", source="？？？", text="只做表情"))])
    response = story_revision.revise(base, {"turns":[dict(role="user", content="最后一幕才分屏。")],
                                            "author_intent":intent, "target":base["shots"][0]["id"]})
    result = response["json"]
    assert [r["evidence"] for r in response["author_intent"]["directives"]] == ["确认只做表情", "最后一幕才分屏。"]
    assert intent["directives"][0]["evidence"] == "全程分屏"
    assert base == original
    assert [len(s["events"]) for s in result["shots"]] == [1, 2, 1]
    assert all(loc.get("blocking_en") for loc in result["event_locations"].values())
    assert result["event_locations"]["event_004"]["split"]["left"] == "人物B"
    assert result["source_script"] == original["source_script"]
    # A panel-only change must not shorten an existing reaction or erase earlier geography.
    result["shots"][-1]["duration_seconds"] += 17 / 24
    result["target_duration_seconds"] += 17 / 24
    changed = copy.deepcopy(visits)
    changed[0]["en"] = "Wrong room"
    changed[2]["split"] = {"left":"人物A", "right":"人物B"}
    revision, _ = story_revision._locked_panels(result, {"visits":changed}, "")
    assert revision["shots"][-1]["duration_seconds"] == result["shots"][-1]["duration_seconds"]
    assert revision["event_locations"]["event_001"] == result["event_locations"]["event_001"]
