"""Immutable, untrimmed H3 segment files and content-addressed take manifests."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

FORMAT = "mie.h3.segment.v1"


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def tensor_id(tensor):
    import torch
    data = tensor.detach().cpu().contiguous()
    result = hashlib.sha256(str((tuple(data.shape), data.dtype)).encode())
    result.update(memoryview(data.reshape(-1).view(torch.uint8).numpy()).cast("B"))
    return result.hexdigest()


def root():
    import folder_paths
    return Path(folder_paths.get_output_directory()) / "mie_h3" / "segment-v1"


def path(key, suffix):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("Expected a 64-character H3 version ID")
    return root() / (key + suffix)


def publish(dest, writer, *, exclusive=False):
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, suffix=".partial")
    os.close(fd)
    try:
        writer(Path(tmp))
        if exclusive:
            # Atomic no-replace publication. An old manifest may still own dest
            # even when its request index was removed.
            if os.name == "nt":
                os.rename(tmp, dest)  # fails if present, including on exFAT
            else:
                os.link(tmp, dest)
        else:
            os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)


def file_id(file):
    hasher = hashlib.sha256()
    with file.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def check(record, tensors, rate):
    frames = record["shot"]["length"]
    v, a, pcm = (tensors[k] for k in ("video", "audio_latent", "pcm"))
    expected = (1, 24, 2 + 5 * ((frames - 5) // 17), record["height"] // 16, record["width"] // 16)
    # Mie-Tela <= 0.18.1 used floor. New takes use Tela's nearest 40 Hz tick.
    ticks = (frames * 5 // 3, round(frames / 24 * 40))
    if (tuple(v.shape) != expected or tuple(a.shape[:3]) != (1, 32, 2)
            or a.ndim != 4 or a.shape[-1] not in ticks):
        raise ValueError(f"Unexpected AV geometry {v.shape}, {a.shape} for {expected}")
    if (type(rate) is not int or rate <= 0 or pcm.ndim != 3 or pcm.shape[0] != 1
            or pcm.shape[1] not in (1, 2) or abs(pcm.shape[2] - frames * rate / 24) > rate / 24
            or any(not t.is_floating_point() for t in (v, a, pcm))):
        raise ValueError("Expected untrimmed H3 PCM matching the segment duration")


def save(record, av, audio):
    from safetensors.torch import save_file
    video, sound = av["samples"].tensors
    data = dict(video=video, audio_latent=sound, pcm=audio["waveform"])
    rate = audio["sample_rate"]
    check(record, data, rate)
    data = {k: t.detach().cpu().contiguous() for k, t in data.items()}
    key = digest(record)
    dest = path(key, ".safetensors")
    if path(key, ".json").exists():
        raise ValueError("This H3 segment is already published. Select a new revision to resample.")
    meta = dict(key=key, rate=str(rate), format=FORMAT)
    blob = key
    if dest.exists():
        blob = digest([key, uuid.uuid4().hex])
        dest = path(blob, ".safetensors")
    publish(dest, lambda p: save_file(data, str(p), metadata=meta), exclusive=True)
    entry = dict(key=key, sha256=file_id(dest), pcm=tensor_id(data["pcm"]), rate=rate)
    if blob != key:
        entry["blob"] = blob
    publish(path(key, ".json"), lambda p: p.write_text(encode(entry), "utf8"), exclusive=True)
    return entry


def verify(entry):
    dest = path(entry.get("blob", entry["key"]), ".safetensors")
    if file_id(dest) != entry["sha256"]:
        raise ValueError(f"Corrupt H3 segment {dest.name}")
    return dest


def load(record, entry):
    from safetensors import safe_open
    from comfy.nested_tensor import NestedTensor
    if digest(record) != entry["key"]:
        raise ValueError("H3 segment belongs to a different shot or version")
    with safe_open(str(verify(entry)), framework="pt", device="cpu") as f:
        meta = f.metadata()
        if meta != dict(key=entry["key"], rate=str(entry["rate"]), format=FORMAT):
            raise ValueError("H3 segment metadata mismatch")
        data = {name: f.get_tensor(name) for name in f.keys()}
    check(record, data, entry["rate"])
    if tensor_id(data["pcm"]) != entry["pcm"]:
        raise ValueError("H3 segment PCM mismatch")
    return ({"samples": NestedTensor((data["video"], data["audio_latent"]))},
            {"waveform": data["pcm"], "sample_rate": entry["rate"]})


def lookup(record):
    key = digest(record)
    index = path(key, ".json")
    if not index.exists():
        return None
    entry = json.loads(index.read_text("utf8"))
    if entry["key"] != key:
        raise ValueError("H3 cache index mismatch")
    verify(entry)
    return entry


def complete(items):
    manifest = {"format": FORMAT, "items": items}
    version = digest(manifest)
    publish(path(version, ".take.json"), lambda p: p.write_text(encode(manifest), "utf8"))
    return version


def read(version):
    manifest = json.loads(path(version, ".take.json").read_text("utf8"))
    if digest(manifest) != version or manifest["format"] != FORMAT:
        raise ValueError("H3 take version mismatch")
    return manifest["items"]
