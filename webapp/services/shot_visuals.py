"""Approved image bindings for one immutable version of a storyboard."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading

from PIL import Image, ImageOps

from webapp import config
from webapp.services.intake import MAX_DECODED_PIXELS
from webapp.services.jsonfile import write_json

PURPOSES = ("composition", "first_frame", "last_frame")
IMAGE_FOLDER = "mie_shot_visuals"
_IMAGE = re.compile(r"mie_shot_visuals/[0-9a-f]{64}\.png\Z")
_LOCK = threading.Lock()


class SheetConflict(ValueError):
    """The script or saved sheet moved while the editor was open."""


def _digest(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def shot_ids(board: dict) -> list[str]:
    return [shot.get("id") or f"scene_{i:02d}"
            for i, shot in enumerate(board.get("shots") or [], 1)]


def board_hash(board: dict) -> str:
    return _digest(board)


def image_path(ref: str) -> Path:
    if not isinstance(ref, str) or not _IMAGE.fullmatch(ref):
        raise ValueError("分镜图引用无效，请重新导入图片")
    return config.COMFYUI_ROOT / "input" / ref


def import_image(stream) -> str:
    try:
        with Image.open(stream) as image:
            if image.format not in ("PNG", "JPEG", "WEBP") or getattr(image, "is_animated", False):
                raise ValueError("请导入单张 PNG、JPEG 或 WebP 图片")
            if image.width * image.height > MAX_DECODED_PIXELS:
                raise ValueError(f"分镜图超过 {MAX_DECODED_PIXELS // 10000} 万像素")
            pixels = ImageOps.exif_transpose(image).convert("RGBA")
            pixels.info.clear()
            normalized = io.BytesIO()
            pixels.save(normalized, format="PNG")
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("分镜图无法解码，请选择有效的静态图片") from exc
    content = normalized.getvalue()
    ref = f"{IMAGE_FOLDER}/{hashlib.sha256(content).hexdigest()}.png"
    dest = image_path(ref)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        fd, name = tempfile.mkstemp(dir=dest.parent, prefix=".import-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
            os.replace(name, dest)
        finally:
            Path(name).unlink(missing_ok=True)
    return ref


def validate(selections, shot_ids) -> dict:
    if selections is None:
        return {}
    if not isinstance(selections, dict):
        raise ValueError("分镜图选择必须是按镜号索引的对象")
    normalized = {}
    available = set(shot_ids)
    for sid, bindings in selections.items():
        if sid not in available:
            raise ValueError(f"剧本中找不到分镜 {sid}")
        if not isinstance(bindings, dict) or set(bindings) - set(PURPOSES):
            raise ValueError(f"分镜 {sid} 包含无效的图片用途")
        known = {}
        for purpose, ref in bindings.items():
            if not image_path(ref).is_file():
                raise ValueError(f"分镜 {sid} 的图片已丢失，请重新导入")
            known[purpose] = ref
        if known:
            normalized[sid] = known
    return normalized


def _sheet_path(script_name, script_hash):
    return config.SETTINGS_FILE.parent / "shot_visuals" / _digest(script_name) / (script_hash + ".json")


def sheet(board: dict, script_name: str | None = None) -> dict:
    script_hash = board_hash(board)
    path = _sheet_path(script_name or board.get("name", ""), script_hash)
    bindings = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {"board_hash": script_hash, "revision": _digest(bindings), "shot_visuals": bindings}


def confirm(board: dict, request_data: dict, script_name: str | None = None) -> dict:
    if not isinstance(request_data.get("shot_visuals"), dict):
        raise ValueError("分镜图选择应为对象，清空时提交空对象")
    bindings = validate(request_data["shot_visuals"], shot_ids(board))
    with _LOCK:
        current = sheet(board, script_name)
        if request_data.get("board_hash") != current["board_hash"]:
            raise SheetConflict("剧本已修订，请重新打开制作页核对分镜")
        if request_data.get("revision") != current["revision"]:
            raise SheetConflict("分镜图已在其他窗口更新，请重新读取后选择")
        write_json(_sheet_path(script_name or board.get("name", ""), current["board_hash"]), bindings)
        return dict(current, revision=_digest(bindings), shot_visuals=bindings)
