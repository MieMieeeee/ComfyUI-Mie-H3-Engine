"""Authoring boundary only. The production compiler owns media ordering and timing."""
import json
from pathlib import Path

import pytest

from mie_craft.script.contract import validate_v2
from webapp import config
from webapp.services import script_application as app, library, comfy
from test_shot_visuals import upload


@pytest.fixture
def pie():
    path = Path(__file__).resolve().parents[1] / "webapp/examples/red_bean.application.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_shared_light_review_on_reality_and_fantasy(pie):
    from webapp.services.script_delivery import delivery
    draft = app.describe(pie["script"])
    draft["script"].update(light="custom", light_text="店内暖光，幻想冷光")
    draft["script"]["execution"]["light"] = "Warm shop, cool fantasy."
    finding, = [c for c in delivery(draft)["checks"] if c["code"] == "shared_light"]
    assert finding["acts"] == list(range(1, len(draft["acts"]) + 1))
    draft["script"]["light"] = "follow_image"
    assert not any(c["code"] == "shared_light" for c in delivery(draft)["checks"])


def test_accepted_pie(pie):
    board = validate_v2(pie["script"])
    acts = pie["acts"]
    assert [a["scene_id"] for a in acts] == ["bakery", "fantasy", "bakery", "fantasy", "bakery"]
    assert [a["transition"] for a in acts] == ["start"] + ["hard_cut"] * 4
    assert sum(a["duration_seconds"] for a in acts) == pytest.approx(25.125)
    assert len(pie["bindings"]) == 7
    dialogue = []
    for act, shot in zip(acts, board["shots"], strict=True):
        assert act["shot_ids"] == [shot["id"]]
        assert act["event_ids"] == [e["id"] for e in shot["events"]]
        assert act["duration_seconds"] == pytest.approx(shot["duration_seconds"])
        spoken = [e for e in shot["events"] if e["type"] == "dialogue"]
        assert set(act["silent"]) == set(act["present"]) - {e["character"] for e in spoken}
        dialogue.extend((e["character"], e["text"]) for e in spoken)
    assert [int(who[-1]) for who, _ in dialogue] == [2, 3, 1, 1, 3, 1, 1, 1]
    assert [text for _, text in dialogue] == [
        "两个红豆派，快点我赶时间。", "不好意思，是这位女士先来的，请您排队。", "直接全买走",
        "红豆派还有几个？", "九十五个。", "这么多……怎么办？", "有了！", "听见没有还有这么多，急什么。",
    ]


def test_pie_acts_rebuild_from_native_v2(pie):
    draft = app.describe(pie["script"])
    assert draft["acts"] == pie["acts"]
    assert draft["scenes"] == pie["scenes"]
    slots = {s["slot_id"]:s for s in draft["slots"]}
    layout = slots["composition:bakery"]
    assert layout["strong"] and layout["acts"] == [1, 3, 5]
    assert slots["voice:character_1"]["acts"] == [2, 3, 4, 5]
    assert len(layout["depends_on"]) == 4


def test_compiler_preview_uses_only_confirmed_choices(application, client):
    url = application
    draft = client.get(url).get_json()
    assert save(client, url, draft, action="confirm").get_json()["confirmed"]
    result = client.get(url+"?confirmed=1&preview=1")
    assert result.status_code == 200, result.get_json()
    audit = result.get_json()["audit"]
    assert len(audit) == 5 and sum(len(a["lines"]) for a in audit) == 8
    assert all(not a["references"]["voices"] for a in audit)


def test_delivery_tracks_returns_before_casting_without_changing_the_asset(client, pie):
    board = pie["script"]
    stored = json.dumps(board, ensure_ascii=False)
    response = client.post("/api/scripts/validate", json={"json": board}).get_json()
    assert response["ok"], response["errors"]
    report = response["delivery"]
    assert report["compiled"]
    assert [a["scene_id"] for a in report["acts"]] == ["bakery", "fantasy", "bakery", "fantasy", "bakery"]
    slots = {s["slot_id"]: s["acts"] for s in report["references"]}
    assert slots["composition:fantasy"] == [2, 4]
    assert slots["composition:bakery"] == [1, 3, 5]
    assert report["board_hash"] == app.describe(board)["board_hash"]
    assert "delivery" not in response["json"]
    assert json.dumps(board, ensure_ascii=False) == stored
    assert not any(c["code"] == "blocking" for c in report["checks"])
    from webapp.services.script_delivery import _default_plan
    assert "at the ordering counter" in " ".join(_default_plan(app.describe(board))[0]["prompt"])


def test_emotion_return_names_both_events_without_rewriting(pie):
    from webapp.services.script_delivery import delivery
    draft = app.describe(pie["script"])
    prev = draft["script"]["shots"][3]["events"][-1]
    after = draft["script"]["shots"][4]["events"][0]
    prev["text"] = "有了！"
    after.update(type="action",character=prev["character"],text="面露难色")
    before = json.dumps(draft)
    issue, = [c for c in delivery(draft)["checks"] if c["code"]=="emotion_return"]
    assert issue["acts"] == [4,5] and issue["event_ids"] == [prev["id"],after["id"]]
    assert before == json.dumps(draft)
    after["text"] = "笑着回头"
    assert not any(c["code"]=="emotion_return" for c in delivery(draft)["checks"])


def test_silent_counts_are_not_confused_with_dialogue_or_shared_action(pie):
    from webapp.services.script_delivery import delivery
    draft = app.describe(pie["script"])
    shot = draft["script"]["shots"][0]
    actions = [e for e in shot["events"] if e["type"] == "action"][:3]
    assert len(actions) == 3
    actions[0]["text"] = "连续敲门三次"
    shot["events"] = actions
    act = draft["acts"][0]
    act.update(event_ids=[e["id"] for e in actions], silent=act["present"])
    checks = delivery(draft)["checks"]
    assert any(c["code"] == "count" and c["event_ids"] == [actions[0]["id"]] for c in checks)
    assert any(c["code"] == "silent_beats" and c["acts"] == [1] for c in checks)
    shot["camera_cuts"] = [{"before_event": actions[1]["id"], "framing": "close_up"}]
    assert not any(c["code"] == "silent_beats" for c in delivery(draft)["checks"])


def test_alternation_is_per_shot_and_requires_both_sides(pie):
    from webapp.services.script_delivery import delivery
    draft = app.describe(pie["script"])
    shot = draft["script"]["shots"][0]
    for n, row in enumerate(shot["events"]):
        row.update(type="dialogue", character="character_1" if n % 2 else "character_2")
    assert "alternation" not in {c["code"] for c in delivery(draft)["checks"]}
    draft["acts"][0].update(present=["character_1"], blocking={"character_1":"左"},
                            silent=[], offscreen_speakers=["character_2"])
    assert any(c["code"] == "alternation" and c["acts"] == [1] for c in delivery(draft)["checks"])


def test_shared_source_shot_needs_confirmed_durations_before_compilation(client, application, pie):
    board = pie["script"]
    original = board["shots"]
    board["shots"] = [dict(id="scene_01", duration_seconds=25.125,
                           events=[e for shot in original for e in shot["events"]])]
    start = client.get(application).get_json()
    report = library.validate_storyboard(board)["delivery"]
    assert not report["compiled"]
    assert report["checks"][0]["code"] == "timing"
    assert len(report["acts"]) == 5
    assert len(start["errors"]) == 5
    assert save(client, application, start, action="confirm").status_code == 400
    times = {act["id"]: act["duration_seconds"] for act in pie["acts"]}
    confirmed = save(client, application, start, times=times, action="confirm")
    assert confirmed.get_json()["confirmed"]
    assert len(board["shots"]) == 1
    preview = client.get(application+"?confirmed=1&preview=1")
    assert preview.status_code == 200, preview.get_json()
    assert len(preview.get_json()["audit"]) == 5


def test_narrator_same_beat_visual_precedes_first_line_and_pause(pie):
    from tela_production import compile_application
    board=pie["script"]
    board["roles"][2].update(presence="off_screen",initially_visible=False,position="none",name="旁白")
    board.update(audio_mode="generated",target_duration_seconds=6,event_locations={},timing_mode="net_v1",
                 source_script="旁白：两个人在喝酒。\n点餐顾客动作：一起喝酒\n旁白：两个人在聊天。",
                 event_beats={"event_001":"b1","event_002":"b1","event_003":"b2"},
                 sustained_actions={"event_002":"event_003"},beat_pauses={"b1":0.3},
                 action_participants={"event_002":["character_1","character_2"]})
    events=[dict(id="event_001",character="character_3",type="dialogue",language="zh",text="两个人在喝酒。"),
            dict(id="event_002",character="character_1",type="action",language="zh",text="一起喝酒"),
            dict(id="event_003",character="character_3",type="dialogue",language="zh",text="两个人在聊天。")]
    board["shots"]=[dict(id="scene_01",duration_seconds=6,events=events)]
    board["execution"]["directions"]={"event_002":"Character 1 and Character 2 drink together."}
    d=app.describe(board)
    app._fill(d,{},{})
    result=compile_application(app.handoff(d))
    p="\n".join(result.plan["shots"][0]["prompt"])
    assert p.index("drink together")<p.index("throughout all 2")<p.index("At the same time, the off-screen narrator")<p.index("两个人在喝酒。")<p.index("Hold for 0.3")<p.index("两个人在聊天。")
    assert "\n\noverall_soundscape:" in p and "\n\nnon_diegetic_music:" in p
    assert [e["id"] for e in events]==d["acts"][0]["event_ids"]
    assert [e["event_id"] for e in result.audit[0]["lines"]]==["event_001","event_003"]


def test_narrator_only_and_silent_cast(pie):
    board = pie["script"]
    board["audio_mode"] = "generated"
    board["roles"][2].update(presence="off_screen", initially_visible=False, position="none", name="旁白")
    board["target_duration_seconds"] = 5
    board["source_script"] = "点餐顾客动作：一起喝酒\n旁白：两人在喝酒。"
    board["event_locations"] = {}
    board["shots"] = [dict(id="scene_01", duration_seconds=5, events=[
        dict(id="event_001", character="character_1", language="zh", type="action", text="一起喝酒"),
        dict(id="event_002", character="character_3", language="zh", type="dialogue", text="两人在喝酒。")])]
    board["execution"]["directions"] = {"event_001":"Character 1 and Character 2 drink together."}
    board["action_participants"] = {"event_001":["character_1","character_2"]}
    draft = app.describe(board)
    slots = [s["slot_id"] for s in draft["slots"]]
    assert [k for k in slots if k.startswith("voice:")] == ["voice:character_3"]
    assert "portrait:character_3" not in slots
    act, = draft["acts"]
    assert act["offscreen_speakers"] == ["character_3"]
    assert act["silent"] == ["character_1","character_2"]
    from webapp.services.script_delivery import delivery
    draft["script"]["execution"]["visible_state"] = "An overhead surveillance view."
    report = delivery(draft)
    assert report["acts"][0]["offscreen"] == ["旁白"]
    assert "camera" in {c["code"] for c in report["checks"]}
    assert "mouth" not in {c["code"] for c in report["checks"]}
    from webapp.services.script_delivery import _default_plan
    prompt = " ".join(_default_plan(draft)[0]["prompt"])
    assert "without speaking or lip-syncing" in prompt and "completely closed" not in prompt
    assert "lips together between bites or sips" in prompt and "maintain natural mouth movement" not in prompt
    draft["scenes"][0]["description"] = "An overhead surveillance view."
    assert "camera" not in {c["code"] for c in delivery(draft)["checks"]}
    board["source_script"] = "点餐顾客动作：一起喝酒"
    board["shots"][0]["events"].pop()
    assert not any(s["kind"] == "voice" for s in app.describe(board)["slots"])


@pytest.fixture
def application(client, pie, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "COMFYUI_ROOT", tmp_path / "comfy")
    monkeypatch.setattr(library, "get_storyboard", lambda name: {"json":pie["script"]})
    return "/api/script-applications/pie"


def save(client, url, draft, **kw):
    if kw.get("action")=="confirm":
        kw.setdefault("expected_input_hash",draft["input_hash"])
        kw.setdefault("expected_slot_hashes",draft["slot_hashes"])
    return client.post(url, json=dict(revision=draft["revision"], board_hash=draft["board_hash"], **kw))


def _actor(client, name, color, description):
    from webapp.services import shot_visuals
    raw = shot_visuals.image_path(upload(client, color)).read_bytes()
    library.save_character(name,description,"warm voice",image_raw=raw)


def test_application_failure_logs_action_and_site_without_content(client, application, monkeypatch, caplog):
    def fail(*args):
        raise ValueError("私人剧本内容")
    monkeypatch.setattr(app, "application", fail)
    response = client.post(application, json=dict(action="inspect", prompt="保密要求"))
    assert response.status_code == 400 and response.json["trace_id"] in caplog.text
    assert '"action":"inspect"' in caplog.text and "test_script_application.py:" in caplog.text
    assert "私人剧本内容" not in caplog.text and "保密要求" not in caplog.text


def test_replace_actor_uses_its_own_identity_and_tracks_changed_library_image(client,application):
    _actor(client,"cat","red","A kitten. She wears a pearl bracelet.")
    _actor(client,"lamb","blue","A lamb wearing a red scarf.")
    key="portrait:character_1"
    def portrait(data):
        return next(b for b in data["bindings"] if b["slot_id"]==key)
    d=client.get(application).get_json()
    d=save(client,application,d,changes={key:dict(mode="existing",name="cat",description_en="a tiny kitten")}).get_json()
    d=save(client,application,d,changes={key:dict(mode="existing",name="lamb")}).get_json()
    assert portrait(d)["identity_en"]=="a lamb wearing a red scarf"
    assert "description_en" not in d["choices"][key]
    _actor(client,"lamb","green","A lamb wearing a red scarf.")
    library.save_character("lamb",voice="soft voice")
    d=client.get(application).get_json()
    assert library.get_character("lamb")["description_pending"]
    assert portrait(d)["unverified"] and "identity_en" not in portrait(d)
    assert d["identities"][0]["source"]=="unverified"
    response=client.post("/api/assets/character",data=dict(name="lamb",confirm_description="yes"))
    assert response.status_code==200, response.get_json()
    d=client.get(application).get_json()
    assert portrait(d)["identity_en"]=="a lamb wearing a red scarf"
    _actor(client,"lamb","pink","A lamb wearing a blue scarf.")
    assert not library.get_character("lamb")["description_pending"]


@pytest.mark.parametrize("edit",[False,True])
def test_confirm_guards_disk_input_before_unsaved_edits(client,application,edit):
    _actor(client,"lamb","blue","A lamb wearing a red scarf.")
    d=client.get(application).get_json()
    d=save(client,application,d,changes={"portrait:character_2":dict(mode="existing",name="lamb")}).get_json()
    library.save_character("lamb",description="A lamb wearing a green scarf.")
    delta={"portrait:character_1":dict(mode="text",description_en="a white kitten")} if edit else {}
    result=save(client,application,d,action="confirm",changes=delta)
    assert result.status_code==409 and "形象" in result.get_json()["error"]
    assert "首帧" not in result.get_json()["error"] and "构图" not in result.get_json()["error"]
    assert client.get(application+"?confirmed=1").status_code==409
    fresh=client.get(application).get_json()
    assert d["revision"]==fresh["revision"] and d["input_hash"]!=fresh["input_hash"]
    ok=save(client,application,fresh,action="confirm",changes=delta)
    assert ok.get_json()["confirmed"]


def test_preview_guards_newly_selected_library_asset(client,application):
    _actor(client,"lamb","blue","A small lamb.")
    d=client.get(application).get_json()
    delta={"portrait:character_1":dict(mode="existing",name="lamb")}
    review=save(client,application,d,action="identities",changes=delta).get_json()
    assert review["identities"][0]["identity_en"]=="a small lamb"
    library.save_character("lamb",description="An adult sheep.")
    result=save(client,application,d,action="confirm",changes=delta,reviewed_input_hash=review["input_hash"])
    assert result.status_code==409
    assert save(client,application,d,action="save",changes=delta).status_code==200


def test_voice_review_follows_sample_all_the_way_to_prompt(client, application):
    from conftest import PNG_1x1, WAV_1S
    from tela_production import compile_application
    name, key = "voice-test", "voice:character_2"
    voice = "a distinctive gravelly voice"
    library.save_character(name, "A lamb.", voice, image_raw=PNG_1x1, audio_raw=WAV_1S)
    assert not library.get_character(name)["voice_description_pending"]
    library.save_character(name, audio_raw=WAV_1S[:-2]+bytes([90,12]))
    library.save_character(name, description="A singing lamb.")
    assert library.get_character(name)["voice_description_pending"]
    d = client.get(application).get_json()
    response = save(client,application,d,action="confirm",changes={
        key:dict(mode="existing",name=name),"portrait:character_2":dict(mode="existing",name=name)})
    assert response.status_code==200, response.get_json()
    d = client.get(application).get_json()
    binding = next(b for b in d["bindings"] if b["slot_id"]==key)
    assert binding["unverified"] and "timbre_en" not in binding
    def compiled():
        snapshot = client.get(application+"?confirmed=1").get_json()
        return "\n".join(compile_application(snapshot).plan["shots"][0]["prompt"])
    assert voice not in compiled() and "<Audio 1>" in compiled()
    response = client.post("/api/assets/character",data=dict(name=name,confirm_voice="yes"))
    assert response.status_code==200, response.get_json()
    assert not library.get_character(name)["voice_description_pending"]
    assert save(client,application,d,action="confirm").status_code==409
    d = client.get(application).get_json()
    assert save(client,application,d,action="confirm").status_code==200
    assert voice in compiled()


def test_sample_manifest_order_and_auto_voice_review(client, monkeypatch, tmp_path):
    from conftest import PNG_1x1, WAV_1S
    import hashlib
    # Use a non-canonical path, as with a Windows short name or junction.
    monkeypatch.setenv("MIE_ASSET_LIBRARY",str(tmp_path/"sub"/".."/"voices"))
    name = "multi"
    clips = sorted([WAV_1S, WAV_1S[:-2]+bytes([42,12])],
                   key=lambda b:hashlib.sha256(b).digest(),reverse=True)
    library._library.save_character(library.library_dir(), name, "A lamb.", "young voice",
        png_bytes_list=[PNG_1x1], wav_bytes_list=clips, voice_inferred=True, **library._library_kwargs())
    detail = library.get_character(name)
    assert detail["voice_description_pending"]
    for i,entry in enumerate(detail["audios"]):
        assert client.get(entry["url"]).data==clips[i]==library.character_audio_file(name,i).read_bytes()
    assert len(detail["audios"])==2
    library.save_character(name,voice="a warm baritone")
    assert not library.get_character(name)["voice_description_pending"]


def test_same_actor_audio_drift_does_not_share_portrait_hash(client,application):
    from conftest import PNG_1x1, WAV_1S
    name, sound, image = "same-actor", "voice:character_2", "portrait:character_2"
    library.save_character(name,"A lamb.","soft voice",image_raw=PNG_1x1,audio_raw=WAV_1S)
    d = client.get(application).get_json()
    choice = dict(mode="existing",name=name)
    before = save(client,application,d,action="save",changes={
        image:choice,sound:dict(choice,description_en="a quiet low voice")}).get_json()
    library.save_character(name,audio_raw=WAV_1S[:-2]+bytes([10,12]),confirm_voice=True)
    after = client.get(application).get_json()
    assert before["slot_hashes"][image]==after["slot_hashes"][image]
    assert before["slot_hashes"][sound]!=after["slot_hashes"][sound]
    binding = next(b for b in after["bindings"] if b["slot_id"]==sound)
    assert binding["unverified"] and "timbre_en" not in binding
    assert save(client,application,before,action="confirm").status_code==409


def test_mixed_profiles_and_confirmed_figure(client, application):
    from tela_production import compile_application
    d = client.get(application).get_json()
    choices = {
        "portrait:character_1": dict(mode="existing", ref=upload(client), description="戴着红领结的小猫",
                                     description_en="a kitten wearing a red bow"),
        "portrait:character_2": dict(mode="text", description_en="a small lamb"),
        "voice:character_2": dict(mode="text", description_en="a bright and airy voice"),
        "scene:bakery": dict(mode="text", description_en="a narrow oak bakery", ambience_en="A distant oven hum"),
        "composition:bakery": dict(mode="existing", ref=upload(client,"orange"), figure_character_3="behind the counter"),
    }
    result = save(client, application, d, action="confirm", changes=choices)
    assert result.status_code==200, result.get_json().get("error")
    snapshot = client.get(application+"?confirmed=1").get_json()
    shots = compile_application(snapshot).plan["shots"]
    p = "\n".join(shots[0]["prompt"])
    assert len(shots[0]["references"]["pictures"])==2 and not shots[0]["references"]["voices"]
    assert "a kitten wearing a red bow" in p and "Character 2: a small lamb" in p
    assert "Character 2 (S1)" in p
    assert "a bright and airy voice" in p and "<Subject 3>" not in p
    assert "<Subject 2> is the figure behind the counter in <Picture 2>" in p
    assert "partially_preserved" in p and "spatial layout only" not in p
    assert "narrow oak bakery" in p and "distant oven hum" in p
    assert all("narrow oak bakery" not in "\n".join(shots[i]["prompt"]) for i in [1,3])
    assert next(b for b in snapshot["bindings"] if b["kind"]=="portrait")["description"]=="戴着红领结的小猫"


@pytest.mark.parametrize("appearance,animals",[("",False),("an orange cat with spectacles",True),("an elderly human man",False)])
def test_confirmed_group_identity_never_assumes_species(client,application,appearance,animals):
    from tela_production import compile_application
    d=client.get(application).get_json()
    choices={"portrait:character_1":dict(mode="text",description_en="a small calico kitten"),
             "portrait:character_2":dict(mode="text",description_en="a young lamb"),
             "composition:bakery":dict(mode="existing",ref=upload(client),figure_character_3="behind the counter",
                                        appearance_character_3=appearance)}
    data=save(client,application,d,changes=choices,action="confirm").get_json()
    assert data["confirmed"]
    gaps=data["profile_gaps"]
    assert any(g["figure"] and g["role_id"]=="character_3" for g in gaps)==(not appearance)
    assert any(g["kind"]=="voice" and g["role_id"]=="character_2" for g in gaps)
    plan=compile_application(client.get(application+"?confirmed=1").get_json()).plan
    for i in (0,2,4):
        p="\n".join(plan["shots"][i]["prompt"])
        assert ("no human actors" in p)==animals
        assert appearance in p


def test_scene_replacement_suppresses_old_words_in_picture_and_video(client,application,tela_images):
    from webapp.services import application_media as media, shot_visuals
    from tela_production import compile_application
    name, key = "backdrop", "scene:bakery"
    blue, red = [shot_visuals.image_path(upload(client,color)).read_bytes() for color in ("blue","red")]
    text = "A blue room with a brass chandelier."
    def apply():
        d = client.get(application).get_json()
        result = save(client,application,d,action="confirm",changes={key:dict(mode="existing",name=name)})
        assert result.status_code==200, result.get_json()
        draft=result.get_json()
        layout=next(s for s in draft["slots"] if s["slot_id"]=="composition:bakery")
        graph,_=media._prepare(layout,draft,{}, {b["slot_id"]:b for b in draft["bindings"]})
        shot=compile_application(client.get(application+"?confirmed=1").get_json()).plan["shots"][0]
        return graph["1"]["inputs"]["prompt"], " ".join(shot["prompt"])
    first=library.save_scene(name,"吊灯",image_raw=blue,environment_en=text)
    assert all(text in p for p in apply())
    changed=library.save_scene(name,"新场景",image_raw=red,expected_hash=first["content_hash"])
    assert changed["description_pending"]
    library.save_scene(name,"新场景",ambience="A quiet hum.",expected_hash=changed["content_hash"])
    assert library.get_scene(name)["description_pending"]
    picture,video=apply()
    assert "chandelier" not in picture+video and "A quiet hum" in video
    library.save_scene(name,"新场景",image_raw=blue)
    assert all(text in p for p in apply())
    library.save_scene(name,"新场景",image_raw=red)
    r=client.post("/api/assets/scene",data=dict(name=name,description="新场景",confirm_description="yes"))
    assert r.status_code==200
    assert all(text in p for p in apply())
    library.save_scene(name,"新的文字",image_raw=blue,environment_en="A sunny garden")
    assert all("sunny garden" in p for p in apply())


def test_scene_legacy_and_no_implicit_confirmation(client):
    from webapp.services import shot_visuals
    raw=lambda c: shot_visuals.image_path(upload(client,c)).read_bytes()
    name="legacy"
    text="A blue room"
    library.save_scene(name,text,image_raw=raw("blue"))
    file=Path(library.library_dir())/"scenes"/name/"scene.json"
    payload=json.loads(file.read_text("utf8"))
    payload.pop("described_image")
    file.write_text(json.dumps(payload),"utf8")
    assert not library.get_scene(name)["description_pending"]
    library.save_scene(name,text,image_raw=raw("red"))
    assert library.get_asset_meta(name,"scene")["description_pending"]
    with pytest.raises(ValueError):
        library.save_scene(name,text,environment_en="<Subject 2> says")


def test_description_edit_requires_layout_review_before_reuse(client, application):
    original = client.get(application).get_json()
    portrait = dict(mode="existing", ref=upload(client), description_en="a blond kitten")
    choices = {"portrait:character_1":portrait, "composition:bakery":dict(mode="existing",ref=upload(client,"red"))}
    d = save(client, application, original, action="confirm", changes=choices).get_json()
    updated = save(client, application, d, action="save", changes={
        "portrait:character_1":dict(portrait, description_en="a golden kitten")}).get_json()
    assert not updated["confirmed"] and d["input_hash"]!=updated["input_hash"]
    layout = next(b for b in updated["bindings"] if b["slot_id"]=="composition:bakery")
    delta=updated["layout_changes"]["composition:bakery"][0]
    assert layout["status"]=="stale" and not delta["image"]
    assert delta["before"]=="a blond kitten" and delta["after"]=="a golden kitten"
    assert save(client,application,updated,action="confirm").status_code==400
    kept=save(client,application,updated,action="approve",slot_id="composition:bakery").get_json()
    assert not kept["layout_changes"]
    assert save(client,application,kept,action="confirm").status_code==200
    assert client.get(application).get_json()["confirmed"]


def test_layout_ignores_sound_edits_and_checks_last_seen_card(client,application):
    from webapp.services import shot_visuals
    raw=shot_visuals.image_path(upload(client,"red")).read_bytes()
    name,key="room","composition:bakery"
    library.save_scene(name,"布景",ambience="Quiet.",image_raw=raw,environment_en="Red tiles")
    choices={"scene:bakery":dict(mode="existing",name=name),key:dict(mode="existing",ref=upload(client))}
    d=save(client,application,client.get(application).get_json(),changes=choices).get_json()
    library.save_scene(name,"布景",ambience="Busy.")
    assert not client.get(application).get_json()["layout_changes"]
    library.save_scene(name,"布景",environment_en="Blue tiles")
    d=client.get(application).get_json()
    assert d["layout_changes"][key][0]["before"]=="Red tiles"
    library.save_scene(name,"布景",environment_en="Glass tiles")
    assert save(client,application,d,action="approve",slot_id=key,
                expected_input_hash=d["input_hash"],expected_slot_hashes=d["slot_hashes"]).status_code==409


def test_text_stage_roundtrip_and_local_scope(client, application):
    from tela_production import compile_application
    draft=client.get(application).get_json()
    key="composition:bakery"
    cast=next(s["opening"] for s in draft["slots"] if s["slot_id"]==key)
    layers=[dict(id=rid,x=.2+.3*i,y=.8,h=.6,flip=False,photo=False,facing="right")
            for i,rid in enumerate(sorted(cast))]
    def choice():
        return dict(mode="stage",stage=json.dumps(dict(background=False,layers=layers)))
    assert save(client,application,draft,changes={key:dict(mode="stage")}).status_code==400
    assert save(client,application,draft,changes={"portrait:character_1":choice()}).status_code==400
    saved=save(client,application,draft,changes={key:choice()})
    assert saved.status_code==200, saved.json
    data=client.get(application).get_json()
    doc=app.handoff(data)
    assert doc["script"]==draft["script"]
    assert data["choices"][key]==choice()
    shots=compile_application(doc).plan["shots"]
    for i,shot in enumerate(shots):
        prompt=" ".join(shot["prompt"])
        assert not shot["references"]["pictures"] and "<Picture" not in prompt
        if i in (0,2,4):
            assert "20 percent of frame width" in prompt and "facing screen right" in prompt
            assert "60 percent of frame height" in prompt and "50 percent from the top" in prompt
        else:
            assert "percent of frame" not in prompt
    layers[0].update(photo=True,flip=True)
    layers.reverse()
    preview=save(client,application,data,changes={key:choice()}).json
    assert preview["choices"][key]==choice()
    assert preview["input_hash"]==data["input_hash"]
    layers.reverse()
    local="layout:"+doc["acts"][2]["shot_ids"][0]
    layers[0].update(x=.9,h=.4,facing="left")
    updated=save(client,application,preview,changes={local:choice()}).json
    assert updated["input_hash"]!=data["input_hash"]
    next_shots=compile_application(app.handoff(updated)).plan["shots"]
    assert next_shots[:2]==shots[:2] and next_shots[3:]==shots[3:]
    assert "90 percent of frame width" in " ".join(next_shots[2]["prompt"])
    assert not next_shots[2]["references"]["pictures"]


def test_old_stage_with_any_placeholder_never_admits_a_silhouette(client, application):
    from tela_production import compile_application
    draft=client.get(application).get_json()
    key="composition:bakery"
    cast=next(s["opening"] for s in draft["slots"] if s["slot_id"]==key)
    layers=[dict(id=r,x=.2+.3*i,y=.9,h=.6,flip=False,photo=i!=0) for i,r in enumerate(cast)]
    stage=json.dumps(dict(background=True,layers=layers))
    choice=dict(mode="existing",ref=upload(client),stage=stage)
    result=save(client,application,draft,changes={key:choice})
    assert result.status_code==200, result.json
    assert result.json["choices"][key]==dict(mode="stage",stage=stage)
    changed=save(client,application,result.json,changes={"portrait:character_1":dict(mode="existing",ref=upload(client,"green"))})
    assert key not in changed.json["dependency_changes"]
    assert not compile_application(app.handoff(result.json)).plan["shots"][0]["references"]["pictures"]


def test_manual_stage_roundtrip_and_compiled_position(client, application):
    from tela_production import compile_application
    draft=client.get(application).get_json()
    key="composition:bakery"
    cast=next(s["opening"] for s in draft["slots"] if s["slot_id"]==key)
    layers=[dict(id=rid,x=.2+.3*i,y=.9,h=.6,flip=False,photo=True) for i,rid in enumerate(cast)]
    stage=json.dumps(dict(background=False,layers=layers))
    choice=dict(mode="existing",ref=upload(client),stage=stage)
    bad=save(client,application,draft,changes={key:dict(choice,stage=stage.replace("0.2","5.2"))})
    assert bad.status_code == 400
    result=save(client,application,draft,changes={key:choice})
    assert result.status_code == 200, result.json
    saved=client.get(application).get_json()
    assert json.loads(saved["choices"][key]["stage"])["layers"]==layers
    doc=app.handoff(saved)
    assert "left" in doc["acts"][0]["blocking_en"][layers[0]["id"]]
    assert set(doc["acts"][0]["position_overrides"]) == set(cast)
    assert "figures" not in next(b for b in doc["bindings"] if b["slot_id"]==key)
    assert compile_application(doc).plan["shots"][0]["references"]["pictures"]
    changed=save(client,application,saved,changes={"portrait:character_1":dict(mode="existing",ref=upload(client,"green"))})
    assert key in changed.json["dependency_changes"]
    resized=save(client,application,changed.json,video_size="768x768")
    assert "视频尺寸" in resized.json["dependency_changes"][key]


def test_stage_facing_reaches_opening_without_rewriting_script(client, application):
    from tela_production import compile_application
    draft=client.get(application).get_json()
    key="composition:bakery"
    cast=next(s["opening"] for s in draft["slots"] if s["slot_id"]==key)
    layers=[dict(id=rid,x=.24+.26*i,y=.9,h=.6,flip=False,photo=True,facing="script")
            for i,rid in enumerate(sorted(cast))]
    layers[1]["facing"]="counter"
    stage=json.dumps(dict(background=False,layers=layers))
    choice=dict(mode="existing",ref=upload(client),stage=stage)
    bad=save(client,application,draft,changes={key:dict(choice,stage=stage.replace("counter","extra prompt"))})
    assert bad.status_code==400
    saved=save(client,application,draft,changes={key:choice})
    assert saved.status_code==200, saved.json
    doc=app.handoff(saved.json)
    positions=doc["acts"][0]["blocking_en"]
    assert "facing the counter" in positions["character_1"]
    assert "facing the counter" in positions["character_2"]
    assert "facing both customers" in positions["character_3"]
    prompt=" ".join(compile_application(doc).plan["shots"][0]["prompt"])
    assert prompt.count("facing the counter")>=2
    assert saved.json["script"]==draft["script"]
    edited=saved.json
    edited["acts"][0]["blocking_en"]={"character_1":"on the right, facing the door"}
    actual=app.handoff(edited)["acts"][0]["blocking_en"]["character_1"]
    assert actual=="on the left, at 24 percent of frame width from the left, facing the door"


def test_layout_candidate_can_restore_original_and_poll_after_change(client,application,tela_images,monkeypatch):
    from PIL import Image
    calls=[]
    monkeypatch.setattr(comfy,"submit",lambda graph:calls.append(graph) or {"prompt_id":"abc"})
    output=config.COMFYUI_ROOT/"output"
    output.mkdir(parents=True,exist_ok=True)
    Image.new("RGB",(32,32),"red").save(output/"test.png")
    monkeypatch.setattr(comfy,"history",lambda _:{"outputs":{"2":{"images":[{"type":"output","filename":"test.png"}]}}})
    ref,key=upload(client),"composition:bakery"
    actor="portrait:character_1"
    initial=client.get(application).get_json()
    d=save(client,application,initial,changes={key:dict(mode="existing",ref=ref)}).get_json()
    c=dict(mode="interactive",placement_character_1="画面左边，身高相近")
    d=save(client,application,d,action="generate",slot_id=key,changes={key:c}).get_json()
    assert "画面左边，身高相近" in calls[0]["1"]["inputs"]["prompt"]
    assert d["choices"][key]["previous_layout"]["ref"]==ref
    d=save(client,application,d,action="poll",changes={actor:dict(mode="text",description_en="a kitten")}).get_json()
    assert d["choices"][key]["ref"]!=ref and key in d["layout_changes"]
    record=client.get(application).json["choices"][key]["generation"]
    for k in ("seed","prompt","width","height","checkpoint"):
        assert record[k]==calls[0]["1"]["inputs"][k]
    d=save(client,application,d,action="restore_layout",slot_id=key).get_json()
    assert d["choices"][key]["ref"]==ref and key in d["layout_changes"]


def test_layout_opening_roster_and_expansion(pie):
    d = app.describe(pie["script"])
    acts = d["acts"]
    first, middle, last = acts[0],acts[2],acts[4]
    # C arrives during the first visit. A leaves and returns in the last visit.
    a,c = "character_1","character_3"
    d["script"]["shots"][0]["events"][0].update(type="enter",character=c)
    for e,t in zip(d["script"]["shots"][4]["events"], ["exit","enter"]):
        e.update(type=t,character=a)
    d["slots"]=app.requirements(d["script"],d["scenes"],acts)
    groups = [s for s in d["slots"] if s["kind"]=="composition" and s.get("scene_id")=="bakery"]
    assert [s["acts"] for s in groups]==[[1],[3,5]]
    assert c not in groups[0]["opening"] and a in groups[1]["opening"]
    assert "portrait:"+c not in groups[0]["depends_on"]
    app._fill(d,{}, {})
    rows=[s for s in app.handoff(d)["bindings"] if s["kind"]=="composition" and s.get("shot_id")]
    assert [s["shot_id"] for s in rows]==["scene_01","scene_03","scene_05"]
    assert all("scene_id" not in s for s in rows)
    last["blocking"][a]="转到右边"
    assert len([s for s in app.requirements(d["script"],d["scenes"],acts)
                if s["kind"]=="composition" and s.get("scene_id")=="bakery"])==3


def test_media_only_never_inherits_old_defaults(pie):
    from tela_production import compile_application
    pie["script"]["execution"]["voices"]["character_2"]="old voice must not leak"
    pie["script"]["execution"]["character_designs"]={"character_2":"old outfit must not leak"}
    for b in pie["bindings"]:
        if b.get("role_id")=="character_2":
            b.pop("timbre_en",None)
            b.pop("identity_en",None)
    assert "must not leak" not in "\n".join(compile_application(pie).plan["shots"][0]["prompt"])


def test_optional_translation_never_applies_model_tags(client, monkeypatch):
    from webapp.services import autodraft
    class Model:
        def invoke(self, messages, max_tokens):
            assert (autodraft.PORTRAIT_DETAILS in messages[0]["content"]) == ("小羊" in messages[-1]["content"])
            return "a lamb with a pink hat" if "小羊" in messages[-1]["content"] else "<Subject 3> extra"
    monkeypatch.setattr(autodraft, "_connector", Model)
    response = client.post("/api/application-description",json=dict(kind="portrait",description="戴粉帽子的小羊"))
    assert response.get_json()["description_en"]=="a lamb with a pink hat"
    assert client.post("/api/application-description",json=dict(kind="scene",description="柜台")).status_code==400


def test_replacement_disables_prior_identity_and_media_only_suppresses_library(client, application, monkeypatch):
    draft=client.get(application).get_json()
    key="portrait:character_1"
    choice=dict(mode="existing",ref=upload(client,"orange"),description_en="an orange cat")
    draft=save(client,application,draft,changes={key:choice}).get_json()
    draft=save(client,application,draft,changes={key:dict(mode="existing",ref=upload(client,"blue"))}).get_json()
    current=next(b for b in draft["bindings"] if b["slot_id"]==key)
    assert current["unverified"] and "identity_en" not in current
    assert draft["choices"][key]["description_en"]=="an orange cat"
    monkeypatch.setattr(library,"get_asset_meta",lambda *args:dict(description="A red fox",voice="deep",image_count=1,audio_count=1))
    item=app._binding(dict(kind="portrait",role_id="a",slot_id="a"),dict(mode="existing",name="fox",media_only="yes"))
    assert not {"identity_en","timbre_en","description"}.intersection(item)


def test_grouped_layout_yields_distinct_refs_and_local_override_wins(client,application,pie):
    from tela_production import compile_application
    draft=app.describe(pie["script"])
    draft["acts"][2]["blocking"]["character_1"]="柜台前"
    draft["slots"]=app.requirements(draft["script"],draft["scenes"],draft["acts"])
    groups=[s for s in draft["slots"] if s.get("scene_id")=="bakery" and s["kind"]=="composition"]
    assert [s["acts"] for s in groups]==[[1,5],[3]]
    choices={s["slot_id"]:dict(mode="existing",ref=upload(client,color)) for s,color in zip(groups,["red","blue"])}
    app._fill(draft,choices,{})
    def pictures():
        p=compile_application(app.handoff(draft))
        return [s["references"]["pictures"] for s in p.plan["shots"]]
    one,two,three,four,five=pictures()
    assert one and three and one==five and one!=three and not two and not four
    local=next(s for s in app._overrides(draft) if s["slot_id"]=="layout:scene_05")
    draft["slots"].append(local)
    choices[local["slot_id"]]={"mode":"h3"}
    app._fill(draft,choices,{})
    assert pictures()==[one,two,three,four,[]]


def test_text_only_description_reaches_composition_without_a_picture(client,application,tela_images):
    from webapp.services import application_media
    d=client.get(application).get_json()
    d=save(client,application,d,changes={"portrait:character_1":dict(mode="text",description_en="a blue fox")}).get_json()
    slot=next(s for s in d["slots"] if s["slot_id"]=="composition:bakery")
    graph,_=application_media._prepare(slot,d,{}, {b["slot_id"]:b for b in d["bindings"]})
    assert "a blue fox" in graph["1"]["inputs"]["prompt"] and len(graph)==2
    assert slot["opening"]["character_3"]=="behind the counter on the right"


@pytest.mark.parametrize("image", [None, "data:image/png;base64,AA=="])
def test_portrait_draft_uses_positive_wearer_relative_details(monkeypatch, image):
    from webapp.services import autodraft
    monkeypatch.setattr(autodraft, "_connector", object)
    def invoke(connector, system, user, data, max_tokens):
        assert data == image
        assert "in positive terms" in system and "character's own left or right" in system
        assert "leave it unspecified" in system and "bare cat fur only" not in system
        assert "front view" in system and "back view" in system and "is one item" in system
        if image:
            assert "each one-sided accessory its own short sentence" in system
        assert ("characters TOTAL" if image else "up to 420 characters") in system
        return "A kitten with a pearl bracelet on her own left forepaw."
    monkeypatch.setattr(autodraft, "_invoke", invoke)
    result = autodraft.asset_fields("character", "Kitten", current={"voice":"high"}, image_data_url=image)
    assert result["drafted"] == ["description"] and "left forepaw" in result["description"]
    assert result["identity_en"] == "a kitten with a pearl bracelet on her own left forepaw"


def test_portrait_supplies_layout_identity_but_video_keeps_card(client, application, tela_images):
    from webapp.services import application_media, shot_visuals
    from tela_production import compile_application
    card="a calico kitten wearing white pearls on her own left forepaw"
    photo=shot_visuals.image_path(upload(client,"red")).read_bytes()
    library.save_character("kitten","小猫戴珍珠。","soft",image_raw=photo,identity_en=card)
    library.save_character("kitten",voice="bright")
    assert library.get_character("kitten")["identity_en"]==card
    url="/api/assets/character"
    for invalid in ("<Subject 2> wears a hat","a"*421,"A kitten. Camera zooms in."):
        assert client.post(url,data=dict(name="kitten",identity_en=invalid)).status_code==400
    d=client.get(application).get_json()
    key="portrait:character_1"
    d=save(client,application,d,changes={key:dict(mode="existing",name="kitten")},action="confirm").get_json()
    layout=next(s for s in d["slots"] if s["slot_id"]=="composition:bakery")
    graph,_=application_media._prepare(layout,d,{}, {b["slot_id"]:b for b in d["bindings"]})
    prompt = graph["1"]["inputs"]["prompt"]
    assert card not in prompt and "kitten" not in prompt and "服装款式" not in prompt
    assert "<Picture 1> 是"+d["script"]["roles"][0]["name"] in prompt
    shots=compile_application(client.get(application+"?confirmed=1").get_json()).plan["shots"]
    assert len(shots)==5 and all(card in "\n".join(s["prompt"]) for s in shots)
    library.save_character("kitten",image_raw=shot_visuals.image_path(upload(client,"blue")).read_bytes())
    def current():
        return next(b for b in client.get(application).get_json()["bindings"] if b["slot_id"]==key)
    assert current()["unverified"] and "identity_en" not in current()
    library.save_character("kitten",description="改过的长描述",identity_en=card)
    assert current()["unverified"] and "identity_en" not in current()
    library.save_character("kitten",confirm_description=True)
    assert current()["identity_en"]==card


@pytest.mark.parametrize("edit", [False, True])
def test_composition_picture_positions_and_text_only_cast(client, application, tela_images, pie, edit):
    from webapp.services import application_media
    draft = app.describe(pie["script"])
    scene, portrait, base = [upload(client,c) for c in ("blue","red","green")]
    app._fill(draft, {
        "scene:bakery": app._change({},dict(mode="existing",ref=scene)),
        "portrait:character_1": app._change({},dict(mode="existing",ref=portrait,description_en="a white kitten")),
        "portrait:character_2": app._change({},dict(mode="text",description_en="a striped lamb")),
    }, {})
    layout = next(s for s in draft["slots"] if s["slot_id"]=="composition:bakery")
    choice = dict(placement_character_1="画面正中朝右",prompt="保留暖色吊灯")
    if edit:
        choice["base_ref"] = base
    graph,_ = application_media._prepare(layout,draft,choice,{b["slot_id"]:b for b in draft["bindings"]})
    prompt = graph["1"]["inputs"]["prompt"]
    title = f"<Picture {3 if edit else 2}> 是"+draft["script"]["roles"][0]["name"]
    assert title in prompt and "画面正中朝右" in prompt.split(title)[1].split("<Picture")[0]
    assert prompt.count("画面正中朝右")==1 and "保留暖色吊灯" in prompt
    assert "a white kitten" not in prompt and "a striped lamb" in prompt
    assert "构图与站位" not in prompt and prompt.count("3位角色各出现一次")==1
    if edit:
        assert prompt.startswith("<Picture 1> 是构图底图") and prompt.endswith("保留暖色吊灯。")
    else:
        assert prompt.startswith("<Picture 1> 是场地布景")
        assert prompt.index("保留暖色吊灯") < prompt.index(title)
    assert [n["inputs"]["image"] for n in graph.values() if n["class_type"]=="LoadImage"] == (
        ([base] if edit else []) + [scene,portrait])


def test_custom_scene_has_lighting_but_no_slot_label(client, application, pie):
    from webapp.services import application_media as media
    d=app.describe(pie["script"])
    d["script"].update(light="custom", light_text="窗外夕阳")
    slot=next(s for s in d["slots"] if s["slot_id"]=="scene:bakery")
    folder = config.SETTINGS_FILE.parent/"asset_presets"
    folder.mkdir()
    spec={"graph":{"1":{"inputs":{"text":""}}},"prompt":["1","text"],"output":"1"}
    (folder/"scene.json").write_text(json.dumps(spec))
    graph,_=media._prepare(slot, d, {}, {})
    text=graph["1"]["inputs"]["text"]
    assert "窗外夕阳" in text and slot["label"] not in text


@pytest.mark.parametrize("z_image", [False, True])
def test_repeat_seed_uses_saved_job_not_client_graph(client, application, tela_images, monkeypatch, z_image):
    from PIL import Image
    if z_image:
        from webapp.services import workflow_config, application_presets
        template=json.loads(workflow_config.Z_IMAGE_GRAPH.read_text("utf8"))
        for node in template.values():
            tela_images.setdefault(node["class_type"], {})
        for _, node, field, _ in workflow_config.Z_FIELDS:
            n = template[node]
            tela_images[n["class_type"]]["input"]={"required":{field:[[n["inputs"][field]]]}}
        res=client.post("/api/workflows",json={"flow":"image","backend":"z_image_turbo","models":{}})
        assert res.status_code==200 and not res.json["flows"]["image"]["issue"]
        assert application_presets.defaults("composition", ["演员"])["graph"]["1"]["class_type"]=="MieTelaImage"
    output=config.COMFYUI_ROOT/"output"
    output.mkdir(parents=True,exist_ok=True)
    Image.new("RGB",(32,32),"green").save(output/"test.png")
    calls=[]
    monkeypatch.setattr(comfy,"submit",lambda graph:calls.append(graph) or {"prompt_id":"abc"})
    node_id = "9" if z_image else "2"
    monkeypatch.setattr(comfy,"history",lambda _:{"outputs":{node_id:{"images":[{"type":"output","filename":"test.png"}]}}})
    key="scene:bakery"
    d=client.get(application).json
    d=save(client,application,d,changes={key:dict(mode="interactive")},action="generate",slot_id=key).json
    d=save(client,application,d,action="poll").json
    again=save(client,application,d,action="repeat_seed",slot_id=key,seed=0)
    assert again.status_code==200 and len(calls)==2 and calls[0]==calls[1]
    if z_image:
        record = d["choices"][key]["generation"]
        assert record["backend"] == "z_image_turbo" and record["prompt"] == calls[0]["6"]["inputs"]["text"]
        assert 900000 < record["width"]*record["height"] < 1200000
        assert record["width"] > record["height"]


def test_default_scene_uses_one_furnished_view_without_bilingual_slot_labels(client, application, tela_images, pie):
    from webapp.services import application_media as media
    d = app.describe(pie["script"])
    slot = next(s for s in d["slots"] if s["slot_id"]=="scene:bakery")
    scene = next(s for s in d["scenes"] if s["id"]=="bakery")
    scene.update(name="室内点餐柜台前", description="Indoor ordering counter")
    slot["label"] = scene["name"]+" · 环境"
    d["script"]["look"] = ""

    def prompt(**options):
        graph,_ = media._prepare(slot, d, options, {})
        return graph["1"]["inputs"]["prompt"]

    p = prompt(prompt="3D卡通风格")
    assert p.startswith("3D卡通风格")
    assert p.count(scene["name"]) == 1 and slot["label"] not in p
    assert "Indoor ordering counter" not in p and "全部空置" not in p
    assert "无人" in p and "陈设" in p and "材质" in p and "留出" in p
    assert "红豆派" not in p and "Character" not in p
    scene.update(name="排练室", description="A worn oak floor with tall north windows.")
    d["script"]["look"] = "水彩动画"
    rich = prompt()
    assert rich.count(scene["description"]) == 1 and "水彩动画" in rich
    base = upload(client, "blue")
    edit = prompt(base_ref=base, prompt="换成蓝色窗帘")
    assert "<Picture 1>" in edit and "换成蓝色窗帘" in edit
    assert "全部空置" not in edit and "平视广角" not in edit
    scene.update(name="海底", description="Underwater", kind="fantasy")
    ocean = prompt(prompt="顶拍特写，深海冷光")
    assert "顶拍特写" in ocean and "平视" not in ocean and "全景" not in ocean
    assert "地面" not in ocean and "通道" not in ocean


def test_scene_design_uses_only_selected_scene_and_never_starts_generation(client, application, monkeypatch):
    from webapp.services import autodraft
    d = client.get(application).get_json()
    context = []

    class Model:
        def invoke(self, messages, **kwargs):
            context.append(json.loads(messages[-1]["content"]))
            return "暖色木柜边缘嵌着玻璃展柜，里面的点心在灯下泛着光。"

    monkeypatch.setattr(autodraft, "_connector", Model)
    monkeypatch.setattr(comfy, "submit", lambda *_: pytest.fail("design may not queue an image"))
    new = dict(action="scene_design", slot_id="scene:bakery", prompt="3D卡通风格")
    result = save(client, application, d, **new)
    assert result.status_code == 200, result.json
    assert "玻璃展柜" in result.json["description"]
    assert len(context) == 1 and "3D卡通风格" in str(context[0])
    assert "红豆派" in str(context[0])
    assert all(s["name"] not in str(context[0]) for s in d["scenes"] if s["id"]!="bakery")
    assert client.get(application).json["revision"] == d["revision"]


def test_counter_cast_combines_environment_and_three_portraits_with_edit_models(client, application, tela_images, pie):
    from webapp.services import application_media
    node = tela_images["MieTelaImage"]["input"]
    node["required"]["checkpoint"][1]["options"].extend(["draw.safetensors","edit.safetensors"])
    node["optional"]["video_vae"] = [["auto","ref.safetensors"]]
    for flow, choices in [("image",dict(checkpoint="draw.safetensors")),
                          ("edit",dict(checkpoint="edit.safetensors", video_vae="ref.safetensors"))]:
        result = client.post("/api/workflows",json=dict(flow=flow, backend="tela_h3_image", models=choices))
        assert result.status_code == 200
    draft = app.describe(pie["script"])
    keys = ["scene:bakery"] + ["portrait:character_"+str(i) for i in (1,2,3)]
    refs = [upload(client,c) for c in ("blue","red","green","pink")]
    app._fill(draft,{k:app._change({},dict(mode="existing",ref=v)) for k,v in zip(keys,refs)}, {})
    slots = {s["slot_id"]:s for s in draft["slots"]}
    bindings = {b["slot_id"]:b for b in draft["bindings"]}
    scene,_ = application_media._prepare(slots["scene:bakery"],draft,{},bindings)
    layout,_ = application_media._prepare(slots["composition:bakery"],draft,{},bindings)
    assert scene["1"]["inputs"]["checkpoint"] == "draw.safetensors"
    assert layout["1"]["inputs"]["checkpoint"] == "edit.safetensors"
    assert layout["1"]["inputs"]["video_vae"] == "ref.safetensors"
    prompt = layout["1"]["inputs"]["prompt"]
    assert "每张角色图只取一个形象" in prompt and "不复制参考图中的文字" in prompt
    assert [v["inputs"]["image"] for v in layout.values() if v["class_type"]=="LoadImage"] == refs


def test_composition_uses_actual_opening_cast_and_scene_camera(client, application, tela_images, pie):
    from webapp.services import application_media
    d = app.describe(pie["script"])
    slot = next(s for s in d["slots"] if s["slot_id"]=="composition:bakery")
    act = d["acts"][0]
    scene = next(s for s in d["scenes"] if s["id"]==act["scene_id"])
    scene.update(name="早餐摊", description="Fixed high-angle oblique CCTV wide shot.")
    d["script"]["camera"].update(framing="medium_shot", perspective="observer")
    d["script"]["roles"][0]["name"]="摊主"
    act["blocking"]={"character_1":"摊内炉边，面向左侧"}
    app._fill(d,{"portrait:character_1":dict(mode="existing",ref=upload(client))},{})
    items = {b["slot_id"]:b for b in d["bindings"]}
    def prompt(**kw):
        g,_ = application_media._prepare(slot,d,kw,items)
        return g["1"]["inputs"]["prompt"]
    slot["opening"]={"character_1":""}
    p = prompt()
    assert "CCTV wide shot." in p and "平视" not in p and "中景" not in p and ".。" not in p
    assert "<Picture 1> 是摊主，摊内炉边" in p and "单独入镜" in p and "柜台" not in p
    scene["description"]="清晨的街口"
    assert "平视中景" in prompt()
    assert "平视" not in prompt(prompt="顶拍全景") and "中景" not in prompt(prompt="顶拍全景")
    slot["opening"]={}
    p = prompt()
    assert "空景" in p and "摊主" not in p and "<Picture" not in p


def test_portrait_side_advice_and_layout_prompt(client, application, tela_images):
    from webapp.services import application_media, production_review
    draft = client.get(application).get_json()
    for side in ("one", "her own left", "her own right"):
        description = f"a calico kitten with bows on both ears, and a white pearl bracelet on {side} forepaw"
        choice = dict(mode="text", description_en=description)
        draft = save(client, application, draft, changes={"portrait:character_1":choice}).get_json()
        notes = production_review.application_notes(draft)
        assert any("单侧配饰" in note for note in notes) == (side == "one")
        slot = next(s for s in draft["slots"] if s["slot_id"]=="composition:bakery")
        graph, _ = application_media._prepare(slot, draft, {}, {b["slot_id"]:b for b in draft["bindings"]})
        assert description in graph["1"]["inputs"]["prompt"]


def test_scheme_conflicts_stale_and_explicit_skip(client, application):
    url = application
    first = client.get(url).get_json()
    assert client.get(url+"?confirmed=1").status_code == 409
    ref = upload(client)
    second = save(client, url, first, changes={"composition:bakery":dict(mode="existing", ref=ref)},
                  action="confirm").get_json()
    assert second["confirmed"]
    assert save(client, url, first).status_code == 409
    assert client.get(url+"?confirmed=1").get_json()["bindings"] == second["bindings"]
    assert client.get(url+"?title=other").get_json()["choices"] == {}
    third = save(client, url, second, changes={"portrait:character_1":dict(mode="existing", ref=upload(client,"red"))}).get_json()
    assert any(i["status"] == "stale" for i in third["bindings"])
    assert third["dependency_changes"]["composition:bakery"] == [
        next(s["label"] for s in third["slots"] if s["slot_id"]=="portrait:character_1")]
    assert save(client, url, third, action="confirm").status_code == 400
    fourth = save(client, url, third, changes={"composition:bakery":dict(mode="h3", ref=ref)},
                  action="confirm").get_json()
    assert fourth["choices"]["composition:bakery"] == {"mode":"h3"}
    assert all("source" not in b for b in fourth["bindings"] if b["status"] == "skipped")


def test_inspect_before_confirm_and_fifth_act_only(client, application):
    from webapp.services import application_media
    import io
    import wave
    def voice(value):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as stream:
            stream.setparams((1,2,16000,0,"NONE",""))
            stream.writeframes(bytes([value,0])*1600)
        return dict(mode="existing", ref=application_media.import_audio(buf.getvalue()))
    original = client.get(application).get_json()
    global_choices = {"portrait:character_1":dict(mode="existing",ref=upload(client,"orange")),
                      "composition:bakery":dict(mode="existing",ref=upload(client)),
                      "voice:character_1":voice(1)}
    voice_only = save(client, application, original, action="inspect",
                      changes={"voice:character_1":global_choices["voice:character_1"]})
    assert "第 2 幕" in voice_only.get_json()["error"]
    for action, drift in [("inspect","dynamic"),("confirm","dynamic_anchor")]:
        conflict = save(client, application, original, action=action, changes=global_choices,
                        cuts={"act_02":{"transition":"audio_video","drift_control":drift}})
        assert conflict.status_code == 400
        assert "第 2 幕" in conflict.get_json()["error"] and "色调与纹理校正" in conflict.get_json()["error"]
    local_skip = global_choices | {"voice:character_1:scene_02":{"mode":"h3"}}
    allowed = save(client, application, original, action="inspect", changes=local_skip,
                   cuts={"act_02":{"transition":"audio_video","drift_control":"dynamic"}})
    assert not allowed.get_json()["audit"][1]["references"]["voices"]
    baseline = save(client, application, original, action="inspect", changes=global_choices).get_json()
    assert client.get(application).get_json()["choices"] == {}
    assert client.get(application+"?confirmed=1").status_code == 409
    target = {"layout:scene_05":dict(mode="existing",ref=upload(client,"red")),
              "voice:character_1:scene_05":voice(2)}
    changes = global_choices | target
    amended = save(client, application, original, action="inspect", changes=changes).get_json()
    assert amended["audit"][:4] == baseline["audit"][:4]
    for kind in ("pictures","voices"):
        before, after = (v["audit"][4]["references"][kind] for v in (baseline,amended))
        assert before and after and before != after
    changes.update({k+":scene_05":dict(mode="existing",ref=upload(client,color))
                    for k,color in (("first_frame","green"),("last_frame","blue"))})
    final = save(client, application, original, action="confirm", changes=changes).get_json()
    locks = final["audit"][4].pop("frame_locks")
    assert set(locks) == {"first_frame","last_frame"}
    assert final["audit"] == amended["audit"]
    assert final["confirmed"]
    revert = {k:dict(mode="inherit") for k in target}
    stale = save(client, application, final, action="inspect",changes=revert).get_json()
    assert "依赖已变化" in stale["error"]
    revert.update({k+":scene_05":dict(mode="h3") for k in locks})
    reset = save(client, application, final, action="inspect",changes=revert).get_json()
    assert reset["audit"] == baseline["audit"]


def test_render_requires_confirmed_revision_and_matching_inputs(client, application, monkeypatch):
    submitted = []
    monkeypatch.setattr(comfy, "submit", lambda *args, **kwargs: submitted.append(args))
    first = client.get(application).get_json()
    def render(draft):
        return client.post(application+"/render",
                           json={k:draft[k] for k in ("revision","board_hash","input_hash")})
    assert render(first).status_code == 409
    confirmed = save(client,application,first,action="confirm").get_json()
    assert render(dict(confirmed,input_hash="outdated")).status_code == 409
    assert render(first).status_code == 409
    monkeypatch.setattr(comfy, "object_info", lambda: {})
    assert "未连接" in render(confirmed).get_json()["error"]
    assert not submitted


def test_single_submit_graph_preserves_plan_and_checks_runtime(client, application, monkeypatch):
    from webapp.services import application_render
    first = client.get(application).get_json()
    final = save(client, application, first, action="confirm",
                 changes={"first_frame:scene_01":dict(mode="existing",ref=upload(client))}).get_json()
    document = app.handoff(final)
    monkeypatch.setattr(application_render, "validate_for_segments", lambda plan, info: None)
    info = {"EmptyMiniMaxH3LatentAV":{}}
    for stage in ("first","second"):
        graph = json.loads((config.REPO_ROOT/"examples"/f"tela_segment_{stage}.api.json").read_text("utf8"))
        info.update({node["class_type"]:{"input":{"optional":{}}} for node in graph.values()})
    with pytest.raises(ValueError, match="重启 ComfyUI"):
        application_render.graph_for(document,"demo",info)
    info["MieH3SegmentFirstPass"]["input"]["optional"]["use_frame_locks"] = ["BOOLEAN"]
    with pytest.raises(ValueError, match="同源"):
        application_render.graph_for(document,"demo",info)
    info["MieH3SegmentFirstPass"]["input"]["optional"]["require_origin"] = ["BOOLEAN"]
    info["MieH3TelaScriptApplication"]["description"] = "h3_origin_v1 media_hash_v1"
    graph = application_render.graph_for(document,"demo",info)
    assert graph["50"]["inputs"]["use_frame_locks"] is True
    assert json.loads(graph["42"]["inputs"]["application_json"]) == document
    assert graph["91"]["inputs"]["filename_prefix"] == "h3_chains/demo/final/preview"
    assert sum(n["class_type"]=="MieH3SegmentFirstPass" for n in graph.values()) == 1
    assert all(v[0] in graph for n in graph.values() for v in n["inputs"].values() if isinstance(v,list))
    assert "continuation_model" not in graph["50"]["inputs"] and "7" not in graph
    info["MiniMaxH3LatentUpscaleWithModel"] = {}
    full = application_render.graph_for(document,"demo",info,quality="standard")
    assert full["60"]["inputs"]["take_id"] == ["53",0]
    assert full["52"]["inputs"]["take_id"] == ["63",0]
    assert full["63"]["inputs"]["batch"] == ["60",0]
    assert all(v[0] in full for n in full.values() for v in n["inputs"].values() if isinstance(v,list))


def test_configured_video_models_apply_only_to_active_passes(client, application, monkeypatch):
    from webapp.services import application_render as render, workflow_config
    document = app.handoff(save(client,application,client.get(application).json,action="confirm").json)
    monkeypatch.setattr(render, "validate_for_segments", lambda *args: None)
    info = {"EmptyMiniMaxH3LatentAV":{}, "MiniMaxH3LatentUpscaleWithModel":{}}
    templates = {}
    for stage in ("first","second"):
        part = json.loads((config.REPO_ROOT/"examples"/f"tela_segment_{stage}.api.json").read_text("utf8"))
        templates.update(part)
        info.update({n["class_type"]:{"input":{"optional":{}, "required":{}}} for n in part.values()})
    info["MieH3SegmentFirstPass"]["input"]["optional"]["require_origin"] = ["BOOLEAN"]
    info["MieH3TelaScriptApplication"]["description"] = "h3_origin_v1 media_hash_v1"
    info["MieH3SegmentSecondPass"]["input"]["optional"]["expected_plan_sha256"] = ["STRING"]
    choices = {}
    for key, node, field, _ in workflow_config.VIDEO_FIELDS:
        required = info[templates[node]["class_type"]]["input"]["required"]
        choices[key] = key+".safetensors"
        required.setdefault(field, [[]])[0].append(choices[key])
    monkeypatch.setattr(comfy,"object_info",lambda:info)
    assert client.post("/api/workflows",json=dict(flow="video",backend="tela_h3",models=choices)).status_code == 200
    preview = render.graph_for(document,"demo",info)
    both = render.graph_for(document,"demo",info,quality="standard")
    refine = render.graph_for(document,"demo",info,quality="standard",take_id="a"*64)
    for key, node, field, _ in workflow_config.VIDEO_FIELDS:
        for graph in (preview,both,refine):
            if node in graph:
                assert graph[node]["inputs"][field] == choices[key]
    assert preview["50"]["inputs"]["plan_json"] == both["50"]["inputs"]["plan_json"]
    info["MieTelaH3Models"]["input"]["required"]["checkpoint"][0].remove(choices["second_checkpoint"])
    assert render.graph_for(document,"demo",info) == preview
    with pytest.raises(ValueError, match="二采主模型"):
        render.graph_for(document,"demo",info,quality="standard")


def test_return_from_insert_compiles_source_and_preserves_story(client,application,monkeypatch):
    from tela_production import compile_application
    from webapp.services import application_render as render
    before=client.get(application).json
    link=dict(transition="video_only",continue_from="act_01",context_length=22)
    for bad in [dict(link,continue_from="act_04"),dict(link,continue_from="act_03"),
                dict(link,transition="audio_only"),dict(link,transition="hard_cut")]:
        assert save(client,application,before,cuts={"act_03":bad},action="confirm").status_code==400
    cuts={"act_03":link,"act_04":dict(link,continue_from="act_02"),
          "act_05":dict(link,transition="audio_video",continue_from="act_03",context_length=39)}
    ok=save(client,application,before,cuts=cuts,action="confirm")
    assert ok.status_code==200,ok.json
    current=client.get(application).json
    assert current["confirmed"] and current["cuts"]==cuts and current["script"]==before["script"]
    doc=app.handoff(current)
    result=compile_application(doc)
    shots=result.plan["shots"]
    assert "Opening position:" in str(shots[0]["prompt"])
    assert "Opening position:" not in str(shots[2]["prompt"])
    from copy import deepcopy
    # Adjacent video continuation must inherit the fantasy cast, not the returning cast.
    adjacent = deepcopy(doc)
    adjacent["acts"][2].pop("continue_from")
    implicit_prompt = compile_application(adjacent).plan["shots"][2]["prompt"]
    adjacent["acts"][2]["continue_from"] = "act_02"
    assert implicit_prompt == compile_application(adjacent).plan["shots"][2]["prompt"]
    assert "Opening position:" in str(implicit_prompt)
    explicit = deepcopy(doc)
    explicit["acts"][2]["position_overrides"] = ["character_1"]
    assert str(compile_application(explicit).plan["shots"][2]["prompt"]).count("Opening position:") == 1
    audio = deepcopy(doc)
    audio["acts"][2].pop("continue_from")
    audio["acts"][2].update(transition="audio_only")
    assert "Opening position:" in str(compile_application(audio).plan["shots"][2]["prompt"])
    assert [s.get("continue_from") for s in shots]==[None,None,*[s["id"] for s in shots[:3]]]
    assert [s["audio_context_length"] for s in shots]==[0,0,0,0,39]
    assert [a.get("continue_from") for a in result.audit]==[None,None,"act_01","act_02","act_03"]
    monkeypatch.setattr(render,"validate_for_segments",lambda *_:None)
    info={"EmptyMiniMaxH3LatentAV":{},"MiniMaxH3LatentUpscaleWithModel":{}}
    for stage in ("first","second"):
        graph=json.loads((config.REPO_ROOT/"examples"/f"tela_segment_{stage}.api.json").read_text("utf8"))
        info.update({node["class_type"]:{} for node in graph.values()})
    for options in ({},{"quality":"standard","take_id":"a"*64}):
        with pytest.raises(ValueError,match="跨幕续接"):
            render.graph_for(doc,"return",info,**options)


def test_confirm_cuts_and_retake_persist_and_reject_invalid_history(client,application):
    before=client.get(application).get_json()
    for bad in ({"act_01":{"transition":"audio_only"}},{"act_02":{"transition":"audio_video","context_length":33}},
                {"act_02":{"transition":"audio_only","drift_control":"anchor"}},
                {"act_02":{"transition":"audio_video","context_length":192}}):
        assert save(client,application,before,cuts=bad,action="confirm").status_code==400
    seeds={"act_02":761}
    cuts={"act_02":{"transition":"audio_only"},"act_03":{"transition":"audio_video","drift_control":"anchor"},
          "act_04":{"transition":"video_only","context_length":39}}
    after=save(client,application,before,cuts=cuts,seeds=seeds,action="confirm").get_json()
    assert [a.get("overlap") for a in after["audit"]]==[None,39,39,39,None]
    current=client.get(application).get_json()
    assert current["confirmed"] and current["cuts"]==cuts and current["seeds"]==seeds
    assert current["acts"][1]["seed"]==761
    assert current["script"]==before["script"]


@pytest.mark.parametrize("visual", [False, True])
def test_refine_only_after_job_reload_and_reject_changed_plan(client, application, monkeypatch, visual):
    from webapp.services import application_render as ar, runner
    base=client.get(application).get_json()
    cuts = {"act_02":{"transition":"video_only"}} if visual else {}
    state=save(client,application,base,action="confirm",cuts=cuts).get_json()
    body={k:state[k] for k in ("revision","board_hash","input_hash")}
    preview=dict(job_id="preview",script="pie",status="running",params=dict(backend="segment-v1",quality="preview",
                 plan_sha256=state["preflight"]["plan_sha256"],
                 application_title="方案 1", application_revision=state["revision"],input_hash=state["input_hash"]))
    monkeypatch.setattr(comfy,"history",lambda _:{"outputs":{"53":{"text":["a"*64]}}})
    runner._apply_status(preview)
    slim=runner._slim(preview)
    assert slim["params"]["first_take"]=="a"*64 and "texts" not in slim
    monkeypatch.setattr(runner,"find_record",lambda _:slim)
    monkeypatch.setattr(ar,"validate_for_segments",lambda *_:None)
    second=json.loads((config.REPO_ROOT/"examples/tela_segment_second.api.json").read_text("utf8"))
    info={node["class_type"]:{} for node in second.values()}
    info["MieH3SegmentSecondPass"]={"input":{"optional":{"expected_plan_sha256":["STRING"]}}}
    info["MiniMaxH3LatentUpscaleWithModel"]={}
    monkeypatch.setattr(comfy,"object_info",lambda:info)
    submitted=[]
    def submit(g,**kwargs):
        submitted.append(g)
        return dict(prompt_id="refine")
    monkeypatch.setattr(comfy,"submit",submit)
    monkeypatch.setattr(ar.progress,"register",lambda *args,**kwargs:None)
    monkeypatch.setattr(runner,"_jobs",{})
    request=dict(body,quality="standard",preview_job="preview")
    response=client.post(application+"/render",json=request)
    assert response.status_code==200, response.get_json()
    assert submitted[0]["50"]["inputs"]["take_id"]=="a"*64
    assert submitted[0]["50"]["inputs"]["expected_plan_sha256"]==state["preflight"]["plan_sha256"]
    assert not any(n["class_type"]=="MieH3SegmentFirstPass" for n in submitted[0].values())
    slim["params"]["input_hash"]="stale"
    assert client.post(application+"/render",json=request).status_code==409
    assert len(submitted)==1


@pytest.fixture
def tela_images(monkeypatch):
    from webapp.services import application_presets
    inputs = json.loads(application_presets._IMAGE_GRAPH.read_text("utf8"))["1"]["inputs"]
    required = {k:["COMBO", {"options":[inputs[k]]}] for k in ("checkpoint","text_encoder","image_vae")}
    refs = ["COMFY_AUTOGROW_V3", {"template":{"prefix":"ref_image_","max":9}}]
    info = {"MieTelaImage":{"input":{"required":required,"optional":{"reference_images":refs}}},
            "LoadImage":{}, "SaveImage":{}}
    monkeypatch.setattr(comfy,"object_info",lambda:info)
    return info


@pytest.mark.parametrize("layout_selected",[True,False])
def test_endpoint_cast_uses_only_needed_references(client,application,tela_images,pie,layout_selected):
    from webapp.services import application_media
    d=app.describe(pie["script"])
    events=d["script"]["shots"][0]["events"]
    events[0].update(type="enter",character="character_3")
    events[-1].update(type="exit",character="character_2")
    d["slots"]=app.requirements(d["script"],d["scenes"],d["acts"])
    layout=next(s for s in d["slots"] if s["kind"]=="composition" and 1 in s["acts"])
    refs=[upload(client,c) for c in ("orange","red","blue","white")]
    names=["a kitten with a pearl bracelet","a small lamb","an elderly cat with spectacles"]
    choices={"portrait:character_"+str(i+1):app._change({},dict(mode="existing",ref=refs[i],description_en=name))
             for i,name in enumerate(names)}
    if layout_selected:
        choices[layout["slot_id"]]=dict(mode="existing",ref=refs[3])
    app._fill(d,choices,{})
    items={b["slot_id"]:b for b in d["bindings"]}
    for kind in ("first_frame","last_frame"):
        slot=next(s for s in d["slots"] if s["kind"]==kind)
        graph,_=application_media._prepare(slot,d,{},items)
        prompt=graph["1"]["inputs"]["prompt"]
        assert names[0] in prompt
        assert (names[1] in prompt)==(kind=="first_frame")
        assert (names[2] in prompt)==(kind=="last_frame")
        assert ("portrait:character_3" in slot["depends_on"])==(kind=="last_frame")
        expected=([refs[3]]+([refs[2]] if kind=="last_frame" else []) if layout_selected
                  else [refs[0],refs[1 if kind=="first_frame" else 2]])
        assert [n["inputs"]["image"] for n in graph.values() if n["class_type"]=="LoadImage"]==expected


def test_default_identity_text_figure_and_media_suppression(client,application,tela_images,pie):
    from webapp.services import application_media
    from tela_production import compile_application
    role="character_1"
    d=app.describe(pie["script"])
    default="a young woman in a green coat"
    d["script"]["execution"].setdefault("character_designs",{})[role]=default
    d["script"].setdefault("character_designs",{})[role]="穿绿色外套的年轻女子"
    ref=upload(client,"green")
    layout=next(s for s in d["slots"] if s["kind"]=="composition" and 1 in s["acts"])
    first=next(s for s in d["slots"] if s["kind"]=="first_frame")
    for actor,fig,expected,source in [
            (dict(mode="h3"),{},default,"script"),
            (dict(mode="existing",ref=ref),{},"","image"),
            (dict(mode="existing",ref=ref,media_only="yes",description_en="a kitten"),{},"","media"),
            (dict(mode="h3"),dict(figure_character_1="in the middle",appearance_character_1="an old cat"),"an old cat","figure"),
            (dict(mode="h3"),dict(figure_character_1="in the middle"),"","figure"),
            (dict(mode="text",description_en="a kitten"),{},"a kitten","manual")]:
        changes={"portrait:"+role:app._change({},actor)}
        if fig:
            changes[layout["slot_id"]]=app._change({},dict(mode="existing",ref=upload(client,"white"),**fig))
        app._fill(d,changes,{})
        identity=app._identities(d)[0]
        assert (identity["identity_en"],identity["source"])==(expected,source)
        items={b["slot_id"]:b for b in d["bindings"]}
        graph,_=application_media._prepare(first if fig else layout,d,{},items)
        assert expected in graph["1"]["inputs"]["prompt"]
        plan=compile_application(app.handoff(d)).plan
        for prompt in (graph["1"]["inputs"]["prompt"]," ".join(plan["shots"][0]["prompt"])):
            assert (default in prompt)==(source=="script")
            assert expected in prompt
            if source=="media":
                assert "a kitten" not in prompt


def test_custom_tela_image_size_respects_floor():
    from webapp.services.application_media import _fill_graph
    values=dict(width=1024,height=576,text="")
    spec=dict(graph={"1":dict(class_type="MieTelaImage",inputs=values)},prompt=["1","text"],output="1")
    graph,_=_fill_graph(spec, [], "room")
    assert values["width"]*values["height"]>=2048**2


def test_tela_minimum_area_in_all_orientations():
    from webapp.services import visual_options as v
    for size in v.SIZES:
        w,h=v.image_dimensions(size)
        x,y=v.dimensions(size)
        assert w*h>=2048**2 and w%32==h%32==0
        assert abs((w/h)/(x/y)-1)<.015


def test_tela_image_graph_isolation_and_reference_order(client, tela_images):
    from webapp.services.application_presets import image
    assert client.get("/api/application-presets").get_json()["reference_limit"] == 9
    refs = image(tela_images,"composition",["店面","顾客","店员"])
    assert refs["prefix"] == "<Picture 1> 是店面。<Picture 2> 是顾客。<Picture 3> 是店员"
    graph = refs["graph"]
    assert graph["1"]["class_type"] == "MieTelaImage"
    for i,(node,field) in enumerate(refs["images"]):
        assert graph["1"]["inputs"][f"reference_images.ref_image_{i}"] == [node,0]
        assert graph[node]["class_type"]=="LoadImage" and field=="image"
    plain = image(tela_images,"portrait",[])["graph"]
    assert list(plain) == ["1","2"]
    values = plain["1"]["inputs"]
    assert values["width"]*values["height"]>=2048**2
    assert (values["steps"],values["sampler"],values["vram_budget"]) == (0,"euler","8gb")
    assert not any(k.startswith("reference_images") for k in values)
    assert "control_after_generate" not in values
    with pytest.raises(ValueError, match="最多支持 9"):
        image(tela_images,"scene",["角色"]*10)
    del tela_images["LoadImage"]
    assert image(tela_images,"scene",[])
    with pytest.raises(ValueError, match="LoadImage"):
        image(tela_images,"scene",["场景"])
    del tela_images["MieTelaImage"]
    assert image(tela_images,"scene",[]) is None


def test_tela_edit_uses_selected_image_and_keeps_reference_on_retry(client, application, tela_images, monkeypatch):
    from PIL import Image
    calls = []
    def submit(graph):
        calls.append(graph)
        return {"prompt_id":str(len(calls))}
    monkeypatch.setattr(comfy,"submit",submit)
    first = client.get(application).get_json()
    key = "portrait:character_1"
    source = upload(client,"green")
    preview = save(client,application,first,action="reference",slot_id=key,
                   changes={key:dict(mode="existing",ref=source,region="left")}).get_json()
    assert client.get(application).get_json()["choices"] == {}
    assert preview["ref"] == source  # Even a legacy region must use the full portrait.
    with Image.open(config.COMFYUI_ROOT/"input"/preview["ref"]) as portrait:
        assert portrait.size == (24,32)
    request = dict(mode="interactive",prompt="换为蓝色围裙",base_ref=preview["ref"])
    current = save(client,application,first,action="generate",slot_id=key,changes={key:request}).get_json()
    assert calls[0]["3"]["inputs"]["image"] == preview["ref"]
    assert "<Picture 1>" in calls[0]["1"]["inputs"]["prompt"]
    err = {"node_type":"MieTelaImage","exception_message":"video VAE encoder not found: model"}
    monkeypatch.setattr(comfy,"history",lambda _:{"status":{"messages":[["execution_error",err]]}})
    failed = save(client,application,current,action="poll").get_json()
    assert "视频 VAE" in str(failed["errors"]) and "图像编辑" in str(failed["errors"])
    save(client,application,failed,action="generate",slot_id=key)
    assert calls[1]["3"]["inputs"]["image"] == preview["ref"]
    assert len(calls) == 2


def test_pending_and_missing_preset_never_become_skipped(client, application):
    url = application
    current = client.get(url).get_json()
    pending = save(client, url, current, changes={"voice:character_1":{"mode":"auto"}}).get_json()
    assert "待准备" in str(pending["errors"])
    failed = save(client, url, pending, action="generate").get_json()
    assert "尚未配置" in str(failed["errors"])
    assert save(client, url, failed, action="confirm").status_code == 400


@pytest.mark.parametrize("mode", ["interactive", "auto"])
def test_paired_workflows_check_both_then_retry_only_failed_voice(client, application, monkeypatch, mode):
    from PIL import Image
    import wave
    folder = config.SETTINGS_FILE.parent/"asset_presets"
    folder.mkdir()
    spec = {"graph":{"1":{"inputs":{"text":""}}},"prompt":["1","text"],"output":"1"}
    (folder/"portrait.json").write_text(json.dumps(spec))
    output = config.COMFYUI_ROOT/"output"
    output.mkdir(parents=True)
    Image.new("RGB",(30,24),"blue").save(output/"result.png")
    with wave.open(str(output/"sample.wav"),"wb") as audio:
        audio.setparams((1,2,16000,0,"NONE",""))
        audio.writeframes(bytes(3200))
    calls = []
    def submit(graph):
        calls.append(graph["1"]["inputs"]["text"])
        return {"prompt_id":str(len(calls))}
    def history(job):
        if job == "2":
            return {"outputs":{}}
        artifact = {"images":[{"filename":"result.png","type":"output"}]} if job == "1" else {
            "audio":[{"filename":"sample.wav","type":"output"}]}
        return {"outputs":{"1":artifact}}
    monkeypatch.setattr(comfy,"submit",submit)
    monkeypatch.setattr(comfy,"history",history)
    target = "role:character_1"
    orig = client.get(application).get_json()
    changes = {"portrait:character_1":dict(mode=mode,prompt="蓝色围裙"),
               "voice:character_1":dict(mode=mode,prompt="轻柔慢速")}
    def step(draft,action,**kwargs):
        result = save(client,application,draft,action=action,**kwargs)
        assert result.status_code == 200, result.get_data(as_text=True)[:200]
        return result.get_json()
    failed = step(orig,"generate",changes=changes,slot_id=target if mode=="interactive" else None)
    assert not calls and "尚未配置" in str(failed["errors"])
    (folder/"voice.json").write_text(json.dumps(spec))
    running = step(failed,"generate",slot_id=target)
    assert len(calls)==2 and "蓝色围裙" in calls[0] and "轻柔慢速" in calls[1]
    partial = step(running,"poll")
    assert partial["choices"]["portrait:character_1"]["ref"]
    assert partial["choices"]["voice:character_1"]["error"]
    assert save(client,application,partial,action="approve",slot_id=target).status_code == 400
    retried = step(partial,"generate",slot_id=target)
    assert len(calls)==3 and calls[2]==calls[1]
    ready = step(retried,"poll")
    if mode == "interactive":
        assert save(client,application,ready,action="confirm").status_code==400
        ready = step(ready,"approve",slot_id=target)
    assert step(ready,"confirm")["confirmed"]


@pytest.mark.parametrize("mode", ["interactive", "auto"])
def test_generation_lifecycle(client, application, monkeypatch, mode):
    from PIL import Image
    url = application
    folder = config.SETTINGS_FILE.parent/"asset_presets"
    folder.mkdir()
    preset = {"graph":{"1":{"inputs":{"text":""}}}, "prompt":["1","text"], "output":"1"}
    (folder/"portrait.json").write_text(json.dumps(preset))
    output = config.COMFYUI_ROOT/"output"
    output.mkdir(parents=True)
    Image.new("RGB",(30,24),"blue").save(output/"result.png")
    calls = []
    def submit(graph):
        calls.append(graph)
        return {"prompt_id":"local-test"}
    monkeypatch.setattr(comfy, "submit", submit)
    monkeypatch.setattr(comfy, "history", lambda key:{"outputs":{"1":{"images":[{"filename":"result.png","type":"output"}]}}})
    key = "portrait:character_1"
    orig = client.get(url).get_json()
    running = save(client, url, orig, changes={key:dict(mode=mode, prompt="小猫",description_en="a purple cat")}, action="generate", slot_id=key).get_json()
    assert "生成中" in str(running["errors"])
    assert "小猫" in calls[0]["1"]["inputs"]["text"]
    done = save(client, url, running, action="poll").get_json()
    if mode == "interactive":
        assert "待确认" in str(done["errors"])
        done = save(client, url, done, action="approve", slot_id=key).get_json()
    assert not done["errors"]
    selected=next(b for b in done["bindings"] if b["slot_id"]==key)
    assert selected["unverified"] and "identity_en" not in selected
    updated=save(client,url,done,action="confirm",changes={key:dict(mode=mode,prompt="小猫",description_en="a blue cat")}).get_json()
    assert updated["confirmed"]
    assert next(b for b in updated["bindings"] if b["slot_id"]==key)["identity_en"]=="a blue cat"
    assert len(calls) == 1
    assert library.list_characters() == []


def test_layout_edit_text_only_middle_role_does_not_consume_picture(client, application, tela_images, pie):
    from webapp.services import application_media
    draft = app.describe(pie["script"])
    base, left, right = [upload(client, color) for color in ("green", "red", "blue")]
    app._fill(draft, {
        "portrait:character_1": dict(mode="existing", ref=left),
        "portrait:character_2": dict(mode="text", description_en="a cream lamb"),
        "portrait:character_3": dict(mode="existing", ref=right),
    }, {})
    slot = next(s for s in draft["slots"] if s["slot_id"] == "composition:bakery")
    choices = dict(base_ref=base, placement_character_1="左侧靠近镜头", placement_character_3="右侧远离镜头")
    items = {b["slot_id"]: b for b in draft["bindings"]}
    graph, _ = application_media._prepare(slot, draft, choices, items)
    text = graph["1"]["inputs"]["prompt"]
    names = {r["id"]: r["name"] for r in draft["script"]["roles"]}
    assert "左侧靠近镜头" in text.split("<Picture 2> 是" + names["character_1"])[1].split("。")[0]
    assert names["character_2"] + "，a cream lamb" in text
    assert "右侧远离镜头" in text.split("<Picture 3> 是" + names["character_3"])[1].split("。")[0]
    assert "<Picture 4>" not in text
    assert [n["inputs"]["image"] for n in graph.values() if n["class_type"] == "LoadImage"] == [base, left, right]


def test_saved_portrait_region_reopens_as_full_image_without_rewriting_file(client, application):
    key = "portrait:character_1"
    source = upload(client, "green")
    draft = client.get(application).get_json()
    saved = save(client, application, draft, changes={key:dict(mode="existing", ref=source)}).get_json()
    path = app._path(saved["board_hash"], saved["title"])
    legacy = json.loads(path.read_text("utf-8"))
    legacy["choices"][key]["region"] = "right"
    original = json.dumps(legacy).encode()
    path.write_bytes(original)

    opened = client.get(application).get_json()
    assert path.read_bytes() == original
    assert opened["restored_portraits"] and not opened["confirmed"]
    assert "region" not in opened["choices"][key]
    binding = next(b for b in opened["bindings"] if b["slot_id"] == key)
    assert binding["source"]["ref"] == source and "crop" not in binding["preprocess"]
    assert save(client, application, opened).status_code == 200
    assert not client.get(application).get_json()["restored_portraits"]


def test_project_look_and_dimensions_drive_each_sampling_path(client, application, pie, tela_images, monkeypatch):
    from webapp.services import application_render as ar, application_media, visual_options
    initial = client.get(application).get_json()
    original = json.dumps(pie["script"])
    for bad in (dict(visual_style="unrecognized"), dict(video_size="1024x23")):
        assert save(client, application, initial, **bad).status_code == 400
    response = save(client,application,initial,action="confirm",visual_style="可爱 3D 卡通",video_size="576x1024")
    assert response.status_code == 200, response.json
    d = client.get(application).get_json()
    assert d["confirmed"] and d["original_look"] == initial["script"].get("look", "")
    assert d["visual_style"] == "可爱 3D 卡通" and d["video_size"] == "576x1024"
    assert json.dumps(pie["script"]) == original and d["board_hash"] == initial["board_hash"]
    doc = app.handoff(d)
    english = visual_options.LOOKS[d["visual_style"]]
    assert all(english in shot["prompt"] for shot in ar.compile_application(doc).plan["shots"])
    for kind in ("composition", "scene", "first_frame","last_frame"):
        slot = next(s for s in d["slots"] if s["kind"] == kind)
        g,_ = application_media._prepare(slot,d,{}, {b["slot_id"]:b for b in d["bindings"]})
        node = g["1"]["inputs"]
        assert d["visual_style"] in node["prompt"] and "横向剧照" not in node["prompt"]
        assert (node["width"],node["height"]) == visual_options.image_dimensions("576x1024")

    monkeypatch.setattr(ar, "validate_for_segments", lambda *args: None)
    info = {"EmptyMiniMaxH3LatentAV":{}, "MiniMaxH3LatentUpscaleWithModel":{}}
    for stage in ("first","second"):
        graph = json.loads((config.REPO_ROOT/"examples"/f"tela_segment_{stage}.api.json").read_text("utf8"))
        info.update({n["class_type"]:{"input":{"optional":{}}} for n in graph.values()})
    info["MieH3SegmentFirstPass"]["input"]["optional"]["require_origin"] = ["BOOLEAN"]
    info["MieH3TelaScriptApplication"]["description"] = "h3_origin_v1 media_hash_v1"
    info["MieH3SegmentSecondPass"]["input"]["optional"]["expected_plan_sha256"] = ["STRING"]
    def size(g,node):
        return tuple(g[node]["inputs"][k] for k in ("width","height"))
    preview = ar.graph_for(doc,"demo",info)
    full = ar.graph_for(doc,"demo",info,quality="standard")
    refine = ar.graph_for(doc,"demo",info,quality="standard",take_id="a"*64)
    assert size(preview,"50") == size(full,"50") == (576,1024)
    assert size(refine,"50") == size(full,"60") == (1152,2048)
    assert "42" not in refine
    reset = save(client,application,d,visual_style="",video_size="960x544").get_json()
    assert reset["script"] == initial["script"] and not reset["confirmed"]


@pytest.mark.parametrize("key", ["scene:bakery","composition:bakery","first_frame:scene_01","last_frame:scene_01"])
def test_generated_picture_keeps_render_options_until_approved(client,application,tela_images,monkeypatch,key):
    from PIL import Image
    submitted=[]
    monkeypatch.setattr(comfy,"submit",lambda graph: submitted.append(graph) or {"prompt_id":"abc"})
    output=config.COMFYUI_ROOT/"output"
    output.mkdir(parents=True,exist_ok=True)
    Image.new("RGB",(64,32),"red").save(output/"test.png")
    monkeypatch.setattr(comfy,"history",lambda _:{"outputs":{"2":{"images":[{"type":"output","filename":"test.png"}]}}})
    d=client.get(application).get_json()

    def go(action,**kwargs):
        res=save(client,application,d,action=action,slot_id=key,**kwargs)
        assert res.status_code==200, res.get_json().get('error')
        return res.get_json()

    def status():
        return next(b['status'] for b in d['bindings'] if b['slot_id']==key)

    d=go("generate",visual_style="可爱 3D 卡通",changes={key:dict(mode="interactive",prompt="一张剧照")})
    d=go("save",video_size="544x960")
    assert status()=="generating"
    d=go("poll")
    assert status()=="stale"
    assert d["picture_changes"][key]=={"size":["960x544","544x960"]}
    d=go("approve",expected_input_hash=d["input_hash"])
    assert status()=="ready" and not d["picture_changes"]
    d=go("confirm")
    d=go("save",visual_style="写实电影")
    assert status()=="stale" and not d["confirmed"]
    assert d["picture_changes"][key]=={"look":["可爱 3D 卡通","写实电影"]}
    assert save(client,application,d,action="confirm").status_code==400
    assert len(submitted)==1
    d=go("generate")
    d=go("poll")
    assert status()=="review" and not d["picture_changes"] and len(submitted)==2
    d=go("approve")
    assert go("confirm")["confirmed"]


def test_upload_and_portrait_picture_options_are_advisory(client,application):
    d=client.get(application).get_json()
    choices={k:dict(mode="existing",ref=upload(client,color)) for k,color in (("scene:bakery","red"),("portrait:character_1","blue"))}
    d=save(client,application,d,changes=choices,action="save").get_json()
    d=save(client,application,d,video_size="544x960",action="confirm").get_json()
    assert d.get("confirmed") and list(d["picture_changes"])==["scene:bakery"], d.get("error")
    d=save(client,application,d,visual_style="写实电影",action="confirm").get_json()
    assert d["confirmed"] and set(d["picture_changes"])==set(choices)
    assert "size" not in d["picture_changes"]["portrait:character_1"]


def test_legacy_picture_checks_saved_options_before_first_new_save(client,application):
    key = "composition:bakery"
    original = client.get(application).get_json()
    saved = save(client,application,original,changes={key:dict(mode="existing",ref=upload(client))},
                 visual_style="水彩绘本",video_size="768x768").get_json()
    path = app._path(saved["board_hash"], saved["title"])
    data = json.loads(path.read_text(encoding="utf-8"))
    choice = data["choices"][key]
    choice.pop("picture_basis")
    choice.update(mode="auto",prompt="原构图")
    app.write_json(path, data)
    previous = client.get(application).get_json()
    assert previous["picture_changes"] == {}
    changed = save(client,application,previous,action="save",video_size="544x960").get_json()
    assert changed["picture_changes"][key] == {"size":["768x768","544x960"]}
    assert changed["dependency_changes"][key] == ["视频尺寸"]
    restored = save(client,application,changed,action="save",video_size="768x768").get_json()
    assert restored["dependency_changes"] == {} and restored["picture_changes"] == {}


def test_submission_receipt_recovers_lost_comfy_response(client, application, monkeypatch):
    from webapp.services import application_render as ar, runner
    state = save(client, application, client.get(application).get_json(), action="confirm").get_json()
    request = {k: state[k] for k in ("revision", "board_hash", "input_hash")}
    request.update(quality="preview", request_id="b"*32)
    monkeypatch.setattr(ar, "graph_for", lambda *a, **kw: {})
    monkeypatch.setattr(comfy, "object_info", lambda: {})
    monkeypatch.setattr(runner, "_jobs", {})
    accepted = []
    def lose_reply(graph, client_id):
        accepted.append(client_id)
        raise comfy.ComfyUnavailable("timeout")
    monkeypatch.setattr(comfy, "submit", lose_reply)
    url = application + "/render"
    receipt = url + "/" + request["request_id"]
    assert client.post(url, json=request).status_code == 503
    assert client.post(url, json=request).status_code == 503
    assert len(accepted) == 1
    monkeypatch.setattr(comfy, "find_submission", lambda key: None)
    assert client.get(receipt).get_json()["status"] == "unconfirmed"
    monkeypatch.setattr(comfy, "find_submission", lambda key: "queued-1" if key == accepted[0] else None)
    assert client.get(application).get_json()["pending_request_id"] == request["request_id"]
    # A new browser has lost its local storage. Adopt the matching outstanding
    # job even if it posts a fresh key before reloading the application.
    recovered = client.post(url, json=dict(request, request_id="c"*32)).get_json()
    assert recovered["job_id"] == "queued-1"
    params = runner._jobs["queued-1"]["params"]
    assert params["profile_gaps"] == state["profile_gaps"]
    assert params["review_notes"] == state["review_notes"]
    assert params["acceptance"]["plan_sha256"] == state["preflight"]["plan_sha256"]
    assert all(item["status"]=="pending" for item in params["acceptance"]["items"])
    assert "pending_request_id" not in client.get(application).get_json()
    assert client.get(receipt).get_json()["job_id"] == "queued-1"
    assert client.post(url, json=request).get_json()["job_id"] == "queued-1"
    assert client.post(url, json=dict(request, quality="standard")).status_code == 409
    assert client.get(receipt+"?title=other").status_code == 409
    assert len(accepted) == 1


def test_find_submission_requires_unique_client_match(monkeypatch):
    def prompt(key, who):
        return [1, key, {}, {"client_id": who}, []]
    queue = {"queue_running": [prompt("other", "elsewhere")]}
    recent = {"done": {"prompt": prompt("done", "mine")}}
    monkeypatch.setattr(comfy, "_json", lambda url, **kw: queue if url.endswith("/queue") else recent)
    assert comfy.find_submission("mine") == "done"
    recent.clear()
    assert comfy.find_submission("mine") is None
    queue["queue_pending"] = [prompt("first", "mine")]
    assert comfy.find_submission("mine") == "first"
    queue["queue_running"].append(prompt("second", "mine"))
    assert comfy.find_submission("mine") is None


def test_submission_beyond_first_history_page(monkeypatch):
    def page(url, **kwargs):
        if url.endswith("/queue"):
            return {}
        if "max_items=100" in url:
            return {"previous": {"prompt":[1, "older", {}, {"client_id":"mine"}]}}
        return {str(i): {"prompt":[1, str(i), {}, {"client_id":"other"}]} for i in range(20)}
    monkeypatch.setattr(comfy, "_json", page)
    assert comfy.find_submission("mine") == "older"


def test_durable_receipt_after_jobs_write_failure(client, monkeypatch):
    from webapp.services import application_render as ar, runner, jsonfile
    monkeypatch.setattr(runner, "_jobs", {})
    monkeypatch.setattr(ar.progress, "register", lambda *a, **kw: None)
    key = "d"*32
    path = ar._receipt(key)
    record = dict(script="sample", title="demo", run_name="demo", status="queued",
                  params=dict(request_id=key, application_title="plan"), _shots=1, _classes={})
    jsonfile.write_json(path, dict(server=comfy.base_url(), client="test", record=record))
    write = jsonfile.write_json

    def fail_jobs(file, data):
        if file == config.JOBS_FILE:
            raise OSError("simulated jobs failure")
        return write(file, data)

    monkeypatch.setattr(jsonfile, "write_json", fail_jobs)
    assert ar._accepted(record, "test", "accepted")["job_id"] == "accepted"
    assert path.exists()
    monkeypatch.setattr(jsonfile, "write_json", write)
    monkeypatch.setattr(runner, "_jobs", runner._load_jobs())
    monkeypatch.setattr(comfy, "find_submission", lambda _: pytest.fail("id already known"))
    assert ar.reconcile("sample", "plan", key)["job_id"] == "accepted"
    assert "accepted" in runner._load_jobs() and not path.exists()


def test_only_expired_dismissed_receipts_are_removed(client):
    import os
    import time
    from webapp.services import application_render as ar, jsonfile
    for k in "abc":
        path = ar._receipt(k*32)
        record = dict(script="sample",params=dict(application_title="plan",request_id=k*32))
        jsonfile.write_json(path, dict(record=record, dismissed=k=="a"))
        old = time.time()-8*86400
        os.utime(path, (old,old))
    ar.reconcile("sample","plan","b"*32,dismiss=True)
    assert not ar._receipt("a"*32).exists()
    assert ar._receipt("b"*32).exists() and ar._receipt("c"*32).exists()

def test_film_requires_matching_complete_evidence():
    from tools.film_acceptance import assess
    frozen = dict(plan_sha256="hash", items=[dict(kind=k,text=k,status="pending")
                                             for k in ("cast","listener")])
    job = dict(job_id="first",status="success",params=dict(plan_sha256="hash",acceptance=frozen))
    report = assess(job)
    assert report["film"]=="pending"
    report["items"][0].update(status="pass",evidence="第 1、3 幕同一人")
    assert assess(job,report)["film"]=="pending"
    report["items"][1].update(status="fail",evidence="结尾仍朝向柜台")
    assert assess(job,report)["film"]=="fail"
    with pytest.raises(ValueError):
        assess(dict(job,job_id="rerun"),report)
    report["items"][1].update(status="pass",evidence="")
    with pytest.raises(ValueError):
        assess(job,report)
    report["items"][1]["evidence"]="已回头"
    assert assess(job,report)["film"]=="pass"
    assert assess(dict(job,status="failed"),report)["film"]=="pending"
    assert assess(job)["film"]=="pending"

def test_film_cli_rejects_stale_review_without_output(tmp_path, monkeypatch, capsys):
    import sys
    from tools.film_acceptance import main
    jobs, review, output = (tmp_path / name for name in ("jobs.json", "review.json", "out.json"))
    frozen = dict(plan_sha256="hash", items=[dict(kind="cast", text="cast", status="pending")])
    job = dict(job_id="first", status="success", params=dict(plan_sha256="hash", acceptance=frozen))
    jobs.write_text(json.dumps([job]), encoding="utf8")
    review.write_text(json.dumps(dict(job_id="other")), encoding="utf8")
    monkeypatch.setattr(sys, "argv", ["film", str(jobs), "first", "--review", str(review), "--out", str(output)])
    with pytest.raises(SystemExit) as err:
        main()
    assert err.value.code == 2 and not output.exists()
    assert "验收记录与任务不匹配" in capsys.readouterr().err
