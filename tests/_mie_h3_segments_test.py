"""Run under the ComfyUI Python: python -B tests/_mie_h3_segments_test.py COMFY."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
comfy_root = sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else os.getenv("COMFYUI_PATH")
if not comfy_root:
    raise SystemExit("Pass COMFYUI_PATH or a ComfyUI checkout as the first argument.")
sys.path[:0] = [str(ROOT), comfy_root]
import torch
from comfy.nested_tensor import NestedTensor
from tela_production import takes, compile_application
from tela_production.timeline import assemble
from tela_production.segments import SegmentStore, SAMPLER, build, SecondPass, group_for


class FakeVAE:
    def __init__(self):
        self.decoded = []

    def decode(self, video):
        length = (video.shape[2] - 2) // 5 * 17 + 5
        self.decoded.append(length)
        return video.new_full((1, length, 1, 1, 3), video[0, 0, 0, 0, 0].item())


def shot(i, frames, overlap=0, blend=0):
    return dict(id=f"scene_{i}", length=frames, context_length=overlap, video_blend_frames=blend,
                audio_context_length=0, seed=i, prompt="a silent room")


def item(s, *, ticks=None):
    f = s["length"]
    video = torch.full((1, 24, 2 + 5*((f-5)//17), 2, 2), float(s["seed"]))
    sound = torch.zeros(1, 32, 2, f*5//3 if ticks is None else ticks)
    pcm = torch.arange(round(32000*f/24), dtype=torch.float)[None, None, :]
    data = dict(samples=NestedTensor((video, sound)))
    audio = dict(waveform=pcm, sample_rate=32000)
    record = dict(shot=s, width=32, height=32, stage="first", prompt=s["prompt"])
    return dict(record=record, entry=takes.save(record, data, audio))


class SegmentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = patch.object(takes, "root", return_value=Path(tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_legacy_and_current_audio_grids_round_trip_in_one_take(self):
        items = [item(shot(i, 124), ticks=t) for i, t in enumerate((206, 207), 1)]
        restored = takes.read(takes.complete(items))
        for entry, steps in zip(restored, (206, 207)):
            av, audio = takes.load(**entry)
            self.assertEqual(tuple(av["samples"].tensors[1].shape), (1, 32, 2, steps))
            self.assertEqual(audio["waveform"].shape[-1], 165333)
        images, audio = assemble(restored, FakeVAE())
        self.assertEqual(len(images), 248)
        self.assertEqual(audio["waveform"].shape[-1], round(248 * 32000 / 24))

    def test_grid_accepts_only_the_two_rounding_rules(self):
        for frames, allowed in [(56, {93}), (73, {121,122}), (124, {206,207}), (141, {235})]:
            for ticks in range(min(allowed)-1, max(allowed)+2):
                with self.subTest(frames=frames, ticks=ticks):
                    if ticks in allowed:
                        takes.load(**item(shot(ticks, frames), ticks=ticks))
                    else:
                        with self.assertRaisesRegex(ValueError, "AV geometry"):
                            item(shot(ticks, frames), ticks=ticks)

    def test_audio_grid_rejects_bad_rank_and_channels(self):
        entry = item(shot(1, 124))
        av, audio = takes.load(**entry)
        for shape in [(1,32,2), (1,32,2,1,207), (2,32,2,207), (1,31,2,207), (1,32,1,206)]:
            with self.subTest(shape=shape), self.assertRaisesRegex(ValueError, "AV geometry"):
                data = dict(video=av["samples"].tensors[0], audio_latent=torch.zeros(shape),
                            pcm=audio["waveform"])
                takes.check(entry["record"], data, audio["sample_rate"])

    def test_contiguous_take_reuses_decoded_frames(self):
        items = [item(shot(1,209)), item(shot(2,260,39)), item(shot(3,226,22))]
        vae = FakeVAE()
        decoded = torch.zeros((1, 634, 1, 1, 3))
        with patch.object(vae, "decode", return_value=decoded) as decode:
            images, audio = assemble(items, vae)
        decode.assert_called_once()
        self.assertEqual(images.shape, (634, 1, 1, 3))
        self.assertEqual(images.data_ptr(), decoded.data_ptr())
        self.assertEqual(audio["waveform"].shape[-1], round(634 * 32000 / 24))

    def test_mixed_350_and_lossless_pcm(self):
        items = [item(shot(1,124)), item(shot(2,107)), item(shot(3,141,22))]
        version = takes.complete(items)
        vae = FakeVAE()
        images, audio = assemble(takes.read(version), vae)
        self.assertEqual(vae.decoded, [124, 226])
        self.assertEqual(len(images), 350)
        self.assertEqual(audio["waveform"].shape[-1], 466667)
        self.assertEqual(audio["waveform"][0,0,308000].item(), round(22*32000/24))

    def test_blend(self):
        vae = FakeVAE()
        images, _ = assemble([item(shot(1,39)), item(shot(2,39,22,3))], vae)
        self.assertEqual(vae.decoded, [39,39])
        self.assertEqual(images[36:39,0,0,0].tolist(), [1.25,1.5,1.75])

    def test_sound_only_cuts_picture_and_does_not_replay_video_on_refine(self):
        cuts = [shot(1,56), dict(shot(2,56,22), continuation_mode="audio_only",audio_context_length=22),
                dict(shot(3,56,22),continuation_mode="audio_video",audio_context_length=22)]
        items = [item(s) for s in cuts]
        decoder = FakeVAE()
        images, audio = assemble(items, decoder)
        self.assertEqual(decoder.decoded, [56,90])
        self.assertEqual(images[:,0,0,0].tolist(), [1.]*56+[2.]*68)
        self.assertEqual(audio["waveform"].shape[-1],round(124*32000/24))
        with patch("tela_production.segments.weights", return_value={}):
            nodes = build(cuts, {}, {}, dict(width=64, height=64, revision="a"), sources=items)["expand"]
        calls = [n["inputs"] for n in nodes.values() if n["class_type"]==SAMPLER]
        self.assertEqual([c["history_frames"] for c in calls], [0,0,22])
        self.assertEqual(["previous" in c for c in calls], [False,False,True])
        self.assertTrue(all("original_audio" in c for c in calls))

    def test_first_pass_anchor_resets_after_audio_cut_and_invalidates_until_hard_cut(self):
        cuts=[shot(1,107),dict(shot(2,107,39),continuation_mode="audio_only",audio_context_length=39),
              dict(shot(3,107,39),continuation_mode="audio_video",audio_context_length=39,
                   drift_control="dynamic_anchor",anchor_strength=0.25),shot(4,107,22),shot(5,107)]
        def expand():
            with patch("tela_production.segments.weights", return_value={}):
                nodes=build(cuts, {}, {},dict(width=64,height=64,revision="v",sampler="pika_6",
                                            steps=6,denoise=1),groups=[{}]*5)["expand"]
            return ([n["inputs"] for n in nodes.values() if n["class_type"]==SAMPLER],
                    [n["inputs"]["metadata"] for n in nodes.values() if n["class_type"]=="MieH3SegmentStore"])
        calls,old=expand()
        self.assertEqual(calls[2]["anchor_latent"],calls[2]["previous"])
        self.assertEqual(calls[2]["sampler"],"euler")
        self.assertEqual(calls[1]["continuation_mode"],"audio_only")
        self.assertTrue(all("continuation_model" not in c for c in calls))
        cuts[2]["anchor_strength"]=0.5
        self.assertEqual([x!=y for x,y in zip(old,expand()[1])],[False,False,True,True,False])

    def test_return_uses_selected_tail_and_cuts_picture_at_insert(self):
        from tela_production.checks import validate_plan
        shots = [shot(1,107),shot(2,5),dict(shot(3,107,39), continuation_mode="audio_video",
                 audio_context_length=39,continue_from="scene_1",drift_control="anchor")]
        validate_plan(dict(shots=shots))
        for source in ("scene_2","scene_3","missing",None):
            with self.assertRaises(ValueError):
                validate_plan(dict(shots=shots[:2]+[dict(shots[2],continue_from=source)]))
        with self.assertRaises(ValueError):
            validate_plan(dict(shots=shots[:2]+[dict(shots[2],video_blend_frames=1)]))
        items = [item(s) for s in shots]
        vae=FakeVAE()
        images,audio=assemble(items,vae)
        self.assertEqual(vae.decoded,[107,5,107])
        self.assertEqual(images[[106,107,111,112,-1],0,0,0].tolist(),[1,2,2,3,3])
        self.assertEqual(len(images),180)
        self.assertEqual(audio["waveform"].shape[-1],240000)
        self.assertEqual(audio["waveform"][0,0,round(112*32000/24)].item(),52000)
        for sources in (None,items):
            with patch("tela_production.segments.weights", return_value={}):
                graph=build(shots,{}, {},dict(width=32,height=32,revision="v"),groups=[{}]*3,
                            sources=sources,upscaler="u")["expand"]
            stores=[k for k,n in graph.items() if n["class_type"]=="MieH3SegmentStore"]
            last=[n["inputs"] for n in graph.values() if n["class_type"]==SAMPLER][-1]
            self.assertEqual(last["previous"][0],stores[0])
            if not sources:
                self.assertEqual(last["anchor_latent"],last["previous"])

    def test_rebuilt_parent_does_not_overwrite_or_reuse_history(self):
        def replay(cuts, value):
            with patch("tela_production.segments.weights", return_value={}):
                nodes = build(cuts, {}, {}, dict(width=32, height=32, revision="abc"),
                              groups=[{}]*len(cuts))["expand"]
            batch, reused = [], []
            for node in nodes.values():
                if node["class_type"] != "MieH3SegmentStore":
                    continue
                data = node["inputs"]
                reused.append("cached" in data)
                _, batch = SegmentStore().run(data["metadata"], cached=data.get("cached"), batch=batch,
                    av={"samples": NestedTensor((torch.full((1,24,12,2,2), value), torch.zeros(1,32,2,65)))},
                    audio={"waveform": torch.zeros(1,1,52000), "sample_rate": 32000})
            return reused, batch

        branch = [shot(81,39),shot(82,39),dict(shot(83,39,22),continuation_mode="video_only",
                  continue_from="scene_81",drift_control="anchor"),shot(84,39,5)]
        _, original = replay(branch,1.)
        self.assertEqual(replay(branch,2.)[0],[True]*4)
        branch[1]["seed"]+=1
        self.assertEqual(replay(branch,2.)[0],[True,False,True,True])
        takes.path(original[0]["entry"]["key"], ".json").unlink()
        self.assertEqual(replay(branch,3.)[0],[False,True,False,False])

        for i, mode in enumerate(("video_only", "audio_only", "audio_video")):
            cuts = [shot(i*5,39), dict(shot(i*5+1,39,22), continuation_mode=mode,
                    audio_context_length=0 if not i else 22),
                    dict(shot(i*5+2,39,22), drift_control="anchor"), shot(i*5+3,39)]
            _, old = replay(cuts, 1.)
            version = takes.complete(old)
            self.assertEqual(replay(cuts, 2.)[0], [True]*4)
            takes.path(old[0]["entry"]["key"], ".json").unlink()
            reused, new = replay(cuts, 3.)
            self.assertEqual(reused, [False,False,False,True])
            for item in takes.read(version):
                takes.load(**item)
            self.assertNotEqual(new[0]["entry"], old[0]["entry"])
            self.assertEqual(replay(cuts, 4.)[0], [True]*4)

    def test_corrupt_and_wrong_version(self):
        a = item(shot(1,39))
        b = item(shot(2,39))
        with self.assertRaises(ValueError):
            takes.load(a["record"], b["entry"])
        takes.path(a["entry"]["key"], ".safetensors").write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "Corrupt"):
            takes.lookup(a["record"])
        with self.assertRaises(ValueError):
            takes.read("../not-a-version")

    def test_interrupted_write_keeps_prior_version(self):
        first = item(shot(1, 39))
        version = takes.complete([first])
        with patch("safetensors.torch.save_file", side_effect=OSError("interrupted write")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                item(shot(2, 39))
        self.assertEqual(list(takes.root().glob("*.partial")), [])
        self.assertEqual(len(list(takes.root().glob("*.safetensors"))), 1)
        self.assertEqual(takes.read(version), [first])
        self.assertEqual(takes.lookup(first["record"]), first["entry"])
        updated = takes.complete([first, item(shot(2,39))])
        self.assertNotEqual(updated, version)
        self.assertEqual(takes.read(version), [first])

    def test_voice_order_and_missing_media(self):
        s = shot(1,39)
        s["references"] = {"pictures": ["p"], "voices": ["b","a"], "videos": []}
        assets = dict(version=1, pictures={"p": torch.zeros(1,16,16,3)}, videos={}, voices={
            k: dict(sample_rate=32000, waveform=torch.full((1,1,800), float(i)))
            for i,k in enumerate("ab")})
        group = group_for(s, assets)
        self.assertIs(group["reference_audio"], assets["voices"]["b"])
        self.assertIs(group["additional_reference_audio"]["audio_0"], assets["voices"]["a"])
        assets["voices"]["a"]["waveform"] = torch.zeros(2,1,800)
        with self.assertRaisesRegex(ValueError, "scene_1: invalid voice a"):
            group_for(s, assets)
        del assets["voices"]["a"]
        with self.assertRaisesRegex(ValueError, "scene_1: missing voices.a"):
            group_for(s, assets)

    def test_frame_locks_are_independent_of_numbered_images(self):
        s = shot(1, 39)
        s["references"] = dict(pictures=["pose"], voices=[], videos=[])
        s["frame_locks"] = dict(last_frame="end")
        pictures = {k: torch.zeros(1,16,16,3) for k in ("pose","start","end")}
        assets = dict(version=1, pictures=pictures, voices={}, videos={})
        group = group_for(s, assets)
        self.assertEqual(list(group["reference_images"]), ["ref_image_0"])
        self.assertIsNone(group["frame_locks"][0])
        self.assertIs(group["frame_locks"][1], pictures["end"])
        s["frame_locks"]["first_frame"] = "start"
        self.assertIs(group_for(s, assets)["frame_locks"][0], pictures["start"])
        del pictures["start"]
        with self.assertRaisesRegex(ValueError, "invalid first_frame"):
            group_for(s, assets)

    def test_scoped_voice_override(self):
        app = json.loads((ROOT / "webapp/examples/red_bean.application.json").read_text("utf8"))
        original = compile_application(app).plan["shots"]
        app["bindings"].append(dict(slot_id="voice:5", kind="voice", status="ready", mode="existing",
                                    role_id="character_1", shot_id="scene_05", asset_id="clean",
                                    source=dict(kind="input_audio", ref="clean.wav")))
        changed = compile_application(app).plan["shots"]
        self.assertEqual(original[:4], changed[:4])
        self.assertEqual(original[4]["prompt"], changed[4]["prompt"])
        self.assertEqual(changed[4]["references"]["voices"], ["clean"])

    def test_restore_graph_has_no_initial_generation(self):
        src = [item(shot(1, 39)), item(shot(2, 39, 22))]
        version = takes.complete(src)
        class Upscale:
            model = torch.nn.Linear(2,2)
        with patch("tela_production.segments.weights", return_value={}), patch("tela_production.segments.check_runtime"):
            nodes = SecondPass().run(version, {}, Upscale(), width=64, height=64, revision="v1")["expand"]
        self.assertNotIn("EmptyMiniMaxH3LatentAV", [n["class_type"] for n in nodes.values()])
        calls = [n["inputs"] for n in nodes.values() if n["class_type"] == SAMPLER]
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertEqual(call["start_from"], "input latent")
            self.assertIn("original_audio", call)
        self.assertNotIn("previous", calls[0])
        self.assertIn("previous", calls[1])

    def test_media_invalidation_until_cut(self):
        shots = [shot(1,39),shot(2,39,22),shot(3,39)]
        def identities(x):
            groups = [{"reference_audio": {"waveform": torch.full((1,1,10), x)}},{},{}]
            with patch("tela_production.segments.weights", return_value={}):
                nodes = build(shots, {}, {}, dict(width=32, height=32, revision="abc"), groups=groups)["expand"]
            return [n["inputs"]["metadata"] for n in nodes.values() if n["class_type"]=="MieH3SegmentStore"]
        old, new = identities(1.), identities(2.)
        self.assertEqual([a!=b for a,b in zip(old, new)], [True,True,False])


if __name__ == "__main__":
    unittest.main()
