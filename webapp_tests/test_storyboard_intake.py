"""The storyboard intake API: script mode through the real entry.

M0 of docs/plans/2026-11-11-storyboard-intake-plan.md. The web layer has
to hand the CONFIRMED source text to the generator's first positional
argument (the core swallows unknown keywords through ``**_unused``, so a
``source_script=`` keyword would vanish silently), pass every confirmed
header field explicitly, and keep the library untouched: a draft only
lands in the editor.

The connector is a stub that ECHOES what the generator actually sent:
it assembles a contract-valid asset out of the payload it received, so
a parameter that never made it through cannot come back looking right.
No real LLM is ever called.
"""

from __future__ import annotations

import base64
import json

import pytest


# --------------------------------------------------------------------------- #
# the echoing stub
# --------------------------------------------------------------------------- #

class EchoScriptConnector:
    """Answers a script-mode call with the payload it was handed.

    The asset is rebuilt from ``asset_header`` and ``locked_events`` of
    the generator's own request, so the reply can only be valid if the
    adapter really put the confirmed content into the call. A reply that
    must be REJECTED can mutate one event (``corrupt``) - exactly the
    model-rewrote-the-words failure the contract has to catch.
    """

    timeout = 30

    def __init__(self, corrupt=None):
        self.payloads = []
        self.corrupt = corrupt  # (index, new text) or None

    def invoke(self, messages, **kwargs):
        user = next(m["content"] for m in messages if m["role"] == "user")
        payload = json.loads(user)
        self.payloads.append(payload)
        if payload.get("mode") != "script":
            return json.dumps({"version": 2}, ensure_ascii=False)
        header, events = payload["asset_header"], payload["locked_events"]
        if self.corrupt is not None:
            index, text = self.corrupt
            events = [dict(e) for e in events]
            events[index]["text"] = text
        return json.dumps(_echo_asset(header, events), ensure_ascii=False)


def _echo_asset(header, events, group=2):
    """A contract-valid asset built from the header and locked events."""
    groups = [events[i:i + group] for i in range(0, len(events), group)]
    shots = [{"id": "scene_%02d" % (n + 1), "duration_seconds": 6.0,
              "events": g} for n, g in enumerate(groups)]
    return dict(header, shots=shots, execution={
        "look": "clean modern look" if header.get("look") else "",
        "setting": "a small room" if header.get("setting") else "",
        "scene": "a cozy living room at dusk" if header.get("scene") else "",
        "visible_state": "Two people stand facing each other in the room.",
        "voices": {r["id"]: (r.get("voice") or "") for r in header["roles"]},
        "directions": {
            e["id"]: "Character %d stands up" % int(e["character"].split("_")[1])
            for e in events if e["type"] != "dialogue"},
    })


ROLES = [
    {"name": "小明", "presence": "on_screen", "position": "left"},
    {"name": "小红", "presence": "on_screen", "position": "right"},
]

#: ``role`` is the index into ROLES - the stable UI ids are the page's
#: business; what crosses the API is the position in the confirmed list.
EVENTS = [
    {"role": 0, "type": "dialogue", "text": "今天天气不错。", "language": "zh"},
    {"role": 1, "type": "action", "text": "她站起来看向窗外。", "language": "zh"},
    {"role": 0, "type": "dialogue", "text": "Hello there.", "language": "en"},
]

#: What the service layer has to serialize those events into: the
#: character id first (never a display name that could collide), the
#: type, the language tag only when it differs from the script language.
SERIALIZED = ("character_1 dialogue：今天天气不错。\n"
              "character_2 action：她站起来看向窗外。\n"
              "character_1 dialogue [en]：Hello there.")


def _post_script(client, monkeypatch, stub, **overrides):
    from webapp.services import autodraft
    monkeypatch.setattr(autodraft, "_connector", lambda: stub)
    body = {
        "mode": "script",
        "name": "草稿",
        "language": "zh",
        "roles": ROLES,
        "events": EVENTS,
        "shot_count": 0,
        "target_duration_seconds": 20,
        "audio_mode": "generated",
        "camera": {"framing": "medium_shot", "movement": "locked",
                   "perspective": "observer"},
        "look": "清新现代", "setting": "小房间", "scene": "傍晚的客厅",
        "constraints": "保持两人同框",
        "critic": "off",
    }
    body.update(overrides)
    return client.post("/api/scripts/auto", json=body)


# --------------------------------------------------------------------------- #
# the source text reaches the generator's first positional argument
# --------------------------------------------------------------------------- #

def test_planner_adds_optional_bilingual_cast_only_after_header_validation(client, monkeypatch):
    from webapp.services import autodraft
    class WithCast(EchoScriptConnector):
        def invoke(self, messages, **kwargs):
            assert "casting_defaults" in messages[0]["content"]
            assert "independent of casting" in messages[0]["content"]
            raw = json.loads(super().invoke(messages, **kwargs))
            raw["casting_defaults"] = dict(
                character_1=dict(appearance="穿蓝衣的少年", appearance_en="a boy in blue",
                                 voice="清亮少年音", voice_en="a bright youthful voice"),
                character_2=dict(appearance="穿绿衣的少女", appearance_en="a girl in green",
                                 voice="低音", voice_en="deep voice"))
            return json.dumps(raw)
    stub = WithCast()
    result = _post_script(client, monkeypatch, stub, setting="")
    assert result.status_code == 200, result.get_json()
    board = result.get_json()["json"]
    assert "casting_defaults" not in board
    from webapp.services import script_application
    assert script_application.describe(board)["scenes"][0]["description"] == "a cozy living room at dusk"
    assert set(board["character_designs"]) == set(board["execution"]["character_designs"]) == {"character_1","character_2"}
    assert board["roles"][0]["voice"] == "清亮少年音"
    assert not board["roles"][1]["voice"]
    assert board["execution"]["voices"] == {"character_1":"a bright youthful voice","character_2":""}
    assert not stub.payloads[0]["asset_header"]["roles"][0]["voice"]
    assert "a boy in blue" not in board["execution"]["directions"]["event_002"]
    assert "穿蓝衣的少年" in autodraft._mirror_prompt(board)
    assert autodraft._apply_cast_defaults(board, {"character_1":{"voice":"低音","voice_en":"deep"}})[0] == board


def test_partial_defaults_request_only_missing_timbre_and_ignore_extra_edits(client, monkeypatch):
    class Partial(EchoScriptConnector):
        def invoke(self, messages, **kwargs):
            request = json.loads(messages[1]["content"])
            if request["mode"] == "casting_defaults":
                assert request["required"] == {"character_1":{"voice":"中文声线","voice_en":"English timbre"}}
                return json.dumps(dict(character_1=dict(voice="清亮",voice_en="clear and light",
                    appearance="改动",appearance_en="changed"),source_script="被改写"))
            draft = json.loads(super().invoke(messages, **kwargs))
            draft["casting_defaults"] = dict(character_1=dict(appearance="蓝衣",appearance_en="a boy in blue"),
                                            character_2=dict(appearance="绿衣",appearance_en="a girl in green"))
            return json.dumps(draft)
    board = _post_script(client, monkeypatch, Partial()).get_json()["json"]
    assert board["character_designs"]["character_1"]=="蓝衣"
    assert board["execution"]["voices"]["character_1"]=="clear and light"
    assert board["source_script"]==SERIALIZED


def test_the_source_text_reaches_the_first_argument_and_the_header_is_full(
        client, monkeypatch):
    stub = EchoScriptConnector()
    response = _post_script(client, monkeypatch, stub)
    assert response.status_code == 200, response.get_json()
    data = response.get_json()

    # One script call. A missing profile can only request the missing fields.
    assert [p["mode"] for p in stub.payloads] == ["script", "casting_defaults"]
    assert set(stub.payloads[1]["required"]["character_2"]) == {"appearance","appearance_en"}
    assert "shots" not in stub.payloads[1]
    payload = stub.payloads[0]
    assert payload["mode"] == "script"
    # THE regression this file exists for: the confirmed events travel as
    # the first positional argument (``concept``), which is where the core
    # reads them into asset_header.source_script and locked_events. A
    # source_script= keyword would be swallowed by **_unused and the call
    # would fail on an empty concept instead.
    assert payload["asset_header"]["source_script"] == SERIALIZED
    assert [e["id"] for e in payload["locked_events"]] == \
        ["event_001", "event_002", "event_003"]
    assert payload["asset_header"]["name"] == "草稿"
    assert payload["asset_header"]["language"] == "zh"
    assert payload["asset_header"]["camera"] == {
        "framing": "medium_shot", "movement": "locked", "perspective": "observer"}
    assert payload["asset_header"]["look"] == "清新现代"
    assert payload["asset_header"]["setting"] == "小房间"
    assert payload["asset_header"]["scene"] == "傍晚的客厅"
    assert payload["asset_header"]["constraints"] == "保持两人同框"
    assert payload["asset_header"]["target_duration_seconds"] == 20.0
    assert payload["asset_header"]["roles"][0]["name"] == "小明"

    # The draft comes back with the normalized events for the page to
    # cross-check against what the user confirmed.
    assert [e["id"] for e in data["events"]] == \
        ["event_001", "event_002", "event_003"]
    assert data["events"][2]["language"] == "en"
    assert data["json"]["name"] == "草稿"


def test_an_unknown_mode_is_a_field_error(client):
    response = client.post("/api/scripts/auto", json={
        "mode": "free", "concept": "随便"})
    assert response.status_code == 400
    assert "mode" in response.get_json()["error"]


# --------------------------------------------------------------------------- #
# round-trip: structured events -> source text -> the shared parser
# --------------------------------------------------------------------------- #

def test_a_confirmed_event_list_round_trips_through_the_parser(
        client, monkeypatch):
    stub = EchoScriptConnector()
    response = _post_script(client, monkeypatch, stub)
    assert response.status_code == 200, response.get_json()
    events = response.get_json()["events"]
    assert [(e["type"], e["character"], e["text"], e["language"])
            for e in events] == [
        ("dialogue", "character_1", "今天天气不错。", "zh"),
        ("action", "character_2", "她站起来看向窗外。", "zh"),
        ("dialogue", "character_1", "Hello there.", "en"),
    ]


def test_an_event_with_an_internal_newline_is_refused_before_the_call(
        client, monkeypatch):
    stub = EchoScriptConnector()
    events = [dict(e) for e in EVENTS]
    events[0] = dict(events[0], text="第一行\n第二行")
    response = _post_script(client, monkeypatch, stub, events=events)
    assert response.status_code == 400
    assert "换行" in response.get_json()["error"]
    assert not stub.payloads  # refused before any provider call


def test_a_role_name_with_a_separator_is_refused_before_the_call(
        client, monkeypatch):
    stub = EchoScriptConnector()
    roles = [dict(r) for r in ROLES]
    roles[0] = dict(roles[0], name="小明|小红")
    response = _post_script(client, monkeypatch, stub, roles=roles)
    assert response.status_code == 400
    assert "小明" in response.get_json()["error"]
    assert not stub.payloads


def test_shot_count_above_the_event_count_is_refused_before_the_call(
        client, monkeypatch):
    stub = EchoScriptConnector()
    response = _post_script(client, monkeypatch, stub, shot_count=5)
    assert response.status_code == 400
    assert "shot_count" in response.get_json()["error"]
    assert not stub.payloads


# --------------------------------------------------------------------------- #
# a model that rewrites the confirmed words is rejected
# --------------------------------------------------------------------------- #

def test_a_model_that_rewrites_a_line_is_rejected(client, monkeypatch):
    stub = EchoScriptConnector(corrupt=(0, "今天天气很好。"))
    response = _post_script(client, monkeypatch, stub)
    assert response.status_code == 400
    # The contract names the exact event that was rewritten.
    assert "source events differ" in response.get_json()["error"]
    assert "今天天气不错" in response.get_json()["error"]


# --------------------------------------------------------------------------- #
# a draft never writes to the library
# --------------------------------------------------------------------------- #

def test_a_script_draft_writes_nothing_to_the_library(
        client, monkeypatch):
    stub = EchoScriptConnector()
    response = _post_script(client, monkeypatch, stub)
    assert response.status_code == 200, response.get_json()
    assert client.get("/api/scripts").get_json()["names"] == []


# --------------------------------------------------------------------------- #
# M1: POST /api/scripts/intake, action=read - reading the materials
# --------------------------------------------------------------------------- #

class ReadingStub:
    """Answers a reading call once, or raises like a provider would."""

    timeout = 30

    def __init__(self, replies=None, errors=None):
        self.replies = list(replies or [])
        self.errors = list(errors or [])
        self.calls = []

    def invoke(self, messages, **kwargs):
        self.calls.append(messages)
        if self.errors:
            raise Exception(self.errors.pop(0))
        return self.replies.pop(0) if self.replies else "not json"


READ_REPLY = json.dumps({
    "observed": ["图中可见一名穿蓝色外套的年轻人站在厨房里。"],
    "proposed": ["他可能是刚搬来的租客，正在检查屋子。"],
    "conflicts": [],
}, ensure_ascii=False)

CONFLICT_REPLY = json.dumps({
    "observed": ["图中可见两名女性。"],
    "proposed": [],
    "conflicts": [{"field": "人物", "image": "图中是两名女性",
                   "text": "原文写的是一名男性和一名女性"}],
}, ensure_ascii=False)


def _png_data_url(width=8, height=8) -> str:
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (12, 34, 56)).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _post_read(client, monkeypatch, stub, **overrides):
    from webapp.services import autodraft
    monkeypatch.setattr(autodraft, "_connector", lambda: stub)
    body = {
        "request_id": "req-1",
        "revision": 3,
        "action": "read",
        "text": "他在厨房里发现了一只猫。",
    }
    body.update(overrides)
    return client.post("/api/scripts/intake", json=body)


def test_a_text_only_reading_comes_back_grouped(client, monkeypatch):
    stub = ReadingStub(replies=[READ_REPLY])
    response = _post_read(client, monkeypatch, stub)
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data["code"] == "ok"
    assert data["request_id"] == "req-1"
    assert data["revision"] == 3
    reading = data["reading"]
    assert reading["basis"] == "text"
    assert reading["observed"][0]["id"]      # stable ids for editing
    assert reading["observed"][0]["text"].startswith("图中可见")
    assert reading["proposed"][0]["text"]
    assert reading["conflicts"] == []
    # the model saw the author's text
    user = stub.calls[0][1]["content"]
    assert "他在厨房里发现了一只猫。" in user


def test_an_image_reading_sends_the_image_and_comes_back_supported(
        client, monkeypatch):
    stub = ReadingStub(replies=[READ_REPLY])
    url = _png_data_url()
    response = _post_read(client, monkeypatch, stub, image=url)
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data["reading"]["vision"] == "supported"
    assert data["reading"]["basis"] == "image"
    content = stub.calls[0][1]["content"]
    kinds = [part["type"] for part in content]
    assert "image_url" in kinds and "text" in kinds
    assert content[0]["image_url"]["url"] == url


def test_a_platform_that_cannot_see_images_needs_a_caption(
        client, monkeypatch):
    stub = ReadingStub(errors=[
        "attempt 1/3 failed with HTTP 400 body='image input is not "
        "supported for this model'"])
    response = _post_read(client, monkeypatch, stub,
                          text="", image=_png_data_url())
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    # a business state, not an error: the materials survive
    assert data["code"] == "needs_caption"
    assert data["reading"]["vision"] == "unsupported"
    assert data["reading"]["observed"] == []


def test_a_manual_caption_carries_the_reading_after_vision_fails(
        client, monkeypatch):
    stub = ReadingStub(errors=[
        "attempt 1/3 failed with HTTP 400 body='this model does not "
        "accept image content'"],
        replies=[READ_REPLY])
    response = _post_read(client, monkeypatch, stub,
                          text="他发现了什么。",
                          image=_png_data_url(),
                          manual_caption="一个年轻人站在厨房里。")
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data["code"] == "ok"
    assert data["reading"]["vision"] == "unsupported"
    assert data["reading"]["basis"] == "caption"
    # the second call went out as plain text, carrying the caption
    assert len(stub.calls) == 2
    second = stub.calls[1][1]["content"]
    assert isinstance(second, str)
    assert "一个年轻人站在厨房里。" in second
    assert data["reading"]["observed"]


def test_conflicts_between_the_picture_and_the_text_come_back_named(
        client, monkeypatch):
    stub = ReadingStub(replies=[CONFLICT_REPLY])
    response = _post_read(client, monkeypatch, stub, image=_png_data_url())
    assert response.status_code == 200, response.get_json()
    conflicts = response.get_json()["reading"]["conflicts"]
    assert conflicts[0]["field"] == "人物"
    assert conflicts[0]["image"] and conflicts[0]["text"]


def test_a_forged_image_type_is_refused(client, monkeypatch):
    import base64
    stub = ReadingStub(replies=[READ_REPLY])
    forged = "data:image/png;base64," + base64.b64encode(b"not a png").decode()
    response = _post_read(client, monkeypatch, stub, text="", image=forged)
    assert response.status_code == 415
    assert not stub.calls


def test_an_svg_is_refused_with_a_reselection_hint(client, monkeypatch):
    stub = ReadingStub(replies=[READ_REPLY])
    svg = "data:image/svg+xml;base64," + base64.b64encode(
        b"<svg xmlns='http://www.w3.org/2000/svg'/>").decode()
    response = _post_read(client, monkeypatch, stub, text="", image=svg)
    assert response.status_code == 415
    assert "SVG" in response.get_json()["error"] or "重新选择" in response.get_json()["error"]


def test_a_huge_decoded_image_is_refused(client, monkeypatch):
    stub = ReadingStub(replies=[READ_REPLY])
    response = _post_read(client, monkeypatch, stub, text="",
                          image=_png_data_url(width=7000, height=3000))
    assert response.status_code == 413
    assert not stub.calls


def test_an_oversized_body_is_refused(client, monkeypatch):
    stub = ReadingStub(replies=[READ_REPLY])
    response = _post_read(client, monkeypatch, stub,
                          text="x" * (9 * 1024 * 1024))
    assert response.status_code == 413
    assert not stub.calls


def test_an_upstream_auth_failure_is_classified_and_kept(client, monkeypatch):
    stub = ReadingStub(errors=[
        "attempt 1/3 failed with HTTP 401 body='invalid api key'"])
    response = _post_read(client, monkeypatch, stub)
    assert response.status_code == 400
    data = response.get_json()
    assert data["code"] == "auth"
    assert data["request_id"] == "req-1"
    assert "401" in data["error"] or "key" in data["error"]


def test_an_upstream_rate_limit_is_classified(client, monkeypatch):
    stub = ReadingStub(errors=["attempt 3/3 failed with HTTP 429 body='rate limit'"])
    response = _post_read(client, monkeypatch, stub)
    assert response.status_code == 400
    assert response.get_json()["code"] == "rate_limited"


def test_a_model_reply_that_is_not_json_is_reported(client, monkeypatch):
    stub = ReadingStub(replies=["我看不懂你的问题"])
    response = _post_read(client, monkeypatch, stub)
    assert response.status_code == 400
    assert response.get_json()["code"] == "bad_reply"


def test_a_reading_without_a_request_id_is_a_field_error(client, monkeypatch):
    stub = ReadingStub(replies=[READ_REPLY])
    body = {"revision": 1, "action": "read", "text": "点子"}
    from webapp.services import autodraft
    monkeypatch.setattr(autodraft, "_connector", lambda: stub)
    response = client.post("/api/scripts/intake", json=body)
    assert response.status_code == 400
    assert not stub.calls


def test_an_unknown_action_is_a_field_error(client, monkeypatch):
    stub = ReadingStub(replies=[READ_REPLY])
    response = _post_read(client, monkeypatch, stub, action="dream")
    assert response.status_code == 400
    assert not stub.calls


def test_a_reading_writes_nothing_to_the_library(client, monkeypatch):
    stub = ReadingStub(replies=[READ_REPLY])
    response = _post_read(client, monkeypatch, stub)
    assert response.status_code == 200, response.get_json()
    assert client.get("/api/scripts").get_json()["names"] == []


# --------------------------------------------------------------------------- #
# M2: action=events - structuring the text into roles and events
# --------------------------------------------------------------------------- #

def _post_events(client, monkeypatch, stub=None, **overrides):
    from webapp.services import autodraft
    if stub is not None:
        monkeypatch.setattr(autodraft, "_connector", lambda: stub)
    body = {
        "request_id": "req-2",
        "revision": 5,
        "action": "events",
        "text": "",
    }
    body.update(overrides)
    return client.post("/api/scripts/intake", json=body)


def test_role_labelled_text_is_parsed_without_a_model_call(client, monkeypatch):
    """Text that is already role-labelled event lines goes through the
    shared parser deterministically - no model, no rewrites (§4.1)."""
    stub = ReadingStub(replies=["{}"])
    text = ("小明：今天天气不错。\n"
            "小红动作：她站起来看向窗外。\n"
            "小明 [en]：Hello there.")
    response = _post_events(client, monkeypatch, stub, text=text)
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data["code"] == "ok"
    events = data["events"]
    assert events["mode"] == "parsed"
    assert not stub.calls, "already-parseable text must not reach a model"
    assert [r["name"] for r in events["roles"]] == ["小明", "小红"]
    assert [e["text"] for e in events["events"]] == [
        "今天天气不错。", "她站起来看向窗外。", "Hello there."]
    assert [e["type"] for e in events["events"]] == [
        "dialogue", "action", "dialogue"]
    assert events["events"][2]["language"] == "en"
    # 原文片段映射：每条事件认领自己所在的整行（「小明：今天天气不错。」
    # 整行 10 个字符），角色标签不算“没分配的内容”。
    assert events["events"][0]["span"] == [0, 10]
    assert events["unmapped"] == []
    assert not any(e["addition"] for e in events["events"])


def test_plain_text_gets_model_proposals_with_piece_mapping(client, monkeypatch):
    stub = ReadingStub(replies=[json.dumps({
        "roles": [{"name": "小明", "presence": "on_screen", "position": "left"},
                  {"name": "小红", "presence": "on_screen", "position": "right"}],
        "events": [
            {"role": 0, "type": "dialogue", "text": "今天天气不错。",
             "language": "zh", "source": "小明说：\u201c今天天气不错。\u201d"},
            {"role": 1, "type": "action", "text": "她站起来看向窗外。",
             "language": "zh", "source": "小红站起来，看向窗外"},
            {"role": 0, "type": "dialogue", "text": "我们去公园吧。",
             "language": "zh", "source": ""},
        ],
    }, ensure_ascii=False)])
    text = "小明说：\u201c今天天气不错。\u201d\n小红站起来，看向窗外。\n两人商量着出门。"
    response = _post_events(client, monkeypatch, stub, text=text)
    assert response.status_code == 200, response.get_json()
    events = response.get_json()["events"]
    assert events["mode"] == "proposed"
    assert events["events"][0]["span"] is not None    # 原文片段被找到
    assert events["events"][2]["addition"] is True    # 模型补写，默认待确认
    assert events["events"][2]["span"] is None
    # 没被任何事件认领的原文片段单独报出来（§4.1 未分配片段）。
    unmapped_texts = [piece["text"] for piece in events["unmapped"]]
    assert any("两人商量" in t for t in unmapped_texts), unmapped_texts
    assert not any("今天天气不错" in t for t in unmapped_texts)


def test_a_model_reply_with_a_bad_role_reference_is_refused(client, monkeypatch):
    stub = ReadingStub(replies=[json.dumps({
        "roles": [{"name": "小明", "presence": "on_screen", "position": "left"}],
        "events": [{"role": 5, "type": "dialogue", "text": "hi",
                    "language": "zh", "source": ""}],
    }, ensure_ascii=False)])
    response = _post_events(client, monkeypatch, stub, text="一段故事")
    assert response.status_code == 400
    assert response.get_json()["code"] == "bad_reply"


def test_events_for_empty_text_is_a_field_error(client, monkeypatch):
    response = _post_events(client, monkeypatch, text="   ")
    assert response.status_code == 400
    assert not response.get_json().get("events")


# --------------------------------------------------------------------------- #
# M2: POST /api/scripts/intake/validate - deterministic checks, no model
# --------------------------------------------------------------------------- #

def _post_validate(client, **overrides):
    body = {
        "request_id": "req-3",
        "revision": 7,
        "roles": [
            {"name": "小明", "presence": "on_screen", "position": "left"},
            {"name": "小红", "presence": "on_screen", "position": "right"},
        ],
        "events": [
            {"role": 0, "type": "dialogue", "text": "今天天气不错。", "language": "zh"},
            {"role": 1, "type": "action", "text": "她站起来看向窗外。", "language": "zh"},
        ],
        "name": "确认稿", "language": "zh", "shot_count": 0,
        "target_duration_seconds": 20, "audio_mode": "generated",
        "camera": {"framing": "medium_shot", "movement": "locked",
                   "perspective": "observer"},
        "look": "", "setting": "", "scene": "", "constraints": "",
        "light": "follow_image", "light_text": "",
    }
    body.update(overrides)
    return client.post("/api/scripts/intake/validate", json=body)


def test_validate_normalizes_and_reports_the_serialized_source(client):
    response = _post_validate(client)
    assert response.status_code == 200, response.get_json()
    data = response.get_json()
    assert data["code"] == "ok"
    result = data["validation"]
    assert result["ok"] is True
    assert result["source_script"] == (
        "character_1 dialogue：今天天气不错。\n"
        "character_2 action：她站起来看向窗外。")
    assert [e["id"] for e in result["events"]] == ["event_001", "event_002"]
    assert result["roles"][0]["id"] == "character_1"


def test_validate_names_the_offending_line(client):
    response = _post_validate(client, events=[
        {"role": 0, "type": "dialogue", "text": "第一行", "language": "zh"},
        {"role": 9, "type": "dialogue", "text": "坏引用", "language": "zh"},
    ])
    assert response.status_code == 200, response.get_json()
    result = response.get_json()["validation"]
    assert result["ok"] is False
    assert result["errors"]
    assert result["errors"][0]["event_index"] == 1
    assert "角色" in result["errors"][0]["message"]


def test_validate_refuses_shot_count_above_events_before_any_model(client):
    response = _post_validate(client, shot_count=5)
    assert response.status_code == 200
    result = response.get_json()["validation"]
    assert result["ok"] is False
    assert any("shot_count" in e["message"] for e in result["errors"])


def test_validate_flags_an_internal_newline_as_a_field_error(client):
    response = _post_validate(client, events=[
        {"role": 0, "type": "dialogue", "text": "第一行\n第二行", "language": "zh"},
    ])
    assert response.status_code == 200
    result = response.get_json()["validation"]
    assert result["ok"] is False
    assert any("换行" in e["message"] for e in result["errors"])
    assert result["errors"][0]["event_index"] == 0


def test_validate_reports_a_provable_duration_conflict(client):
    # 足够多、足够长的事件塞进 1 秒的目标时长是可证明不可行的
    # （H3 网格的每镜下限），要在调用模型之前就说清楚。
    many = [{"role": 0, "type": "dialogue", "text": "这是一句需要慢慢说的台词" * 12,
             "language": "zh"} for _ in range(30)]
    response = _post_validate(client, events=many, shot_count=0,
                              target_duration_seconds=1)
    assert response.status_code == 200
    result = response.get_json()["validation"]
    assert result["ok"] is False
    assert result["errors"], "a provably impossible duration must be refused"


def test_validate_rejects_an_unknown_camera_without_a_model(client):
    response = _post_validate(client, camera={"framing": "dutch",
                                              "movement": "locked",
                                              "perspective": "observer"})
    assert response.status_code == 200
    result = response.get_json()["validation"]
    assert result["ok"] is False
    assert any("camera" in e["message"] for e in result["errors"])


def test_validate_without_request_id_is_refused(client):
    response = client.post("/api/scripts/intake/validate",
                           json={"revision": 1})
    assert response.status_code == 400


def test_validate_writes_nothing_to_the_library(client):
    response = _post_validate(client)
    assert response.status_code == 200
    assert client.get("/api/scripts").get_json()["names"] == []


# --------------------------------------------------------------------------- #
# Batch A / F03: the confirmed picture reading feeds the event structuring
# --------------------------------------------------------------------------- #

_PICTURE_EVENTS_REPLY = json.dumps({
    "roles": [
        {"name": "年轻人", "presence": "on_screen", "position": "left"},
        {"name": "橘猫", "presence": "on_screen", "position": "right"},
    ],
    "events": [
        {"role": 0, "type": "dialogue", "text": "你好呀，小家伙。",
         "language": "zh", "source": ""},
        {"role": 1, "type": "action", "text": "橘猫蹭了蹭他的裤脚。",
         "language": "zh", "source": ""},
    ],
}, ensure_ascii=False)


def test_a_picture_only_reading_can_be_structured(client, monkeypatch):
    """No text at all - the confirmed picture reading alone is enough
    material, and nothing it produces counts as an addition (there is
    no author text to be unfaithful to)."""
    stub = ReadingStub(replies=[_PICTURE_EVENTS_REPLY])
    response = _post_events(client, monkeypatch, stub, text="", reading={
        "basis": "image", "caption": "",
        "observed": ["图中可见一名穿蓝外套的年轻人蹲在厨房，旁边有一只橘猫。"],
        "proposed": ["他可能是外卖员，正给这只猫送餐。"],
        "conflicts": [],
    })
    assert response.status_code == 200, response.get_json()
    events = response.get_json()["events"]
    assert events["mode"] == "proposed"
    assert [r["name"] for r in events["roles"]] == ["年轻人", "橘猫"]
    assert not any(e["addition"] for e in events["events"])
    # 确认过的图片信息进了提示词，且与台词保护分开表述。
    user = stub.calls[0][1]["content"]
    assert "穿蓝外套的年轻人蹲在厨房" in user
    assert "外卖员" in user
    assert "台词保留只看作者原文" in user


def test_conflict_rulings_travel_into_the_events_prompt(client, monkeypatch):
    stub = ReadingStub(replies=[_PICTURE_EVENTS_REPLY])
    response = _post_events(client, monkeypatch, stub, text="一男一女在天台聊天。",
                            reading={
        "basis": "image", "caption": "",
        "observed": [], "proposed": [],
        "conflicts": [
            {"field": "人物", "image": "图中是两名女性", "text": "原文是一男一女",
             "resolution": "text", "override": ""},
            {"field": "地点", "image": "图中是厨房", "text": "原文是天台",
             "resolution": "manual", "override": "故事发生在天台"},
        ],
    })
    assert response.status_code == 200, response.get_json()
    user = stub.calls[0][1]["content"]
    assert "以文字为准" in user
    assert "故事发生在天台" in user
    # 原文仍是原文（台词保护对象）。
    assert "作者写的原文" in user and "一男一女在天台聊天" in user


def test_events_with_neither_text_nor_reading_is_refused(client, monkeypatch):
    stub = ReadingStub(replies=[_PICTURE_EVENTS_REPLY])
    response = _post_events(client, monkeypatch, stub, text="  ")
    assert response.status_code == 400
    assert not stub.calls


def test_a_paraphrase_cannot_pass_as_an_original_line(client, monkeypatch):
    original = "小明指着窗户说，那天晚上，我绝对没有离开这里。"
    reply = {
        "roles": [{"name": "小明"}],
        "events": [{"role": 0, "type": "dialogue", "text": "那晚我没出去。",
                    "source": original, "language": "zh"}],
    }
    stub = ReadingStub(replies=[json.dumps(reply, ensure_ascii=False)])
    response = _post_events(client, monkeypatch, stub, text=original)
    event = response.get_json()["events"]["events"][0]
    assert event["source_text"] == original
    assert event["rewritten"] is True


def test_labelled_entrances_infer_who_is_absent_at_the_start(client, monkeypatch):
    stub = ReadingStub(replies=[])
    response = _post_events(client, monkeypatch, stub, text=(
        "小兔子：你说什么是幸福？\r\n"
        "狮子入场：从岩石后慢慢走出来。\r\n"
        "狮子：对我来说，大家都害怕我、谁也不会来抢我的领地，这就是幸福。"))
    events = response.get_json()["events"]
    assert events["mode"] == "parsed"
    assert [role["initially_visible"] for role in events["roles"]] == [True, False]
    assert events["events"][1]["source_text"] == "狮子入场：从岩石后慢慢走出来。"
    assert not stub.calls


def test_one_dialogue_with_infeasible_duration_fails_precheck(client):
    response = _post_validate(
        client, events=[{"role": 0, "type": "dialogue", "text": "别开灯。",
                         "language": "zh"}],
        shot_count=0, target_duration_seconds=20)
    result = response.get_json()["validation"]
    assert not result["ok"]
    assert any("时长" in row["message"] for row in result["errors"])


def test_create_only_never_replaces_an_existing_storyboard(client):
    from test_library import SCRIPT

    asset = dict(SCRIPT, name="同名稿")
    body = {"json": asset, "on_exists": "create"}
    assert client.post("/api/scripts", json=body).status_code == 200
    assert client.post("/api/scripts", json=body).status_code == 409


def test_a_shot_without_props_has_no_handover_boilerplate():
    from mie_craft.script.builder import assemble_plan
    from test_library import SCRIPT

    board = dict(SCRIPT, constraints="author notes mention a hypothetical handover")
    plan = assemble_plan(storyboard=board, slot_bundles={})["plan"]
    prompt = "\n".join(plan["shots"][0]["prompt"])
    assert "handover" not in prompt
    assert "incidental reference props" not in prompt
    assert "<d>[Chinese] 你好</d>" in prompt


def test_confirmed_material_context_is_only_an_authoring_input(client, monkeypatch):
    stub = EchoScriptConnector()
    result = _post_script(client, monkeypatch, stub, material_context="CHOICE_FROM_SOURCE_IMAGE")
    assert result.status_code == 200, result.get_json()
    assert stub.payloads[0]["material_context"] == "CHOICE_FROM_SOURCE_IMAGE"
    assert "CHOICE_FROM_SOURCE_IMAGE" not in json.dumps(result.get_json()["json"])


def test_an_execution_only_handover_is_rejected_at_save(client, monkeypatch):
    reply = _post_script(client, monkeypatch, EchoScriptConnector())
    board = reply.get_json()["json"]
    board["execution"]["directions"]["event_002"] += " Character 2 hands Character 1 a wooden token."
    saved = client.post("/api/scripts", json={"json": board})
    assert saved.status_code == 400
    assert "execution.directions.event_002" in saved.get_json()["error"]
    assert client.get("/api/scripts").get_json()["names"] == []


def test_an_explicit_source_handover_remains_compilable(client, monkeypatch):
    events = [dict(event) for event in EVENTS]
    events[1]["text"] = "她递给小明一块木牌。"
    reply = _post_script(client, monkeypatch, EchoScriptConnector(), events=events)
    board = reply.get_json()["json"]
    board["execution"]["directions"]["event_002"] = "Character 2 hands Character 1 a wooden token."
    saved = client.post("/api/scripts", json={"json": board})
    assert saved.status_code == 200, saved.get_json()
    plan = client.post("/api/scripts/草稿/plan", json={}).get_json()["compiled_plan"]
    assert "hands Character 1 a wooden token" in json.dumps(plan)


def test_an_ordinary_look_is_not_classified_as_object_transfer(client, monkeypatch):
    reply = _post_script(client, monkeypatch, EchoScriptConnector())
    board = reply.get_json()["json"]
    board["execution"]["directions"]["event_002"] = (
        "Character 2 gives Character 1 a long look.")
    saved = client.post("/api/scripts", json={"json": board})
    assert saved.status_code == 200, saved.get_json()


def test_persistent_source_grounding_findings_prevent_candidate_delivery(client, monkeypatch):
    class GroundingCritic(EchoScriptConnector):
        def invoke(self, messages, **kwargs):
            if "SKEPTICAL QA reviewer" in messages[0]["content"]:
                return json.dumps({"findings": [{
                    "severity": "critical", "kind": "source_grounding",
                    "path": "execution.directions.event_002",
                    "fix": "Remove the added story action.",
                }]})
            return super().invoke(messages, **kwargs)

    stub = GroundingCritic()
    result = _post_script(client, monkeypatch, stub, critic="on")
    assert result.status_code == 400
    assert "execution.directions.event_002" in result.get_json()["error"]
    assert len(stub.payloads) == 3


def test_character_descriptions_are_scoped_to_the_shot():
    from mie_craft.script.contract import parse_script, to_runtime
    from test_library import SCRIPT

    board = json.loads(json.dumps(SCRIPT))
    board["roles"].append(dict(board["roles"][0], id="character_2", name="乙",
                               initially_visible=False))
    board["source_script"] += "\n乙入场：走出来。"
    parsed = parse_script(board["source_script"], board["roles"], "zh")
    board["shots"].append({"id": "scene_02", "duration_seconds": 3, "events": parsed[1:]})
    board["target_duration_seconds"] = 5
    board["continuation_overlap_frames"] = 0
    board["execution"]["directions"]["event_002"] = "Character 2 enters from the right."
    board["execution"]["voices"]["character_2"] = "adult female voice"

    first, second = to_runtime(board)["shots"]
    assert "Character 2" not in first["prompt"]
    assert "Character 2 appearance" in second["prompt"]
    assert "Not visible at the opening: Character 2" in second["prompt"]


@pytest.mark.parametrize("group", [5, 8, 10])
def test_directions_check_preserves_timing_when_revisiting_the_same_fantasy(client, monkeypatch, group):
    from contextlib import closing
    from webapp.services import autodraft, script_application, story_trace
    from test_author_review import counter_story

    story = counter_story()
    stage = dict(story["events"][6]["staging"], place="暗潮柜台")
    story["events"] = [dict(actor=actor, type=kind, text=text) for actor, kind, text in [
        ("插队大姐", "action", "身体前探，越过顾客插到柜台前"),
        ("插队大姐", "dialogue", "两个红豆派 快点我赶时间"),
        ("服务员", "dialogue", "不好意思 是这位女士先来的 请您排队"),
        ("插队大姐", "action", "肩膀一沉，不情愿地拖着步子退到顾客后面"),
        ("顾客", "action", "握紧拳头，又缓缓松开"),
        ("顾客", "thought", "哼，敢插我的队，我要全买走，让他哭去吧"),
        ("顾客", "dialogue", "红豆派还有几个"),
        ("服务员", "dialogue", "九十五个"),
        ("顾客", "thought", "啊，这么多啊，怎么办？哈~！有了"),
        ("顾客", "dialogue", "听见没有还有这么多急什么"),
    ]]
    for i in (5, 8):
        story["events"][i]["staging"] = stage
    story["intent"] = dict(lines=[], directives=[
        dict(id="d1", kind="cut", evidence="在第3幕第3条前面加一个场景，切回场景2"),
        dict(id="d2", kind="order", evidence="第四幕的场景与第2幕的要一致")])
    story["cut_before"] = {"d1":9}
    story["event_beats"] = {f"event_{i:03d}":f"b{i}" for i in range(1, 11)}

    class Planner:
        def invoke(self, messages, **kwargs):
            request = json.loads(messages[1]["content"])
            if request.get("mode") != "script":
                return '{"findings":[]}'
            return json.dumps(_echo_asset(request["asset_header"], request["locked_events"], group))

    monkeypatch.setattr(autodraft, "_connector", Planner)
    response = client.post("/api/scripts/auto", json=dict(mode="outline", outline=story,
                           connection_notes="保留导演指定的镜头连接"))
    assert response.status_code == 200, response.json.get("error")
    board = response.json["json"]
    shots = board["shots"]
    assert [len(s["events"]) for s in shots] == ([5, 3, 2] if group == 5 else [8, 2])
    assert all(s["duration_seconds"] > 0 for s in shots)
    assert shots[-1]["connection"]["mode"] == "hard_cut"
    assert [e["text"] for s in shots for e in s["events"]] == [e["text"] for e in story["events"]]
    acts = script_application.describe(board)["acts"]
    assert len(acts) == 5 and acts[1]["scene_id"] == acts[3]["scene_id"]
    assert all(a["duration_seconds"] > 0 for a in acts)
    with closing(story_trace._db()) as db:
        raw, = db.execute("SELECT detail FROM story_steps WHERE trace=? AND event='planned'",
                          (response.headers["X-Story-Trace"],)).fetchone()
    assert json.loads(raw)["events_per_shot"] == [len(s["events"]) for s in shots]
    assert all(d > 0 for d in json.loads(raw)["duration_seconds"])
    assert "红豆派" not in raw and "九十五个" not in raw


def test_board_extra_data_recovers_only_an_unambiguous_response(client,monkeypatch):
    class Reply(EchoScriptConnector):
        def invoke(self,messages,**kwargs):
            raw=super().invoke(messages,**kwargs)
            if self.payloads[-1].get("mode")!="script":
                return raw
            return raw+self.tail(raw)

    for suffix in (lambda s: s, lambda s: '}', lambda s: '\n{"casting_defaults":{}}'):
        stub=Reply()
        stub.tail=suffix
        result=_post_script(client,monkeypatch,stub)
        assert result.status_code==200, result.get_json().get("error")
        assert result.get_json()["json"]["source_script"]==SERIALIZED
        assert sum(r.get("mode")=="script" for r in stub.payloads)==1


def test_board_conflicting_documents_retry_from_source_and_log_only_shape(client,monkeypatch):
    from webapp.services import story_trace
    from contextlib import closing

    class Reply(EchoScriptConnector):
        def invoke(self,messages,**kwargs):
            assert not any("PRIVATE-MODEL-OUTPUT" in m["content"] for m in messages)
            raw=super().invoke(messages,**kwargs)
            if self.payloads[-1].get("mode")!="script":
                return raw
            return raw+json.dumps(dict(json.loads(raw),name="PRIVATE-MODEL-OUTPUT"))

    stub=Reply()
    result=_post_script(client,monkeypatch,stub)
    assert result.status_code==400 and len(stub.payloads)==3
    data=result.get_json()
    assert "分镜" in data["error"] and "RuntimeError" not in data["error"]
    with closing(story_trace._db()) as db:
        log=db.execute("SELECT attempt,detail FROM story_steps WHERE trace=? AND event='invalid_json'",
                       (data["trace_id"],)).fetchall()
    assert [a for a,_ in log]==[1,2,3]
    assert "PRIVATE-MODEL-OUTPUT" not in str(log) and "今天天气" not in str(log)
