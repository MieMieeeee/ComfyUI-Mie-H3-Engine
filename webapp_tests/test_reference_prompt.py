"""Offline tests of the exact string arrays passed to the segment sampler."""
import copy
import json
from pathlib import Path

import pytest

from tela_production import compile_application, validate_plan
from tela_production.reference_prompt import HEADERS, asset_profile, frame_advice, split_hint
from webapp.services import script_application


@pytest.fixture
def pie():
    path = Path(__file__).resolve().parents[1] / "webapp/examples/red_bean.application.json"
    return json.loads(path.read_text("utf8"))


def test_visual_and_speaking_slot_are_independent(pie):
    for b in pie["bindings"]:
        if b["kind"] == "portrait":
            b["identity_en"] = "a young lamb"
        if b["kind"] == "voice":
            b["timbre_en"] = "low, warm voice"
    p = compile_application(pie).plan["shots"][0]["prompt"]
    assert [s for s in p if s in HEADERS] == list(HEADERS)
    assert p.index("detailed_description:")+1 < next(i for i,s in enumerate(p) if s.startswith("[Shot 1]"))
    assert any("<Picture 2> defines <Subject 2>, a young lamb" in s for s in p)
    assert "Voice quality for <Subject 2>: low, warm voice." in p
    assert any("<Subject 2> (S1) using <Audio 1> speaks aloud" in s for s in p)


def test_animal_location_uses_blocking_without_recasting(pie):
    from tela_production.reference_prompt import cast_location
    assert cast_location("Location: A wide stall and both workers.") == "Location: A wide stall."
    assert cast_location("Location: Shop; customers stand in front and the clerk works behind the counter.") == "Location: Shop."
    single = cast_location("Subjective fantasy: The customer stands alone.", ["<Subject 1>"])
    assert single == "Subjective fantasy: <Subject 1> stands alone."
    for b in pie["bindings"]:
        if b["kind"] == "portrait":
            b["identity_en"] = "a young lamb"
    pie["scenes"][0]["description"] = "A bright bakery; customers stand in front."
    p = compile_application(pie).plan["shots"][0]["prompt"]
    assert "customers stand" not in str(p)
    if "supplies the environment" not in str(p):
        assert "Location: A bright bakery." in p[p.index("detailed_description:"):]


def test_selected_library_profiles_snapshot_only_relevant_metadata(monkeypatch):
    data = dict(description="A white rabbit with a red bow.", voice="low male, warm timbre",
                audio_count=1, image_count=1)
    monkeypatch.setattr(script_application.library, "get_asset_meta", lambda *args:data)
    def bind(k):
        return script_application._binding(dict(slot_id=k,kind=k,role_id="a"),
                                           dict(mode="existing",name="actor"))
    portrait, voice = bind("portrait"), bind("voice")
    assert portrait["identity_en"] == "a white rabbit with a red bow" and "timbre_en" not in portrait
    assert voice["timbre_en"] == data["voice"] and "identity_en" not in voice
    assert asset_profile("voice", {"voice":"插入中文"}) == {}
    wool="A cream lamb wearing a knit cap, "+("soft curly wool, "*18)+"black eyes."
    assert "lamb wearing a knit cap" in asset_profile("portrait", {"description":wool})["identity_en"]
    assert asset_profile("portrait", {"description":"Actor <Audio 1>"}) == {}


def test_wardrobe_survives_library_binding_and_every_act(monkeypatch, pie):
    bracelet = "a single white pearl bracelet around her own left forepaw at the wrist"
    description = ("The character is kitten_sister, a young calico kitten. "
                   "She wears a floral dress. A beige bow sits by her ear. "
                   f"She wears {bracelet}. She wears no hat. "
                   "The camera shows a gold necklace. Keep the blue dress. "
                   "She says <d>my bracelet</d>.")
    monkeypatch.setattr(script_application.library, "get_asset_meta",
                        lambda *args:dict(description=description, image_count=1))
    binding = script_application._binding(dict(slot_id="portrait:character_1",kind="portrait",
                                           role_id="character_1"), dict(mode="existing",name="kitten"))
    assert binding["identity_en"] == (
        "a young calico kitten. She wears a floral dress. A beige bow sits by her ear. She wears "+bracelet)
    chosen = next(b for b in pie["bindings"] if b["slot_id"]=="portrait:character_1")
    chosen["identity_en"] = binding["identity_en"]
    shots = compile_application(pie).plan["shots"]
    assert len(shots)==5
    assert all(sum(bracelet in line for line in s["prompt"]) == 1 for s in shots)


def test_legacy_identity_with_caption_noise_and_explicit_card_priority():
    from mie_craft.assets.identity import extract_identity, portrait_identity
    assert extract_identity("A white felt rabbit in a green hood carrying a $1 coin.") == "a white felt rabbit in a green hood"
    text='One subject, “cream_kitten”: a tiny kitten. In warm lighting she wears a green dress. White beads must be preserved.'
    result=extract_identity(text)
    assert "a tiny kitten" in result and "green dress" in result and "White beads" in result
    assert "lighting" not in result and "must" not in result
    meta={"description":text,"identity_en":"a kitten in red"}
    assert portrait_identity(meta)==meta["identity_en"]
    assert not portrait_identity(dict(meta,description_pending=True))


def test_long_portrait_does_not_break_a_short_identity_or_a_dress_color_list():
    text = ("A calico kitten with a round, fluffy build and oversized head. "
            "She wears a cream dress printed with tiny flowers in blue, peach, yellow, and pink. "
            "A fitted bodice, a lined skirt and a collar complete the dress. "
            "A small fabric bow closes the back of the collar, and a narrow seam with buttons ends in a bow at the waist. "
            "A string of small pearl beads circles the kitten's left wrist. "
            "A tiny cream ribbon bow is tied at the base of each ear.")
    profile = asset_profile("portrait", dict(description=text))["identity_en"]
    assert len(profile)<=420 and profile.startswith("a calico kitten with a round, fluffy build and oversized head.")
    assert "in blue, peach, yellow, and pink" in profile and "left wrist" in profile


@pytest.mark.parametrize("accessories,expected", [
    ("Ivory satin bows sit beside both ears, another is tied at the center back waist, "
     "and a white pearl bracelet circles her left wrist", "white pearl bracelet circles her left wrist"),
    ("Cream satin bows adorn both ears, an ivory pearl bracelet circles one wrist, "
     "and a large cream fabric bow closes the dress at the center back", "ivory pearl bracelet circles one wrist"),
])
def test_short_overflow_preserves_clothes_and_accessory_without_guessing_side(accessories, expected):
    head = ("Young calico kitten with a compact, fluffy build, cream-white fur, orange tabby patches, "
            "smoky charcoal ears and crown, amber eyes, pink nose, and a white muzzle with orange cheek stripes")
    clothing = ("She wears a cream floral cotton dress with a rounded Peter Pan collar, "
                "short sleeves, fitted waist, and flared skirt")
    text = ". ".join([head, clothing, accessories])
    assert len(text) > 420
    card = asset_profile("portrait", dict(description=text))["identity_en"]
    assert len(card) <= 420 and head in card and clothing in card and expected in card
    assert ("left" in card) == ("left" in expected) and "right" not in card


def test_long_portrait_keeps_late_accessory_with_no_absence_list():
    text = ("A brown cat, " + "soft whiskers, "*32 + "green eyes. "
            "He wears a tweed cap and a bracelet on his right wrist, with no other jewelry. "
            "A badge on his collar. He has no boots.")
    profile = asset_profile("portrait", dict(description=text))["identity_en"]
    assert len(profile) <= 420 and profile.startswith("a brown cat")
    assert "tweed cap and a bracelet on his right wrist" in profile
    assert "badge on his collar" in profile and "no " not in profile
    assert "boots" not in profile and "jewelry" not in profile


@pytest.mark.parametrize("suffix", [
    ", and her other wrist is bare", ", without a hat", ". No other accessories",
    " and no other accessories", " and wears no hat",
    ". She does not wear a watch", ". Her right wrist is unadorned",
])
def test_positive_portrait_only(suffix):
    profile = asset_profile("portrait", dict(description="A kitten. She wears a left wristband"+suffix))
    assert profile == {"identity_en":"a kitten. She wears a left wristband"}


def test_shared_light_does_not_migrate_to_fantasy(pie):
    pie["script"].update(light="custom",light_text="跨场")
    pie["script"]["execution"]["light"] = "Two incompatible places."
    pie["scenes"][1]["lighting_en"] = "A soft white glow."
    pie["scenes"][1]["soundscape_en"] = "A soft breeze."
    result = compile_application(pie)
    assert "Two incompatible places" not in str(result.plan)
    assert "A soft white glow." in result.plan["shots"][1]["prompt"]
    assert "A soft breeze." in result.plan["shots"][1]["prompt"]
    assert "A soft white glow." not in result.plan["shots"][0]["prompt"]
    assert any("光照" in n for n in result.audit[0]["prompt_notes"])


def test_text_request_is_not_banned(pie):
    pie["scenes"][0]["visible_text"] = True
    p = compile_application(pie).plan["shots"]
    assert "no visible text" not in str(p[0]["prompt"])
    assert "no visible text" in str(p[1]["prompt"])


def test_catch_experiment_prefix_and_header_loss(pie):
    good = compile_application(pie).plan
    for change in ("duplicate","missing"):
        plan = copy.deepcopy(good)
        p = plan["shots"][0]["prompt"]
        if change == "duplicate":
            p.insert(p.index("overall_soundscape:"), "<Subject 1> <Subject 1> smiles.")
        else:
            p.remove("summary:")
        with pytest.raises(ValueError, match="scene_01"):
            validate_plan(plan)


def test_frame_guidance_preserves_history_and_action_spans():
    assert frame_advice(124) == frame_advice(362) == ""
    assert "短" in frame_advice(107) and "超过" in frame_advice(379)
    events = [dict(id=str(i), text="动作", type="action") for i in range(4)]
    board = dict(timing_mode="net_v1",event_beats={"0":"a","1":"a","2":"b","3":"c"},
                 sustained_actions={"0":"2"})
    assert "第 3 条" in split_hint(events,board,dict(length=379,context_length=39))
    board["sustained_actions"]["0"] = "3"
    assert "未找到" in split_hint(events,board,dict(length=379,context_length=39))


def test_explicit_light_lists_have_to_match_each_location_once():
    from tela_production.reference_prompt import scoped_light
    board = dict(event_locations={"a":{"name":"屋内"},"b":{"name":"街道"}},light_text="屋内夜晚；街道清晨。")
    cue = "Dark room at night. Outdoors at dawn."
    assert scoped_light(board,{"name":"街道"},cue) == "Outdoors at dawn."
    assert not scoped_light(board,{"name":"街道","kind":"fantasy"},cue)
    assert not scoped_light(board,{"name":"屋内"},"Both settings together.")
    board["light_text"] = "屋内夜晚；屋内清晨。"
    assert not scoped_light(board,{"name":"屋内"},cue)


def test_only_confirmed_all_animal_cast_neutralizes_human_stage_names(pie):
    pie["scenes"][0]["description"] = "A market. Two men at the counter."
    for b in pie["bindings"]:
        if b["kind"] == "portrait":
            b.update(identity_en="a white rabbit")
    s = compile_application(pie).plan["shots"][0]
    assert "Two characters at the counter" in str(s)
    assert "no human actors" in str(s)
    pie["bindings"][0]["identity_en"] = "a man in a rabbit costume"
    s = compile_application(pie).plan["shots"][0]
    assert "Two men" in str(s) and "no human actors" not in str(s)


@pytest.mark.parametrize("mode", ["before","during","after","wrong_speaker","soft","amused"])
def test_timing_order_is_compiled_from_event_beats(pie, mode):
    act, shot = pie["acts"][0], pie["script"]["shots"][0]
    script = pie["script"]
    script.update(event_locations={}, timing_mode="net_v1", thought_staging={},
                  action_participants={}, shots=[shot], event_beats={"q":"a","laugh":"b","answer":"c"})
    script["execution"]["directions"] = {"laugh":"Character 3 gives a brief scoff."}
    pie["acts"] = [act]
    shot["events"] = [
        dict(id="q",type="dialogue",text="还有几个？",character="character_2"),
        dict(id="laugh",type="action",text="气笑",character="character_3"),
        dict(id="answer",type="dialogue",text="九十五个。",character="character_3")]
    if mode == "after":
        shot["events"][1:] = reversed(shot["events"][1:])
    if mode in ("during", "soft", "amused"):
        script["event_beats"]["laugh"] = "c"
        script["beat_pauses"] = {"c":0.5}
    if mode == "soft":
        script["execution"]["directions"]["laugh"] = "Character 3 lowers their voice and smiles."
    if mode == "amused":
        script["execution"]["directions"]["laugh"] = "Character 3 gives a brief, amused scoff."
    act["event_ids"] = [e["id"] for e in shot["events"]]
    if mode == "wrong_speaker":
        script["execution"]["directions"]["laugh"] = "Character 3 lowers their voice."
        script["event_beats"]["laugh"] = "a"
        with pytest.raises(ValueError, match="发声动作"):
            compile_application(pie)
        return
    prompt = compile_application(pie).plan["shots"][0]["prompt"]
    answer, = [i for i,row in enumerate(prompt) if "九十五个" in row]
    if mode in ("soft", "amused"):
        spoken = prompt[answer].split("<d>")[0]
        assert spoken.count("<Subject ") == 1
        assert ("softly, keeping the original pitch and timbre" if mode == "soft" else "brief, amused scoff") in spoken
        return
    laugh, = [i for i,row in enumerate(prompt) if "scoff" in row]
    if mode == "during":
        assert laugh == answer and "while giving" in prompt[answer]
        assert prompt[answer+1].startswith("Hold for 0.5 seconds")
    else:
        assert (laugh < answer if mode == "before" else laugh > answer)
