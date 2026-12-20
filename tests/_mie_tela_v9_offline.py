"""Optional, CPU-only V9 contract check. Real application, files, nodes and graph.

Usage: V9/python_embeded/python.exe -B tests/_mie_tela_v9_offline.py COMFY TELA ADAPTER [H3_API]
The adapter is the shared production-adapter directory (contract/ and auto-red/).
There is no queue, HTTP request, model inference or media output.
"""
import asyncio
import copy
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
COMFY, TELA, ADAPTER = (Path(p).resolve() for p in sys.argv[1:4])
API_FILE = Path(sys.argv[4]) if len(sys.argv) > 4 else None
os.environ["CUDA_VISIBLE_DEVICES"] = ""
sys.path.insert(0, str(COMFY))
sys.path.insert(1, str(ROOT))
sys.argv = [sys.argv[0], "--cpu", "--disable-all-custom-nodes", "--disable-auto-launch"]

import comfy.options

comfy.options.enable_args_parsing()
import torch
import nodes
import execution
from comfy_api.latest import io
from comfy.nested_tensor import NestedTensor
import utils.extra_config
from tela_production import compile_application, validate_plan, validate_for_tela


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


utils.extra_config.load_extra_path_config(str(COMFY / "extra_model_paths.yaml"))
for name in ["nodes_images", "nodes_video", "nodes_minimax_h3", "nodes_hunyuan", "nodes_audio"]:
    assert asyncio.run(nodes.load_custom_node(str(COMFY / f"comfy_extras/{name}.py"), module_parent="comfy_extras"))
for path in (ROOT, TELA):
    assert asyncio.run(nodes.load_custom_node(str(path), module_parent="offline"))

registry = nodes.NODE_CLASS_MAPPINGS
first = "MieTelaLoopFirstPass"
legacy = first in registry
if not legacy:
    first = "MieTelaSegmentSamplerV1"
    if first not in registry or API_FILE:
        raise SystemExit("An explicit legacy API graph requires Tela Loop. Otherwise install Tela Segment V1.")
loop = sys.modules[registry[first].__module__]
info = {first: registry[first].GET_NODE_INFO_V1()}
samples = sorted((ADAPTER / "contract").glob("*.production.json"))
assert len(samples) >= 7, "missing Tela contract fixtures"
policy, _ = registry["MiniMaxH3GenerationProfile|MieH3"]().build("Visual continuity", "Generate audio")
source = read(ROOT / "webapp/examples/red_bean.application.json")
product = compile_application(source, base_seed=192614)
for path in samples:
    original = read(path)
    if path.name == "target-red-bean-references.production.json" and "retention_analysis:" not in original["shots"][0]["prompt"]:
        # This archived four-section prompt predates the required Ref2VA format.
        # Keep the negative check and exercise the same reference slots with today's compiler.
        try:
            validate_plan(original)
        except ValueError as exc:
            assert "invalid Ref2VA section order" in str(exc), exc
        else:
            raise AssertionError("Expected stale reference headings to be rejected")
        print("Legacy four-section prompt rejected. Replaying with compiled six-section prompt.")
        for shot, current in zip(original["shots"], product.plan["shots"], strict=True):
            assert shot["id"] == current["id"]
            shot["prompt"] = current["prompt"]
    validate_plan(original)
    native = registry["MiniMaxH3ChainPlanModern|MieH3"]().build(
        plan_json="{}", plan_json_input=json.dumps(original), chain_policy=policy,
        run_name="offline-tela", generation_fingerprint="", width=960, height=544,
        encode_mode="video", crop="disabled", default_duration_seconds=5,
        default_steps=6, base_seed=17, segment_crf=18, video_blend_frames=0)[0]
    replay = json.loads(registry["MieH3TelaProductionPlan"]().export(native)[0])
    assert replay == original, path.name
print("Contract plans validated and preserved:", len(samples))
fixture = read(ADAPTER / "auto-red/auto-red.api.json")
target = read(ADAPTER / "contract/target-red-bean-references.production.json")
if legacy:
    validate_for_tela(product.plan, info)
else:
    from tela_production import validate_for_segments
    validate_for_segments(product.plan, info)
for actual, expected in zip(product.plan["shots"], target["shots"], strict=True):
    assert {**actual, "prompt": []} == {**expected, "prompt": []}, actual["id"]
library_dir = fixture["300"]["inputs"]["library_dir"]
# Compare with independently loaded originals and the exact legacy workflow crop rectangles.
expected = {}
for i, key in enumerate(("kitten", "lamb", "grandpa")):
    asset = registry["MieH3LoadAsset"]().load(**fixture[str(300+i)]["inputs"])
    c = fixture[str(320+i)]["inputs"]
    expected[key] = (asset[3][:, c["y"]:c["y"]+c["height"], c["x"]:c["x"]+c["width"]], asset[4])
expected["bakery_counter_B"] = (registry["LoadImage"]().load_image(**fixture["310"]["inputs"])[0], None)
if not legacy:
    from tela_production.segments import group_for
    from tela_production.preflight import check_origin
    raw, collection = registry["MieH3TelaScriptApplication"]().build(json.dumps(source), 192614, library_dir)
    assert json.loads(raw) == product.plan and check_origin(product.plan, collection, True)
    for shot in product.plan["shots"]:
        refs = shot["references"]
        group = group_for(shot, collection)
        for key, image in zip(refs["pictures"], group.get("reference_images", {}).values(), strict=True):
            assert torch.equal(expected[key][0], image), key
        voices = [group["reference_audio"]] if "reference_audio" in group else []
        voices.extend(group.get("additional_reference_audio", {}).values())
        for key, audio in zip(refs["voices"], voices, strict=True):
            assert torch.equal(expected[key][1]["waveform"], audio["waveform"]), key
            assert expected[key][1]["sample_rate"] == audio["sample_rate"]
    print("Segment V1 plan and per-shot media verified. No legacy Loop nodes. "
          "Run _mie_h3_segments_v9.py for first and second pass execution.")
    raise SystemExit(0)

calls, saved = [], []


def sample(model_type, samples, seed, prompt, start_from, **settings):
    shot = next(s for s in product.plan["shots"] if s["seed"] == seed)
    assert prompt == "\n".join(shot["prompt"]), shot["id"]
    refs = shot["references"]
    pictures = list((settings.get("reference_images") or {}).values())
    voices = loop.ordered_reference_audio(settings.get("reference_audio"), settings.get("additional_reference_audio"))
    if model_type == "Ref2VA":
        for key, image in zip(refs["pictures"], pictures, strict=True):
            assert torch.equal(expected[key][0], image), key
        for key, audio in zip(refs["voices"], voices, strict=True):
            assert torch.equal(expected[key][1]["waveform"], audio["waveform"]), key
            assert expected[key][1]["sample_rate"] == audio["sample_rate"]
    else:
        assert not pictures and not voices
    calls.append((model_type, shot["id"]))
    video, _ = loop.split_latents(samples)
    frames = loop.video_geometry(video)[2]
    assert frames == shot["length"]
    latent_audio = torch.zeros((1, 32, 2, frames*5//3))
    sound = {"sample_rate": 32000, "waveform": torch.zeros((1, 2, 800*(frames*5//3)))}
    return io.NodeOutput({"samples": video}, sound, None, {"samples": NestedTensor((video, latent_audio))})


class Decoder:
    def decode(self, latent):
        return torch.zeros((1, loop.video_geometry(latent)[-1], 2, 2, 3))


def upscale(cls, model, samples, width, height):
    v, a = loop.split_latents(samples)
    resized = torch.nn.functional.interpolate(v, size=(v.shape[2], height//16, width//16))
    return io.NodeOutput({"samples": NestedTensor((resized, a))})


def save(cls, video, **kwargs):
    comp = video.get_components()
    saved.append((len(comp.images), comp.audio["waveform"].shape[-1], float(comp.frame_rate)))
    return io.NodeOutput()


def verify(second_pass, api=None):
    graph = {k: copy.deepcopy(v) for k, v in fixture.items() if int(k) < 300}
    graph["42"] = {"class_type": "MieH3TelaScriptApplication", "inputs": {
        "application_json": json.dumps(source, ensure_ascii=False),
        "base_seed": 192614, "library_dir": library_dir}}
    graph["50"]["inputs"].update(width=64, height=32, plan="invalid fallback",
                                 plan_json_input=["42", 0], asset_collection=["42", 1])
    graph["51"]["inputs"].update(width=128, height=64, enable_second_pass=second_pass)
    if api:
        # Exercise the exact delivery graph with the original stage resolutions.
        delivery = read(api)
        assert delivery.keys() == graph.keys()
        assert all(delivery[k]["class_type"] == graph[k]["class_type"] for k in graph)
        assert delivery["50"]["inputs"]["plan_json_input"] == ["42", 0]
        assert delivery["50"]["inputs"]["asset_collection"] == ["42", 1]
        graph = delivery
    calls.clear()
    saved.clear()
    ok, reason, outputs, errors = asyncio.run(execution.validate_prompt("h3-tela", graph, None))
    assert ok, (reason, errors)
    server = SimpleNamespace(client_id=None, send_sync=lambda *a: None)
    executor = execution.PromptExecutor(server, execution.CacheType.CLASSIC, {"ram": 0, "ram_inactive": 0})
    executor.execute(graph, "h3-tela", execute_outputs=outputs)
    assert executor.success, str(executor.status_messages)[-500:]
    assert [s for mode, s in calls if mode == "Ref2VA"] == [s["id"] for s in product.plan["shots"]]
    assert len(calls) == (10 if second_pass else 5)
    assert saved == [(603, 804000, 24.0)], saved
    print("V9 CPU verified", "two-pass" if second_pass else "first-pass", len(calls), saved)


with (patch.object(loop, "sample_h3", sample),
      patch.object(registry["VAELoader"], "load_vae", lambda self, vae_name: (Decoder(),)),
      patch.object(registry["LatentUpscaleModelLoader"], "execute", classmethod(lambda cls, model_name: io.NodeOutput("test"))),
      patch.object(registry["MiniMaxH3LatentUpscaleWithModel"], "execute", classmethod(upscale)),
      patch.object(registry["SaveVideo"], "execute", classmethod(save))):
    verify(False)
    verify(True, API_FILE)
