"""Resolve the compiler's media instructions in ComfyUI, outside Production JSON."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path


def _source(entry, kind, library_dir, input_dir, cache):
    src = entry["source"]
    index = src.get("index", 0)
    if type(index) is not int or index < 0:
        raise ValueError("index must be a nonnegative integer")
    if src["kind"] in ("character", "scene"):
        from mie_craft.assets import library

        name = src.get("name")
        if not isinstance(name, str) or not name.strip() or kind == "videos":
            raise ValueError("invalid library source")
        key = src["kind"], name
        if key not in cache:
            loader = library.load_character if key[0] == "character" else library.load_scene
            cache[key] = loader(library_dir, name)
        field = "png_bytes_list" if kind == "pictures" else "audio_bytes_list"
        data = cache[key].get(field) or []
        if index >= len(data):
            raise ValueError(f"{name}: missing {field}[{index}]")
        return data[index]
    expected = {"pictures": "input_image", "videos": "input_video", "voices": "input_audio"}[kind]
    if src["kind"] != expected or index:
        raise ValueError(f"expected {expected} with no index")
    ref = src.get("ref")
    if not isinstance(ref, str) or not ref or ":" in ref or ref.startswith(("/", "\\")):
        raise ValueError("expected a path relative to ComfyUI input")
    root = Path(input_dir).resolve()
    path = (root / ref).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"missing file or path outside ComfyUI input: {ref}")
    return path.read_bytes()


def _picture(data, options):
    import numpy as np
    import torch
    from PIL import Image

    if options.keys() - {"crop"}:
        raise ValueError(f"unsupported picture preprocessing {list(options)}")
    with Image.open(io.BytesIO(data)) as image:
        if "crop" in options:
            c = options["crop"]
            if not isinstance(c, dict) or set(c) != {"x", "y", "width", "height"}:
                raise ValueError("crop needs x, y, width and height")
            x, y, w, h = (c[k] for k in ("x", "y", "width", "height"))
            if (not all(type(n) is int for n in (x, y, w, h)) or min(x, y) < 0
                    or min(w, h) < 1 or x+w > image.width or y+h > image.height):
                raise ValueError(f"crop {c} is outside image {image.size}")
            image = image.crop((x, y, x+w, y+h))
        return torch.from_numpy(np.asarray(image.convert("RGB"), dtype=np.float32) / 255).unsqueeze(0)


def _video(data, options):
    import av
    import numpy as np
    import torch

    if options.keys() - {"include_audio"} or options.get("include_audio"):
        raise ValueError("only silent visual reference video is supported")
    with av.open(io.BytesIO(data)) as container:
        if container.streams.audio:
            raise ValueError("prepare a silent reference video without original audio")
        if not container.streams.video or container.streams.video[0].average_rate != 24:
            raise ValueError("provide a visual reference video at 24 fps")
        frames = [frame.to_ndarray(format="rgb24") for frame in container.decode(video=0)]
    if len(frames) < 5:
        raise ValueError("expected at least 5 frames")
    return torch.from_numpy(np.stack(frames)).float().div_(255)


def media_hash(data, options):
    from .takes import digest
    return digest([hashlib.sha256(data).hexdigest(), options])


def asset_collection(production, library_dir, input_dir, decode_audio, *, fingerprint=False):
    """Load once per (type, ID). The plan, source bytes and selected crops form cache identity."""
    import json

    digest = hashlib.sha256()
    cache = {}
    result = {"version": 1, "pictures": {}, "voices": {}, "videos": {}}
    if fingerprint:
        digest.update(json.dumps([production.plan, production.assets], sort_keys=True).encode())
    for kind, entries in production.assets.items():
        for key, entry in entries.items():
            try:
                data = _source(entry, kind, library_dir, input_dir, cache)
                if "media_sha256" in entry and media_hash(data, entry["preprocess"]) != entry["media_sha256"]:
                    raise ValueError("执行端素材或裁切与确认时不一致，请核对原文件后重新确认")
                if fingerprint:
                    digest.update(hashlib.sha256(data).digest())
                    continue
                options = entry["preprocess"]
                if kind == "pictures":
                    media = _picture(data, options)
                elif kind == "voices":
                    if options:
                        raise ValueError(f"unsupported audio preprocessing {list(options)}")
                    media = decode_audio(data)
                else:
                    media = _video(data, options)
                result[kind][key] = media
            except (OSError, ValueError, IndexError, RuntimeError) as exc:
                raise ValueError(f"asset_collection.{kind}.{key}: {exc}") from exc
    return digest.hexdigest() if fingerprint else result
