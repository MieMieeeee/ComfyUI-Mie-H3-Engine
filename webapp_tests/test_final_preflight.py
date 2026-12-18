import copy
import json
import pytest
from test_script_application import pie, application, save
from tela_production import compile_application


def test_override_budget(pie):
    from tela_production.preflight import assess
    doc = copy.deepcopy(pie)
    doc["acts"][0]["duration_seconds"] = 90 / 24
    def report():
        plan = compile_application(doc, base_seed=192614).plan
        return assess(doc, plan)
    a = report()
    assert a["acts"][0]["frames"] == 90
    assert any(c["code"] == "frame_range" and c["act"] == 1 for c in a["checks"])
    doc["acts"][0]["duration_seconds"] = 124 / 24
    b = report()
    assert b["delivered_frames"] == a["delivered_frames"] + 34
    assert b["plan_sha256"] != a["plan_sha256"]


def test_confirm_reviewed_plan_only(client, application):
    draft = client.get(application).get_json()
    probe = save(client, application, draft, action="inspect").get_json()["preflight"]
    assert probe["acts"][0]["seed"] == 192614
    mismatch = save(client, application, draft, action="confirm", seeds={"act_01":8},
                    reviewed_plan=probe["review_id"])
    assert mismatch.status_code == 409
    ok = save(client, application, draft, action="confirm", reviewed_plan=probe["review_id"]).get_json()
    assert ok["confirmed"] and ok["preflight"] == probe
    assert client.get(application).get_json()["preflight"] == probe

def test_origin_before_sampling(pie, monkeypatch):
    from tela_production import segments, preflight
    plan=compile_application(pie).plan
    fallback={"version":1,"pictures":{},"voices":{},"videos":{}}
    monkeypatch.setattr(segments,"check_runtime",lambda *a: pytest.fail("reached sampling setup"))
    node=segments.FirstPass()
    with pytest.raises(ValueError, match="未校验"):
        node.run(json.dumps(plan),None,asset_collection=fallback,require_origin=True)
    col=dict(fallback,h3_origin=preflight.origin(plan))
    other=json.loads(json.dumps(plan,sort_keys=True,indent=4))
    preflight.check_origin(other,col,True)
    for key in ("length","seed","prompt","references"):
        wrong=copy.deepcopy(plan)
        wrong["shots"][0][key]=None
        with pytest.raises(ValueError, match="scene_01.*"+key):
            node.run(json.dumps(wrong),None,asset_collection=col)
    assert preflight.check_origin(plan,fallback,False) is False

def test_legacy_media_warning_only_for_shots_using_unverified_content(pie):
    from tela_production.preflight import assess
    binding = pie["bindings"][-1]
    pie["bindings"] = [binding]
    plan = compile_application(pie).plan
    def warnings():
        return [c["act"] for c in assess(pie, plan)["checks"] if c["code"] == "media_unverified"]
    assert warnings() == [1, 3, 5]
    binding["media_sha256"] = "a" * 64
    assert not warnings()


def test_media_replacement_and_crop(pie,tmp_path):
    from tela_production.media import asset_collection, media_hash
    doc = copy.deepcopy(pie)
    binding = doc["bindings"][-1]
    doc["bindings"] = [binding]
    binding.update(source={"kind":"input_image","ref":"here.png"},preprocess={},
                   media_sha256=media_hash(b"old",{}))
    def probe():
        return asset_collection(compile_application(doc),tmp_path,tmp_path,None,fingerprint=True)
    path = tmp_path / "here.png"
    path.write_bytes(b"old")
    assert probe()
    path.write_bytes(b"new")
    with pytest.raises(ValueError,match="素材"):
        probe()
    path.write_bytes(b"old")
    binding["preprocess"]={"crop":{"x":0,"width":1,"height":1}}
    with pytest.raises(ValueError,match="素材"):
        probe()

def test_posture_sources_and_transitions():
    from tela_production.preflight import posture_conflict
    for start in ("坐在床沿", "sitting on the bed"):
        assert posture_conflict([start], ["小猫站在窗前", "<Character 1> faces left."])
        assert not posture_conflict([start], ["起身走到窗前，站在窗边"])
        assert not posture_conflict([start], ["坐在床沿，面对窗户"])
    assert posture_conflict(["站在门外"], ["<Character 1> sits at a desk."])
    assert not posture_conflict(["站在门外"], ["坐下来喝茶"])


@pytest.mark.parametrize("intro, role, text, during, expect", [
    ("dialogue", "a", "快起身！", {}, True),
    ("action", "a", "两人一起点头", {}, True),
    ("action", "b", "两人一起走到窗边", {}, False),
    ("dialogue", "a", "来看看", {"text": "起身走向窗边"}, False),
    ("dialogue", "a", "来看看", {"en": "stands up"}, False),
    ("enter", "a", "从门外进来", {}, False),
])
def test_first_solo_action_checks_opening_until_movement(intro, role, text, during, expect):
    from tela_production.preflight import _staging
    board = dict(roles=[dict(id="a", name="小猫"), dict(id="b", name="爸爸")],
                 action_participants={"one": ["a", "b"]} if intro == "action" else {},
                 execution={"directions": {"two": "faces the window"}})
    act = dict(event_ids=["one", "two", "three"], blocking_en={"a": "sitting on the bed"})
    events = [dict(id="one", character=role, type=intro, text=text, during=during),
              dict(id="two", character="a", type="action", text="站在窗边"),
              dict(id="three", character="a", type="action", text="站在窗边微笑")]
    flags = []
    _staging(board, act, events, {}, lambda code, msg, ids: flags.append((code, ids)))
    assert [ids for code, ids in flags if code == "posture"] == ([["two"]] if expect else [])


def test_visual_check_is_explicit_and_bound_to_current_image(client,application,monkeypatch):
    from test_shot_visuals import upload
    from webapp.services import autodraft
    calls = []
    monkeypatch.setattr(autodraft, "_connector", lambda: object())
    def ask(*a,**kw):
        calls.append(a)
        return '{"state":"unclear","note":"窗帘遮住了窗户"}'
    monkeypatch.setattr(autodraft, "_invoke", ask)
    draft=client.get(application).get_json()
    delta={"composition:bakery":dict(mode="existing",ref=upload(client,"blue"))}
    state=save(client,application,draft,changes=delta).get_json()
    task=state["preflight"]["visuals"][0]
    assert not calls
    result=save(client,application,state,action="check_image",image_key=task["key"]).get_json()
    assert result["state"]=="unclear" and len(calls)==1
    assert calls[0][3].startswith("data:image/jpeg;base64,")
    assert save(client,application,state,action="check_image",image_key="bad").status_code==409
    assert len(calls)==1
    ok=save(client,application,state,action="confirm",image_reviews={task["key"]:result}).get_json()
    assert ok["image_reviews"][task["key"]]["state"]=="unclear"
    assert save(client,application,ok,action="save",changes={"composition:bakery":{"mode":"h3"}}).get_json()["image_reviews"]=={}

def test_stale_independent_take_rejected_before_upscale(monkeypatch):
    from tela_production import segments, takes
    shot = {"id":"scene_01","length":90,"seed":3}
    monkeypatch.setattr(takes, "read", lambda _: [{"record":{"shot":shot}}])
    monkeypatch.setattr(segments, "check_runtime", lambda *a: pytest.fail("late rejection"))
    with pytest.raises(ValueError,match="一采存档"):
        segments.SecondPass().run("x", None, None, expected_plan_sha256=takes.digest({"shots":[dict(shot,length=141)]}))
