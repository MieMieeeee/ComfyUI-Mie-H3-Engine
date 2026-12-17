"""Run with python tests/_mie_tela_production_unit_test.py, no GPU required."""
import copy
import json
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def pie():
    return json.loads((ROOT / "webapp/examples/red_bean.application.json").read_text("utf-8"))


def compile_app(app, seed=192614):
    from tela_production import compile_application
    return compile_application(app, base_seed=seed)


class ApplicationTests(unittest.TestCase):
    def test_skipping_a_single_shot_disables_scene_fallback(self):
        app = pie()
        app["bindings"].append(dict(slot_id="composition:scene_03", kind="composition",
                                    shot_id="scene_03", mode="h3", status="skipped"))
        shots = compile_app(app).plan["shots"]
        self.assertEqual(["bakery_counter_B" in s["references"]["pictures"] for s in shots],
                         [True, False, False, False, True])
        self.assertNotIn("<Picture 4>", "\n".join(shots[2]["prompt"]))

    def test_light_and_cut_order(self):
        app = pie()
        app["script"]["light"] = "night_lamp"
        self.assertIn("warm table lamp", "\n".join(compile_app(app).plan["shots"][0]["prompt"]))
        app["script"]["shots"][0]["camera_cuts"] = [{"before_event": "stale", "framing": "close_up"}]
        with self.assertRaisesRegex(ValueError, "scene_01.*camera_cuts"):
            compile_app(app)

    def test_rewriting_dialogue_recompiles_the_voice_order(self):
        app = pie()
        events = app["script"]["shots"][0]["events"]
        events[1]["character"], events[4]["character"] = events[4]["character"], events[1]["character"]
        result = compile_app(app)
        self.assertEqual(result.plan["shots"][0]["references"]["voices"], ["grandpa", "lamb"])
        self.assertIn("<Subject 3> (S1) using <Audio 1> speaks aloud", "\n".join(result.plan["shots"][0]["prompt"]))

    def test_one_act_two_shots_and_voiceover_not_lip_synced(self):
        app = pie()
        shot = app["script"]["shots"][3]
        half = dict(id="scene_04b", events=shot["events"][2:], duration_seconds=2)
        shot["events"] = shot["events"][:2]
        app["script"]["shots"].insert(4, half)
        app["acts"][3]["shot_ids"].append("scene_04b")
        app["script"]["thought_staging"] = {"event_016": {"mode": "voiceover", "character": "character_1"}}
        result = compile_app(app)
        self.assertEqual(len(result.plan["shots"]), 5)
        p = "\n".join(result.plan["shots"][3]["prompt"])
        self.assertIn("[Shot 2]", p)
        self.assertEqual(result.plan["shots"][3]["references"]["voices"], ["kitten"])
        self.assertEqual([e["offscreen"] for e in result.audit[3]["lines"]], [True, False])
        self.assertIn("internal off-screen voice", p)
        self.assertIn("lips remain completely closed", p)

    def test_shot_enter_exit_and_offscreen_timing(self):
        app = pie()
        events = app["script"]["shots"][0]["events"]
        events[0].update(type="enter")
        events[5].update(type="exit")
        app["script"]["execution"]["directions"].update(
            event_001="Character 2 steps forward.", event_006="Character 2 leaves.")
        prompt = "\n".join(compile_app(app).plan["shots"][0]["prompt"])
        self.assertIn("Absent until entry: <Subject 2>", prompt)
        self.assertNotIn("Keep the declared cast in frame", prompt)
        events[6]["character"] = "character_2"
        with self.assertRaisesRegex(ValueError, "event_007"):
            compile_app(app)

    def test_narration_before_entrance_and_legacy_thought_performance(self):
        app = pie()
        events = app["script"]["shots"][0]["events"]
        events[0].update(character="character_1", text="抬起头。")
        events[5].update(type="enter", text="步入画面。")
        app["script"]["execution"]["directions"].update(
            event_001="Character 1 raises her head.", event_006="Character 2 enters.")
        app["acts"][0]["offscreen_speakers"] = ["character_2"]
        app["script"]["thought_staging"] = {"event_009": {
            "mode": "fantasy", "character": "character_1", "performance_en": "Character 1 raises a paw."}}
        result = compile_app(app)
        self.assertTrue(result.audit[0]["lines"][0]["offscreen"])
        prompt = result.plan["shots"][0]["prompt"]
        lead = next(i for i, line in enumerate(prompt) if "speaks from off-screen" in line)
        self.assertIn("<Subject 2> (S1)", prompt[lead])
        self.assertNotIn("lips", prompt[lead])
        self.assertIn("<Subject 1>'s lips remain completely closed", prompt[lead+1])
        self.assertNotIn("<Subject 2>", prompt[lead + 1])  # not yet in frame
        self.assertIn("<Subject 3>'s lips remain completely closed", prompt[lead + 1])
        self.assertIn("<Subject 1> raises a paw.", result.plan["shots"][1]["prompt"])

    def test_private_insert_overrides_reality_only_until_the_return(self):
        app = pie()
        script = app["script"]
        locations = script["event_locations"]
        fantasy = locations.pop("event_008")
        locations.pop("event_010")
        # Modern outlines retain the real location and stage the private line separately.
        locations["event_009"] = locations["event_001"]
        script["thought_staging"] = {
            key: dict(mode="fantasy", place=fantasy["name"], character="character_1",
                      scene_en=fantasy["en"], blocking=fantasy["blocking"])
            for key in ("event_008", "event_009")
        }
        self.assertEqual([a["scene_id"] for a in compile_app(app).audit][:3],
                         ["bakery", "fantasy", "bakery"])
        script["thought_staging"]["event_009"]["place"] = "另一个幻想"
        with self.assertRaisesRegex(ValueError, "act_02.*event_009"):
            compile_app(app)

    def test_cannot_move_a_fantasy_line_into_reality_by_stale_binding(self):
        app = pie()
        app["acts"][1]["scene_id"] = "bakery"
        with self.assertRaisesRegex(ValueError, "act_02.*event_008"):
            compile_app(app)

    def test_cli_keeps_audit_and_media_sources_out_of_plan(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out, audit = Path(tmp) / "plan.json", Path(tmp) / "audit.json"
            proc = subprocess.run([sys.executable, "-m", "tela_production",
                                   "webapp/examples/red_bean.application.json", "--seed", "192614",
                                   "--plan", str(out), "--audit", str(audit)],
                                  cwd=ROOT, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = compile_app(pie())
            self.assertEqual(json.loads(out.read_text("utf8")), result.plan)
            self.assertEqual(json.loads(audit.read_text("utf8")), result.audit)

    def test_runtime_requires_both_ports_and_version(self):
        import tela_production as compiler
        self.assertTrue(hasattr(compiler, "validate_for_tela"))
        plan = compile_app(pie()).plan
        optional = {"asset_collection": ["MIE_TELA_ASSET_COLLECTION_V1"], "plan_json_input": ["STRING"]}
        info = {"MieTelaLoopFirstPass": {"input": {"optional": optional}}}
        compiler.validate_for_tela(plan, info)
        del optional["plan_json_input"]
        with self.assertRaisesRegex(ValueError, "plan_json_input"):
            compiler.validate_for_tela(plan, info)
        optional.update(plan_json_input=["STRING"], asset_collection=["MIE_TELA_ASSET_COLLECTION_V2"])
        with self.assertRaisesRegex(ValueError, "asset_collection"):
            compiler.validate_for_tela(plan, info)
        for s in plan["shots"]:
            del s["references"]
        compiler.validate_for_tela(plan, info)

    def test_manifest_must_match_prompt_and_id_limits(self):
        from tela_production import validate_plan
        for kind, value in [("pictures", ["x", "x"]), ("pictures", None), ("voices", []),
                            ("voices", ["v"] * 4), ("videos", ["x", "y"]), ("videos", [" bad "])]:
            plan = compile_app(pie()).plan
            plan["shots"][1]["references"][kind] = value
            with self.subTest(kind=kind, value=value), self.assertRaisesRegex(ValueError, "scene_02"):
                validate_plan(plan)
        plan = compile_app(pie()).plan
        del plan["shots"][0]["references"]["voices"]
        with self.assertRaisesRegex(ValueError, "scene_01"):
            validate_plan(plan)

    def test_inconsistent_marker_or_audio_cannot_pass_preflight(self):
        from tela_production import validate_plan
        for old, new in (("(S1)", "(S2)"), ("using <Audio 1>", "using <Audio 2>"),
                         ("<Subject 3> (S2)", "<Subject 4> (S2)")):
            plan = compile_app(pie()).plan
            first = plan["shots"][0]
            first["prompt"] = [line.replace(old, new) for line in first["prompt"]]
            self.assertIn(new, "\n".join(first["prompt"]))
            self.assertNotIn(old, "\n".join(first["prompt"]))
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, "scene_01"):
                validate_plan(plan)

    def test_visual_only_video_and_unavailable_audio_history(self):
        from tela_production import validate_plan
        app = pie()
        video = dict(slot_id="video:bakery", kind="video", mode="existing", status="ready",
                     asset_id="visual_1", scene_id="bakery",
                     source=dict(kind="input_video", ref="pose.mp4", include_audio=True))
        app["bindings"].append(video)
        with self.assertRaisesRegex(ValueError, "visual_1.*audio"):
            compile_app(app)
        video["source"]["include_audio"] = False
        plan = compile_app(app).plan
        self.assertIn("<Video 1>", "\n".join(plan["shots"][0]["prompt"]))
        self.assertEqual(plan["shots"][1]["references"]["videos"], [])
        plan["shots"][1].update(context_length=39, audio_context_length=39,
                                continuation_mode="audio_feathered_av")
        validate_plan(plan)
        with self.assertRaisesRegex(ValueError, "scene_02.*audio_feathered_av"):
            validate_plan(plan, capabilities={"references"})

    def test_generated_example_is_current(self):
        example = ROOT / "examples/red_bean_compiled.production.json"
        self.assertEqual(json.loads(example.read_text("utf8")), compile_app(pie()).plan)

    def test_red_bean_actual_authoring_input(self):
        app = pie()
        original = copy.deepcopy(app)
        result = compile_app(app)
        self.assertEqual(app, original)
        app["bindings"].reverse()
        self.assertEqual(result, compile_app(app))
        shots = result.plan["shots"]
        self.assertEqual([s["id"] for s in shots], [f"scene_{i:02}" for i in range(1, 6)])
        self.assertEqual([s["length"] for s in shots], [175, 90, 124, 107, 107])
        self.assertEqual([s["seed"] for s in shots], list(range(192614, 192619)))
        self.assertEqual([s["references"]["voices"] for s in shots], [
            ["lamb", "grandpa"], ["kitten"], ["kitten", "grandpa"], ["kitten"], ["kitten"]])
        wide = ["kitten", "lamb", "grandpa", "bakery_counter_B"]
        self.assertEqual([s["references"]["pictures"] for s in shots],
                         [wide, ["kitten"], wide, ["kitten"], wide])
        prompts = ["\n".join(s["prompt"]) for s in shots]
        self.assertIn("<Picture 2> defines <Subject 2>", prompts[0])
        self.assertIn("<Audio 1> is the voice-timbre reference for <Subject 2> (S1)", prompts[0])
        self.assertEqual(re.findall(r"\(S\d+\)", prompts[3]), ["(S1)"]*3)
        self.assertNotIn("bakery counter", prompts[1].lower())
        self.assertNotIn("<Subject 2>", prompts[1])
        self.assertNotIn("Character 2", prompts[0])
        self.assertIn("<Subject 3>", prompts[4])
        self.assertNotIn("source", json.dumps(result.plan))
        self.assertEqual(re.findall(r"<d>\[Chinese\] (.*?)</d>", "\n".join(prompts)),
                         [e["text"] for s in app["script"]["shots"]
                          for e in s["events"] if e["type"] == "dialogue"])
        self.assertEqual(result.assets["pictures"]["lamb"]["preprocess"]["crop"]["x"], 938)
        self.assertEqual([a["delivered_frames"] for a in result.audit], [175, 90, 124, 107, 107])

    def test_skipped_or_missing_reference_keeps_dialogue(self):
        app = pie()
        app["bindings"] = [{"slot_id": "portrait:character_1", "role_id": "character_1",
                            "mode": "h3", "status": "skipped", "kind": "portrait"}]
        for s in compile_app(app).plan["shots"]:
            self.assertEqual(s["references"], {"pictures": [], "voices": [], "videos": []})
            prompt = "\n".join(s["prompt"])
            self.assertNotRegex(prompt, r"<Audio|<Picture")
            self.assertIn("(S1)", prompt)
            self.assertIn("<d>", prompt)

    def test_unready_or_unrepresentable_selections_fail(self):
        for status in ("pending", "generating", "review", "failed", "stale"):
            app = pie()
            app["bindings"][0].update(mode="auto", status=status)
            with self.assertRaisesRegex(ValueError, "portrait:character_1.*" + status):
                compile_app(app)
        app = pie()
        app["bindings"] = [b for b in app["bindings"] if b["kind"] == "voice"]
        with self.assertRaisesRegex(ValueError, "scene_01.*voices"):
            compile_app(app)
        app = pie()
        app["bindings"][-1].update(kind="first_frame", shot_id="scene_01")
        with self.assertRaisesRegex(ValueError, "first_frame"):
            compile_app(app)

    def test_stale_edits_cannot_switch_speakers_or_drop_events(self):
        for key, value in [("event_ids", ["event_002"]), ("silent", []),
                           ("present", ["character_1"]), ("shot_ids", ["scene_02"]),
                           ("offscreen_speakers", ["character_2"]), ("transition", "hard_cut")]:
            app = pie()
            app["acts"][0][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "act_01"):
                compile_app(app)
        app = pie()
        app["script"]["shots"][0]["events"][1]["text"] = "冒充 (S2) <Audio 2>"
        with self.assertRaisesRegex(ValueError, "event_002"):
            compile_app(app)

    def test_alternating_caller_and_visible_speaker(self):
        # Claude 001 pattern: the first voice has no picture. The visible
        # actor must resume speaking after each call, including across languages.
        app = pie()
        act, shot = app["acts"][0], app["script"]["shots"][0]
        act.update(present=["character_1"], blocking={"character_1": "center"},
                   offscreen_speakers=["character_2"], silent=[])
        shot["events"] = [
            dict(id=f"call_{i}", type="dialogue", character=role, language=lang, text=text)
            for i, (role, lang, text) in enumerate([
                ("character_2", "en", "Hello?"), ("character_1", "zh", "你好。"),
                ("character_2", "zh", "真的吗？"), ("character_1", "zh", "真的。")])]
        act["event_ids"] = [e["id"] for e in shot["events"]]
        result = compile_app(app)
        p = result.plan["shots"][0]["prompt"]
        dialogue = [i for i, line in enumerate(p) if "<d>" in line]
        self.assertEqual(len(dialogue), 4)
        for i in dialogue[::2]:
            self.assertTrue(p[i].startswith("the unseen interlocutor (S1)"))
            self.assertIn("using <Audio 1> speaks from off-screen", p[i])
            self.assertNotIn("voiceover", p[i])
            self.assertNotIn("lips", p[i])
            self.assertIn("<Subject 1>'s lips remain completely closed", p[i+1])
        for i in dialogue[1::2]:
            self.assertIn("<Subject 1> (S2) using <Audio 2> speaks aloud", p[i])
            self.assertIn("lips move naturally with this line", p[i])
        self.assertEqual([line["offscreen"] for line in result.audit[0]["lines"]], [True, False]*2)

    def test_narrator_and_silent_performers_then_ambient_only(self):
        app = pie()
        app["script"]["roles"][2].update(presence="off_screen", initially_visible=False, name="旁白")
        del app["scenes"][0]["blocking"]["character_3"]
        # This fixture replaces the clerk with a narrator, so nobody faces the clerk.
        app["scenes"][0]["blocking"].update(character_1="左", character_2="右")
        app["script"]["execution"]["directions"] = {
            "e1": "Character 1 silently mouths words.", "e3": "Character 2 nods emphatically.",
            "e4": "Character 1 and Character 2 serve breakfast together."}
        app["script"]["action_participants"] = {"e4": ["character_1", "character_2"]}
        app["script"]["event_locations"] = {}
        app["acts"] = [app["acts"][0], app["acts"][2]]
        shots = app["script"]["shots"] = [app["script"]["shots"][0], app["script"]["shots"][2]]
        for i, (act, shot) in enumerate(zip(app["acts"], shots)):
            act.update(present=["character_1", "character_2"], silent=["character_1", "character_2"],
                       offscreen_speakers=[] if i else ["character_3"])
            del act["blocking"]["character_3"]
            act["blocking"] = dict(app["scenes"][0]["blocking"])
            raw = [(1, "两人在卖早餐")] if i else [(1, "无声动嘴"), (3, "三月十八日晚。"), (2, "猛猛点头")]
            shot["events"] = [{"id": f"e{n}", "character": f"character_{c}", "text": t,
                               "type": "dialogue" if c == 3 else "action", "language": "zh"}
                              for n, (c, t) in enumerate(raw, 4 if i else 1)]
            act["event_ids"] = [e["id"] for e in shot["events"]]
        first, last = compile_app(app).plan["shots"]
        self.assertNotIn("grandpa", first["references"]["pictures"])
        self.assertEqual(first["references"]["voices"], ["grandpa"])
        p, q = ("\n".join(s["prompt"]) for s in (first, last))
        self.assertIn("off-screen", p)
        self.assertIn("silently mouths words", p)
        self.assertIn("says in an off-screen voiceover: <d>[Chinese] 三月十八日晚。</d>", p)
        for i in (1, 2):
            self.assertEqual(p.count(f"<Subject {i}>'s lips remain completely closed"), 1)
            self.assertLess(p.index("</d>"), p.index(f"<Subject {i}>'s lips"))
        self.assertNotIn("except for scripted", p)
        self.assertEqual(p.count("<d>"), 1)
        self.assertEqual(last["references"]["voices"], [])
        self.assertNotRegex(q, r"<Audio|<d>|\(S\d")
        self.assertIn("no narration", q.lower())
        self.assertIn("mouths closed", q.lower())
        directions = app["script"]["execution"]["directions"]
        directions["e1"] = ("Character 1 raises a hand. Character 2 nods twice with lips closed.")
        app["script"]["action_participants"]["e1"] = ["character_1", "character_2"]
        source = copy.deepcopy(app)
        joint = "\n".join(compile_app(app).plan["shots"][0]["prompt"])
        self.assertEqual(app, source)
        self.assertIn("<Subject 1> raises a hand. <Subject 2> nods twice with lips closed.", joint)
        self.assertNotIn("simultaneously", joint)
        self.assertNotIn("shaping words", joint)
        directions["e1"] = "Character 1 silently mouths the word goodbye twice."
        explicit = "\n".join(compile_app(app).plan["shots"][0]["prompt"])
        self.assertIn("silently mouths the word goodbye twice", explicit)
        self.assertEqual(q.count("serve breakfast"), 1)
        app["acts"][1].update(transition="audio_only")
        final = compile_app(app).plan["shots"][1]
        self.assertEqual((final["audio_context_length"],final["context_length"]),(39,39))
        self.assertIn("only the previous sound", " ".join(final["prompt"]))
        self.assertNotIn("continue the previous image", " ".join(final["prompt"]))
        self.assertNotIn("<d>", " ".join(final["prompt"]))

    def test_joint_and_sound_only_keep_selected_voice_order(self):
        app = pie()
        for mode in ["audio_video","audio_only"]:
            app["acts"][2].update(transition=mode,context_length=22)
            shot = compile_app(app).plan["shots"][2]
            self.assertEqual(shot["references"]["voices"],["kitten","grandpa"])
            self.assertEqual(shot["audio_context_length"],22)
            self.assertEqual(shot["continuation_mode"],mode)

    def test_dynamic_voice_conflict_depends_on_this_shots_actual_references(self):
        for drift in ("dynamic", "dynamic_anchor"):
            app = pie()
            act = app["acts"][2]
            act.update(transition="audio_video", drift_control=drift)
            with self.assertRaisesRegex(ValueError, "第 3 幕.*独立角色音色.*off.*anchor"):
                compile_app(app)
            act.update(transition="video_only")
            self.assertEqual(compile_app(app).plan["shots"][2]["references"]["voices"], ["kitten","grandpa"])
            for safe in ("off", "anchor"):
                act.update(transition="audio_video", drift_control=safe)
                compile_app(app)
            act["drift_control"] = drift
            app["bindings"] = [b for b in app["bindings"] if b["kind"] != "voice"]
            self.assertFalse(compile_app(app).plan["shots"][2]["references"]["voices"])

    def test_camera_cut_and_actor_reordering(self):
        app = pie()
        app["script"]["shots"][0]["camera_cuts"] = [{"before_event": "event_004", "framing": "close_up"}]
        app["acts"][0]["present"].reverse()
        app["bindings"] = [b for b in app["bindings"] if b["slot_id"] != "voice:character_2"]
        s = compile_app(app).plan["shots"][0]
        self.assertEqual(s["references"]["voices"], ["grandpa"])
        self.assertEqual(s["references"]["pictures"][0], "grandpa")
        p = "\n".join(s["prompt"])
        self.assertIn("[Shot 2]", p)
        self.assertIn("<Subject 3> glances sideways at <Subject 2>", p)
        self.assertEqual(re.findall(r"\(S\d+\)", p), ["(S2)", "(S1)", "(S2)"])
        self.assertIn("<Subject 1> (S2) using <Audio 1>", p)

    def test_visual_continuation_keeps_dialogue_out_of_prefix(self):
        app = pie()
        app["acts"][1].update(transition="continue_video", context_length=22, duration_seconds=102/24)
        app["script"]["shots"][1]["duration_seconds"] = 102/24
        s = compile_app(app).plan["shots"][1]
        self.assertEqual((s["length"], s["context_length"], s["audio_context_length"]), (124, 22, 0))
        self.assertIn("22 frames", "\n".join(s["prompt"]))


if __name__ == "__main__":
    unittest.main()
