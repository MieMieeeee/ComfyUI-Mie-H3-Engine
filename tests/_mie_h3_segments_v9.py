"""V9 CPU graph integration. Pass ComfyUI, Tela and the red bean library paths.
Uses installed V9 model lists, ComfyUI input images and local example character assets.
Replaces inference, upscaling and video decoding with deterministic CPU fixtures.
"""
import asyncio
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
COMFY, TELA, LIBRARY = (Path(x).resolve() for x in sys.argv[1:])
os.environ["CUDA_VISIBLE_DEVICES"] = ""
sys.path[:0] = [str(COMFY), str(ROOT)]
sys.argv = [sys.argv[0], "--cpu", "--disable-all-custom-nodes", "--disable-auto-launch"]
import comfy.options
comfy.options.enable_args_parsing()
import torch
import nodes
import execution
import folder_paths
import utils.extra_config
from comfy_api.latest import io
from comfy.nested_tensor import NestedTensor
from tela_production import validate_for_segments

utils.extra_config.load_extra_path_config(str(COMFY / "extra_model_paths.yaml"))
for name in ("nodes_images", "nodes_video", "nodes_hunyuan", "nodes_minimax_h3", "nodes_audio"):
    assert asyncio.run(nodes.load_custom_node(str(COMFY / "comfy_extras" / (name+".py")),
                                             module_parent="comfy_extras"))
for path in (ROOT, TELA):
    assert asyncio.run(nodes.load_custom_node(str(path), module_parent="segment_test"))

reg = nodes.NODE_CLASS_MAPPINGS
key = "MieTelaSegmentSamplerV1"
module = sys.modules[reg[key].__module__]
single_video = hasattr(module, "silent_history")
info = {key: reg[key].GET_NODE_INFO_V1()}
plan = json.loads((ROOT / "examples/red_bean_compiled.production.json").read_text("utf8"))
validate_for_segments(plan, info)
calls, decoded, delivery = [], [], []
locked = []


def sample(model_type, samples, seed, prompt, start_from, preserved_audio=None, **kwargs):
    video, sound = module.split_latents(samples)
    frames = module.video_geometry(video)[2]
    assert kwargs["decode_images"] is False
    if kwargs.get("frame_locks"):
        locked.append((seed, tuple(t.ndim if t is not None else None for t in kwargs["frame_locks"])))
    calls.append((seed, start_from))
    if start_from == "empty latent":
        sound = torch.full((1,32,2,frames*5//3), 0.5)
        audio = dict(waveform=torch.full((1,2,800*sound.shape[-1]), 0.125), sample_rate=32000)
    elif kwargs.get("audio_history_steps"):
        assert preserved_audio is None and sound is not None
        audio = dict(waveform=torch.full((1,2,800*sound.shape[-1]), 0.125), sample_rate=32000)
    else:
        assert sound is not None and preserved_audio is not None
        audio = preserved_audio
    av = NestedTensor((video, sound))
    return io.NodeOutput({"samples": video}, audio, None, {"samples": av})


def scale(cls, model, samples, width, height):
    v, a = module.split_latents(samples)
    resized = torch.nn.functional.interpolate(v, size=(v.shape[2], height//16, width//16))
    return io.NodeOutput({"samples": NestedTensor((resized, a))})


class Decoder:
    def decode(self, video):
        count = module.video_geometry(video)[2]
        decoded.append(count)
        return torch.zeros(1, count, 2, 2, 3)


def save(cls, video, **kwargs):
    c = video.get_components()
    delivery.append((len(c.images), c.audio["waveform"].shape[-1], float(c.frame_rate)))
    return io.NodeOutput()


def graph(stage):
    path = ROOT / f"examples/tela_segment_{stage}.api.json"
    g = json.loads(path.read_text("utf8"))
    g["50"]["inputs"].update(width=64 if stage=="first" else 128, height=32 if stage=="first" else 64)
    if stage == "first":
        g["42"]["inputs"]["library_dir"] = str(LIBRARY)
    return g


def run(g):
    calls.clear()
    decoded.clear()
    delivery.clear()
    ok, reason, outputs, errors = asyncio.run(execution.validate_prompt("test", g, None))
    assert ok, (reason, errors)
    server = SimpleNamespace(client_id=None, send_sync=lambda *a: None)
    executor = execution.PromptExecutor(server, execution.CacheType.CLASSIC, {"ram": 0, "ram_inactive": 0})
    executor.execute(g, "test", execute_outputs=outputs)
    assert executor.success, str(executor.status_messages)[-300:]
    return executor.history_result["outputs"]["53"]["text"][0]


def exercise():
    original = run(graph("first"))
    assert calls == [(i,"empty latent") for i in range(192614,192619)] and not decoded
    assert run(graph("first")) == original and not calls
    g = graph("second")
    g["50"]["inputs"]["take_id"] = original
    second = run(g)
    assert calls == [(i,"input latent") for i in range(192614,192619)]
    assert decoded == [175,90,124,107,107] and delivery == [(603,804000,24.0)]
    assert run(g) == second and not calls
    print("V9 simulated inference: 603 frames, 5 initial, 5 refine, 0 on both retries")
    assert not locked
    g = graph("first")
    doc = json.loads(g["42"]["inputs"]["application_json"])
    portraits = [b for b in doc["bindings"] if b["kind"] == "portrait"]
    for key, image in zip(("first_frame","last_frame"), portraits[:2]):
        doc["bindings"].append(dict(slot_id=key+":scene_05", shot_id="scene_05", kind=key,
                                    source=image["source"], asset_id="lock_"+key,
                                    mode="existing", status="ready"))
    g["42"]["inputs"]["application_json"] = json.dumps(doc)
    g["50"]["inputs"]["use_frame_locks"] = True
    run(g)
    assert locked == [(192618,(4,4))], locked
    assert calls == [(192618,"empty latent")], calls
    print("V9 simulated inference: both endpoint images delivered, only act 5 reran")
    g = graph("first")
    del g["42"]
    del g["50"]["inputs"]["asset_collection"]
    shots = [dict(id=f"s{i}", prompt="silent", length=n, context_length=h, seed=i,
                  video_blend_frames=0, audio_context_length=0) for i,(n,h) in enumerate([(124,0),(107,0),(141,22)])]
    g["50"]["inputs"]["plan_json"] = json.dumps(dict(shots=shots))
    mixed = run(g)
    expected = [(0,"empty latent"),(1,"empty latent")]
    if not single_video:
        expected.append((2,"empty latent"))
    assert calls == expected + [(2,"input latent")], calls
    initial_count = len(calls)
    g = graph("second")
    g["50"]["inputs"]["take_id"] = mixed
    run(g)
    assert calls == [(i,"input latent") for i in range(3)]
    assert decoded == [124,226] and delivery == [(350,466667,24.0)]
    print(f"V9 simulated inference: 350 frames, 22-frame continuation, {initial_count} initial, 3 refine")


def exercise_web():
    from webapp.services.application_render import graph_for
    from tela_production import compile_application
    doc = json.loads(graph("first")["42"]["inputs"]["application_json"])
    for act, mode in zip(doc["acts"][1:], ["video_only","audio_only","audio_video","hard_cut"]):
        act.update(transition=mode)
    doc["acts"][3]["drift_control"] = "anchor"
    doc["acts"][0]["seed"], doc["acts"][4]["seed"] = 1000, 1004
    node_info = dict.fromkeys(reg, {}) | info
    for name in ("MieH3TelaScriptApplication", "MieH3SegmentFirstPass", "MieH3SegmentSecondPass"):
        node_info[name] = {"input": reg[name].INPUT_TYPES(), "description": reg[name].DESCRIPTION}
    def web(quality, take=None):
        g = graph_for(doc,"test",node_info,quality=quality,take_id=take)
        if not take:
            g["42"]["inputs"]["library_dir"] = str(LIBRARY)
            g["50"]["inputs"].update(width=64,height=32)
        if quality=="standard":
            g["50" if take else "60"]["inputs"].update(width=128,height=64)
        return g
    # One graph. The audio-only boundary must start a new independent decode.
    expected = sum(a["delivered_frames"] for a in compile_application(doc).audit)
    original = run(web("standard"))
    assert len(calls)==(10 if single_video else 11), calls
    assert len(decoded)==3 and delivery==[(expected, round(expected*32000/24),24.)], (decoded,delivery)
    assert run(web("preview"))==original and not calls
    run(web("standard",original))
    assert not calls
    doc["acts"][1]["seed"]=4711
    run(web("standard"))
    assert len(calls)==(6 if single_video else 7) and all(seed not in (1000,1004) for seed,_ in calls), calls
    print("V9 web: four modes, independent picture cuts, reuse and scoped retake OK",delivery)


restore_dir = os.environ.get("MIE_H3_TEST_RESTORE_DIR")
with (tempfile.TemporaryDirectory() as tmp,
      patch.object(folder_paths, "get_output_directory", return_value=restore_dir or tmp),
      patch.object(module, "sample_h3", sample),
      patch.object(module, "audio_continuation_path", return_value="replay"),
      patch.object(module, "silent_history", lambda n, vae, cache=None: torch.zeros(1,32,2,n*5//3), create=True),
      patch.object(reg["VAELoader"], "load_vae", lambda self, vae_name: (Decoder(),)),
      patch.object(reg["LatentUpscaleModelLoader"], "execute",
                   classmethod(lambda cls, model_name: io.NodeOutput(SimpleNamespace(model=torch.nn.Identity())))),
      patch.object(reg["MiniMaxH3LatentUpscaleWithModel"], "execute", classmethod(scale)),
      patch.object(reg["SaveVideo"], "execute", classmethod(save))):
    if restore_dir:
        source = (Path(restore_dir)/"test-take.txt").read_text("ascii")
        assert run(graph("first")) == source and not calls
        refine = graph("second")
        refine["50"]["inputs"]["take_id"] = source
        run(refine)
        assert len(calls)==5 and all(mode=="input latent" for _,mode in calls)
        assert delivery==[(603,804000,24.0)]
        print("V9 fresh process: 0 initial calls, 5 independent refinements, 603 frames")
    else:
        exercise()
        exercise_web()
        # Leave only a fresh first-pass archive for the second interpreter.
        with tempfile.TemporaryDirectory() as archive:
            with patch.object(folder_paths, "get_output_directory", return_value=archive):
                (Path(archive)/"test-take.txt").write_text(run(graph("first")), encoding="ascii")
            subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),str(COMFY),str(TELA),str(LIBRARY)],
                           env=dict(os.environ,MIE_H3_TEST_RESTORE_DIR=archive),check=True,timeout=180)
