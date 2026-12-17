"""Offline handoff tests. Exercise the real Chain Plan and profile nodes."""

import copy
import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _mie_plan_contract_unit_test import PACKAGE, ROOT, chain  # noqa: E402


tela = importlib.import_module(PACKAGE + ".tela_plan")


def compile_plan(raw, profile="Visual continuity", audio="Generate audio", blend=0):
    policy, _ = chain.MiniMaxH3GenerationProfile().build(profile, audio)
    return chain.MiniMaxH3ChainPlanModern().build(
        plan_json="{}", plan_json_input=json.dumps(raw), chain_policy=policy,
        run_name="tela-test", generation_fingerprint="", width=960, height=544,
        encode_mode="video", crop="disabled", default_duration_seconds=5,
        default_steps=6, base_seed=17, segment_crf=18, video_blend_frames=blend,
    )[0]


def example(name):
    return json.loads((ROOT / "examples" / (name + ".production.json")).read_text(
        encoding="utf-8-sig"))


def export(plan):
    (serialized,) = tela.MieH3TelaProductionPlan().export(plan)
    return json.loads(serialized)


def join_values(shot):
    return tuple(shot[key] for key in (
        "context_length", "audio_context_length", "video_blend_frames"))


class TelaPlanTests(unittest.TestCase):
    def test_beat_support_tracks_craft_in_comfy_process(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        name = "mie_craft.script.beats"
        with patch.dict(sys.modules, {name: None}):
            self.assertEqual(tela._beat_capability(), "")
        with patch.dict(sys.modules, {name: SimpleNamespace(validate=lambda v: None)}):
            self.assertIn("net_v1", tela._beat_capability())

    def test_application_node_outputs_collection_and_tracks_file_change(self):
        from PIL import Image
        import folder_paths
        self.assertTrue(hasattr(tela, "MieH3TelaScriptApplication"))
        node = tela.MieH3TelaScriptApplication()
        self.assertEqual(node.RETURN_TYPES, ("STRING", "MIE_TELA_ASSET_COLLECTION_V1"))
        app = json.loads((ROOT / "webapp/examples/red_bean.application.json").read_text("utf8"))
        binding = app["bindings"][-1]
        app["bindings"] = [binding]
        binding["source"]["ref"] = "counter.png"
        binding["preprocess"] = {"crop": {"x": 2, "y": 1, "width": 6, "height": 4}}
        old = folder_paths.get_input_directory
        self.addCleanup(setattr, folder_paths, "get_input_directory", old)
        with tempfile.TemporaryDirectory() as tmp:
            folder_paths.get_input_directory = lambda: tmp
            path = Path(tmp) / "counter.png"
            Image.new("RGB", (8, 5), "red").save(path)
            raw = json.dumps(app)
            key = node.IS_CHANGED(raw, 321)
            text, media = node.build(raw, 321)
            self.assertEqual(key, node.IS_CHANGED(raw, 321))
            self.assertEqual(json.loads(text)["shots"][0]["seed"], 321)
            self.assertEqual(media["version"], 1)
            self.assertEqual(media["voices"], {})
            self.assertEqual(media["videos"], {})
            self.assertEqual(tuple(media["pictures"]["bakery_counter_B"].shape), (1, 4, 6, 3))
            Image.new("RGB", (8, 5), "blue").save(path)
            self.assertNotEqual(key, node.IS_CHANGED(raw, 321))
            binding["preprocess"]["crop"]["x"] = 4
            with self.assertRaisesRegex(ValueError, "bakery_counter_B.*crop"):
                node.build(json.dumps(app), 321)
            binding["source"]["ref"] = "../counter.png"
            with self.assertRaisesRegex(ValueError, "bakery_counter_B.*input"):
                node.build(json.dumps(app), 321)

    def test_native_plan_round_trip_keeps_all_explicit_media_ids(self):
        raw = example("red_bean")
        for shot in raw["shots"]:
            shot["references"] = {"pictures": ["kitten"], "videos": [], "voices": []}
            shot["prompt"] = ["<Picture 1> kitten. No speech, no narration, mouths closed."]
        self.assertEqual(export(compile_plan(raw)), raw)
        raw["shots"][0]["prompt"] = ["<Picture 2> is not bound"]
        with self.assertRaisesRegex(ValueError, "scene_01.*pictures"):
            export(compile_plan(raw))

    def test_explicit_av_modes_survive_resolution(self):
        for mode in ("masked_av", "audio_feathered_av"):
            raw = example("tela_mixed")
            raw["shots"][-1].update(length=141, continuation_mode=mode,
                                    context_length=39, audio_context_length=39)
            self.assertEqual(export(compile_plan(raw)), raw)

    def test_resolved_explicit_empty_references_and_limit(self):
        plan = compile_plan(example("tela_mixed"))
        refs = {"pictures": [], "voices": [], "videos": []}
        plan["shots"][0].update(references=refs, scene_prompt="Nobody speaks. No narration, mouths closed.")
        self.assertEqual(export(plan)["shots"][0].get("references"), refs)
        plan["shots"] *= 34
        with self.assertRaisesRegex(ValueError, "100"):
            export(plan)

    def test_v2_script_to_tela_without_a_renderer(self):
        nodes = importlib.import_module(PACKAGE + ".mie_nodes")
        lines = ("红豆派还有几个？", "有了！")
        board = {
            "version": 2, "name": "库存", "language": "zh",
            "roles": [{"id": "character_1", "name": "点餐者",
                       "presence": "on_screen", "initially_visible": True,
                       "position": "center", "voice": "female voice"}],
            "camera": {"framing": "medium_close_up", "movement": "locked",
                       "perspective": "observer"},
            "look": "", "setting": "", "constraints": "",
            "target_duration_seconds": 5, "continuation_overlap_frames": 0,
            "source_script": "\n".join("点餐者：" + line for line in lines),
            "shots": [{
                "id": f"scene_{i:02}", "duration_seconds": 2.5,
                "events": [{"id": f"event_{i:03}", "type": "dialogue",
                            "character": "character_1", "text": line, "language": "zh"}],
            } for i, line in enumerate(lines, 1)],
            "execution": {"look": "", "setting": "", "directions": {},
                          "visible_state": "Character 1 stands at center.",
                          "voices": {"character_1": "female voice"}},
            "audio_mode": "generated",
        }
        raw = json.loads(nodes.MieH3ScriptToPlan().build(board)[0])
        plan = compile_plan(raw, "Independent scenes")
        result = export(plan)
        self.assertEqual(len(result["shots"]), 2)
        for i, shot in enumerate(result["shots"]):
            self.assertEqual(join_values(shot), (0, 0, 0))
            self.assertEqual(shot["seed"], plan["shots"][i]["seed"])
            self.assertEqual("\n".join(shot["prompt"]).count(lines[i]), 1)

    def test_examples_round_trip_without_changing_prompts_or_timing(self):
        self.assertEqual(tela.MieH3TelaProductionPlan.INPUT_TYPES()["required"][
            "plan"][0], chain.MiniMaxH3ChainPlanModern.RETURN_TYPES[0])
        for name, frames in (("red_bean", 603), ("tela_mixed", 350)):
            with self.subTest(name=name):
                source = example(name)
                plan = compile_plan(source, blend=5)
                snapshot = copy.deepcopy(plan)
                result = export(plan)
                self.assertEqual(plan, snapshot)
                self.assertEqual(result, source)
                self.assertEqual(sum(s["length"] - s["context_length"]
                                     for s in result["shots"]), frames)
                # Different global defaults must not change an exported cut.
                replay = compile_plan(result, "Independent scenes")
                self.assertEqual(replay["total_delivered_frames"], frames)
                for before, after in zip(plan["shots"], replay["shots"]):
                    for key in ("id", "prompt", "seed", "generation_start_frame"):
                        self.assertEqual(before[key], after[key])

    def test_authoring_defaults_and_fixed_choices(self):
        raw = {"prompt_prefix": "全片前缀", "shots": [
            {"id": "A", "prompt": "甲", "seed": 0},
            {"id": "B", "prompt": ["<Picture 1>", "{左|右}"], "context_length": "",
             "audio_context_length": None, "video_blend_frames": ""},
            {"id": "C", "prompt": "乙", "context_length": 5,
             "audio_context_length": 0, "seed": str(2**64 - 1)},
        ]}
        plan = compile_plan(raw, blend=8)
        result = export(plan)
        a, b, c = result["shots"]
        self.assertEqual([join_values(s) for s in (a, b, c)],
                         [(0, 0, 0), (22, 22, 8), (5, 0, 5)])
        self.assertEqual((a["seed"], b["seed"], c["seed"]),
                         (0, plan["shots"][1]["seed"], 2**64 - 1))
        self.assertIn(b["prompt"], [["<Picture 1>", "左"], ["<Picture 1>", "右"]])
        self.assertEqual(result["prompt_prefix"], ["全片前缀"])
        self.assertEqual(compile_plan(result)["shots"][1]["prompt"],
                         plan["shots"][1]["prompt"])
        self.assertEqual(b["length"], plan["shots"][1]["raw_frames"])

    def test_picture_and_audio_are_independent(self):
        raw = {"shots": [{"prompt": "a"}, {"prompt": "b", "context_length": 0},
                         {"prompt": "c", "audio_context_length": 0}]}
        self.assertEqual([join_values(s) for s in export(compile_plan(raw))["shots"]],
                         [(0, 0, 0), (0, 22, 0), (22, 0, 0)])
        self.assertEqual([join_values(s) for s in export(compile_plan(
            raw, "Independent scenes"))["shots"]], [(0, 0, 0)] * 3)
        fresh = compile_plan({"shots": ["a", "b"]}, audio="Generate fresh audio per scene")
        self.assertEqual(join_values(export(fresh)["shots"][1]), (22, 0, 0))
        masked = compile_plan({"shots": ["a", {"prompt": "b", "audio_context_length": 5}]},
                              "Hard picture + protected audio")
        context = masked["compatibility"]["context_length"]
        self.assertEqual(join_values(export(masked)["shots"][1]), (context, context, 0))

    def test_adjacent_explicit_sources_are_representable(self):
        for settings in (
            {"visual_context_source": "scene_02"},
            {"visual_context_blocks": [{"source": "scene_02", "frames": 22}]},
            {"audio_context_length": 22, "audio_context_unlocked": True,
             "audio_context_source": "scene_02"},
        ):
            with self.subTest(settings=settings):
                raw = example("tela_mixed")
                raw["shots"][2].update(settings)
                shot = export(compile_plan(raw))["shots"][2]
                self.assertEqual(join_values(shot), (22, settings.get("audio_context_length", 0), 0))
                self.assertEqual(set(shot), set(example("tela_mixed")["shots"][2]))

    def test_unsupported_history_identifies_receiving_scene_and_field(self):
        for field, settings in (
            ("visual_context_source", {"visual_context_source": "scene_01"}),
            ("audio_context_source", {"audio_context_unlocked": True,
                                      "audio_context_length": 22,
                                      "audio_context_source": "scene_01"}),
            ("visual_context_blocks", {"visual_context_blocks": [
                {"source": "scene_01", "frames": 5},
                {"source": "scene_02", "frames": 17}]}),
            ("context_take", {"context_take": {"source": "scene_02", "revision": "a" * 32}}),
            ("visual_context_start_frame", {"visual_context_start_frame": 0}),
            ("context_length", {"context_length": 1}),
        ):
            with self.subTest(field=field):
                raw = example("tela_mixed")
                raw["shots"][2].update(settings)
                plan = compile_plan(raw)
                with self.assertRaisesRegex(ValueError, "scene_03.*" + field):
                    export(plan)

    def test_before_mode(self):
        plan = chain._normalize_plan(
            json.dumps(example("tela_mixed")), "tela-test", 960, 544, 22,
            "video", "before", "disabled", "generated_audio", 22, 3, 6, 7, 18)
        with self.assertRaisesRegex(ValueError, "scene_03.*anchor_mode.*before"):
            export(plan)

    def test_long_take_overlaps_are_counted_only_once(self):
        raw = {"shots": [
            {"id": f"S{i}", "prompt": "沿街走", "length": frames,
             "context_length": 22 if i else 0, "audio_context_length": 0}
            for i, frames in enumerate((243, 260, 277))]}
        result = export(compile_plan(raw))
        self.assertNotIn("prompt_prefix", result)
        delivered = [s["length"] - s["context_length"] for s in result["shots"]]
        self.assertEqual(delivered, [243, 238, 255])
        self.assertEqual(sum(delivered), 736)

    def test_invalid_source_spans_and_raw_frames_do_not_leak_through(self):
        raw = example("tela_mixed")
        raw["shots"][2]["audio_context_length"] = 130
        with self.assertRaisesRegex(ValueError, "scene_03.*audio_context_length"):
            export(compile_plan(raw))
        plan = compile_plan(example("red_bean"))
        for length in (3592, 3609, 1240):
            plan["shots"][0].update(raw_frames=length, delivered_frames=length)
            if length == 3592:
                self.assertEqual(export(plan)["shots"][0]["length"], length)
            else:
                with self.assertRaisesRegex(ValueError, "scene_01.*length"):
                    export(plan)


if __name__ == "__main__":
    unittest.main()
