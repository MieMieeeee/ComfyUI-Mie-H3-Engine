"""Character and scene assets: list, read, write, delete.

Everything goes through ``mie_craft.assets.library`` - the same
implementation the ComfyUI nodes use, so the web app and the plugin can
never drift apart. The web app adds only the two things the library
deliberately leaves out: turning an uploaded file into the bytes the
library stores (PNG for images, WAV for audio).

Two things to keep in mind:

  * ``plugin_root`` must be passed on every call. The library's default
    is the package's own parent directory, which for a pip-installed
    mie_craft is site-packages - the user's library would vanish.
  * The library writes audio as ``NN.wav``, so an uploaded MP3 has to be
    converted before it is handed over, or the file on disk lies about
    its contents.
"""

from __future__ import annotations

import io
import json
import os
import pathlib
import time

from mie_craft.assets import library as _library
from mie_craft.assets import script_asset as _script_asset

from webapp import config
from webapp.services import jsonfile, versions


def plugin_root() -> pathlib.Path:
    """The ComfyUI pack that owns the library."""
    return config.PLUGIN_ROOT


def library_dir() -> str:
    """The library root, as the library itself resolves it."""
    return _library.resolve_library_dir(
        os.environ.get("MIE_ASSET_LIBRARY") or str(plugin_root() / "asset_library"))


def _library_kwargs() -> dict:
    return {"plugin_root": plugin_root()}


# --------------------------------------------------------------------------- #
# listing
# --------------------------------------------------------------------------- #

def list_assets() -> dict:
    """Every character, scene and storyboard, with their counts.

    ``list_assets_payload`` never raises - it reports the problem in the
    payload - so a broken library still produces a page.
    """
    payload = _library.list_assets_payload(library_dir(), **_library_kwargs())
    payload = _script_asset.augment_assets_payload(payload, library_dir())
    payload["library_dir"] = library_dir()
    payload["broken"] = broken_assets()
    return payload


def broken_assets() -> dict:
    """The assets the library could not read, per kind.

    The library SKIPS a broken folder instead of listing it, so without
    this it would be invisible on the page - and impossible to delete,
    because the delete button lives on the asset it cannot open.
    """
    result = {}
    for kind, lister in (("character", _library.list_characters),
                          ("scene", _library.list_scenes)):
        try:
            report = lister(library_dir(), **_library_kwargs())
        except (ValueError, OSError):
            report = {}
        result[kind] = _skipped_rows(report.get("status", ""))
    try:
        boards = _script_asset.list_storyboards(library_dir())
    except (ValueError, OSError):
        boards = {}
    result["storyboard"] = _skipped_rows(boards.get("status", ""))
    return result


def _skipped_rows(status: str) -> list:
    """The library's skip report, as rows: [{name, error}, ...]."""
    rows = []
    for line in (status or "").splitlines():
        text = line.strip()
        if text.startswith("skipped ") and ": " in text:
            name, reason = text[len("skipped "):].split(": ", 1)
            rows.append({"name": name, "error": reason})
    return rows


def list_characters() -> list[str]:
    """The character names, as a list (the library returns a string)."""
    result = _library.list_characters(library_dir(), **_library_kwargs())
    return [n for n in result.get("names", "").splitlines() if n.strip()]


def list_scenes() -> list[str]:
    result = _library.list_scenes(library_dir(), **_library_kwargs())
    return [n for n in result.get("names", "").splitlines() if n.strip()]


def list_storyboards() -> list[str]:
    result = _script_asset.list_storyboards(library_dir())
    return [n for n in result.get("names", "").splitlines() if n.strip()]


# --------------------------------------------------------------------------- #
# one asset
# --------------------------------------------------------------------------- #

def _png_data_url(png_bytes: bytes) -> str:
    import base64
    return "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")


def _character_samples(name: str) -> list:
    return _library.character_audio_paths(library_dir(), name, **_library_kwargs())


def character_audio_file(name: str, index: int) -> pathlib.Path:
    """Resolve the selected clip in the same order as the asset preview."""
    if not name or pathlib.Path(name).name != name or name in (".", "..") or type(index) is not int or index < 0:
        raise ValueError("无效的声样引用")
    return _character_samples(name)[index]


def _audio_entries(name: str) -> list:
    """The character's audio files as playable entries.

    The bytes already come back from the loader, but the page needs a
    URL per clip; the files sit under <library>/<kind>s/<name>/audio/
    (legacy: next to the metadata) and the /library route serves them.
    Ordered like the core loader orders them, so sample 1 on the page
    is sample 1 to the engine.
    """
    import urllib.parse

    files = _character_samples(name)
    # Craft resolves junctions and Windows short names when locating clips.
    root = pathlib.Path(library_dir()).resolve()
    return [{"index": number, "ext": p.suffix.lstrip("."),
             "url": "/library/" + urllib.parse.quote(p.relative_to(root).as_posix()), "file": p.name}
            for number, p in enumerate(files, 1)]


def get_character(name: str) -> dict:
    """One character's metadata, its portrait and its audio clips."""
    data = _library.load_character(library_dir(), name, **_library_kwargs())
    images = data.get("png_bytes_list") or []
    audios = _audio_entries(name)
    return {
        "kind": "character",
        "description_pending": bool(data.get("description_pending")),
        "voice_description_pending": bool(data.get("voice_description_pending")),
        "identity_en": data.get("identity_en", ""),
        "name": data.get("name", name),
        "description": data.get("description", ""),
        "voice": data.get("voice", ""),
        "image_count": len(images),
        "audio_count": len(audios),
        "image": _png_data_url(images[0]) if images else "",
        "images": [_png_data_url(b) for b in images],
        "audios": audios,
        "audio_exts": data.get("audio_exts") or [],
    }


def get_scene(name: str) -> dict:
    """One scene's metadata and its picture."""
    data = _library.load_scene(library_dir(), name, **_library_kwargs())
    images = data.get("png_bytes_list") or []
    return {
        "kind": "scene",
        "environment_en": data.get("environment_en", ""),
        "description_pending": bool(data.get("description_pending")),
        "name": data.get("name", name),
        "description": data.get("description", ""),
        "ambience": data.get("ambience", ""),
        "image_count": len(images),
        "image": _png_data_url(images[0]) if images else "",
        "images": [_png_data_url(b) for b in images],
    }


def get_asset_meta(name: str, kind: str, asset_dir: str = "") -> dict:
    """The cheap metadata read - no image bytes.

    ``asset_dir`` names the library to read from; the workbench's own
    library is used when it is empty. The counts it returns (images,
    audio clips) are enough to answer "does this character have a voice
    sample" without encoding a single picture.
    """
    root = str(asset_dir or "").strip() or library_dir()
    return _library.read_asset_meta(root, name, kind, **_library_kwargs())


# --------------------------------------------------------------------------- #
# writing
# --------------------------------------------------------------------------- #

def to_png_bytes(raw: bytes) -> bytes:
    """Turn an uploaded image into PNG bytes.

    The library stores PNG and checks that all the frames of one asset
    share a resolution, so anything else has to be converted.
    """
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as img:
        img = img.convert("RGBA") if img.mode in ("P", "LA", "RGBA") else img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()


def to_wav_bytes(raw: bytes) -> bytes:
    """Turn an uploaded clip into WAV bytes.

    The library names the file ``NN.wav`` no matter what it is given, so
    an MP3 handed over as-is would be a lie on disk.
    """
    if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return raw
    try:
        import soundfile
    except ImportError:
        raise ValueError(
            "reading this audio format needs the soundfile package "
            "(pip install soundfile)")
    data, rate = soundfile.read(io.BytesIO(raw), dtype="float32", always_2d=False)
    if data.ndim > 1:
        data = data.mean(axis=1)
    buf = io.BytesIO()
    soundfile.write(buf, data, rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def save_character(name: str, description: str = None, voice: str = None,
                   image_raw: bytes = None, audio_raw: bytes = None,
                   on_exists: str = "upsert", expected_hash: str = None,
                   confirm_description: bool = False, identity_en: str = None,
                   confirm_voice: bool = False, voice_inferred: bool = False) -> dict:
    """Create or update a character.

    ``image_raw`` / ``audio_raw`` of None mean "keep what is on disk", so
    editing the description never drops the portrait.

    ``description`` / ``voice`` of None mean the same thing: keep what is
    on disk. The library requires both to be non-empty, so a caller that
    only wants to change one of them would otherwise have to read the
    asset first and send both back.
    """
    if description is None or voice is None:
        try:
            current = _library.load_character(library_dir(), name, **_library_kwargs())
        except (FileNotFoundError, ValueError):
            current = {}
        if description is None:
            description = current.get("description", "")
        if voice is None:
            voice = current.get("voice", "")
    if on_exists == "create":
        _refuse_existing("character", name)
    png_bytes = None
    if image_raw is not None:
        png_bytes = [to_png_bytes(image_raw)]
    wav_bytes = None
    if audio_raw is not None:
        wav_bytes = [to_wav_bytes(audio_raw)]
    kwargs = _library_kwargs()
    if confirm_description:
        kwargs["confirm_description"] = True
    if identity_en is not None:
        kwargs["identity_en"] = identity_en
    if confirm_voice:
        kwargs["confirm_voice"] = True
    if voice_inferred:
        kwargs["voice_inferred"] = True
    return _library.save_character(
        library_dir(), name, description, voice,
        png_bytes_list=png_bytes, wav_bytes_list=wav_bytes,
        expected_hash=expected_hash, **kwargs)


class AssetExistsError(FileExistsError):
    """A same-named asset is already in the library (F06).

    Raised only by the CREATE semantics - the caller meant to add
    something new, and the existing asset must not be touched before
    the author has decided what to do about the clash.
    """

    def __init__(self, kind: str, name: str, detail: dict):
        super().__init__(
            "%s「%s」已经存在" % ("角色" if kind == "character" else "场景", name))
        self.kind = kind
        self.name = name
        self.detail = detail


def _refuse_existing(kind: str, name: str) -> None:
    """Create semantics: a same-named asset is a decision, not a write."""
    folder = pathlib.Path(str(library_dir())) / (kind + "s") / name
    if folder.is_dir():
        try:
            detail = (get_character(name) if kind == "character"
                      else get_scene(name))
        except Exception:  # noqa: BLE001 - the clash is the fact
            detail = {}
        raise AssetExistsError(kind, name, detail)


def save_scene(name: str, description: str, ambience: str = None,
               image_raw: bytes = None, on_exists: str = "upsert",
               expected_hash: str = None, environment_en=None, confirm_description=False) -> dict:
    """Create or update a scene.

    ``ambience`` of None keeps the stored value; an empty string clears
    it. That is the library's convention, not the usual one.
    ``on_exists='create'`` refuses a same-named asset instead of
    overwriting it (F06): the new-and-save flows mean CREATE, and a
    silent overwrite loses the author's previous asset.
    """
    if on_exists == "create":
        _refuse_existing("scene", name)
    png_bytes = None
    if image_raw is not None:
        png_bytes = [to_png_bytes(image_raw)]
    return _library.save_scene(
        library_dir(), name, description, png_bytes_list=png_bytes,
        ambience=ambience, expected_hash=expected_hash, environment_en=environment_en,
        confirm_description=confirm_description, **_library_kwargs())


AssetConflictError = _library.AssetConflictError


def delete_character(name: str) -> dict:
    return _library.delete_character(library_dir(), name, **_library_kwargs())


def delete_scene(name: str) -> dict:
    return _library.delete_scene(library_dir(), name, **_library_kwargs())


# --------------------------------------------------------------------------- #
# script assets
# --------------------------------------------------------------------------- #

def unreadable_reason(name: str, reason: str) -> str:
    """Say what is actually wrong with a board, in a way to act on.

    "missing storyboard.json" on its own leaves the reader guessing. The
    folder is right there, so the message names what IS in it - a JSON
    file under another name is usually the very board that is wanted.
    """
    if "storyboard.json" not in str(reason):
        return str(reason)
    if "missing" not in str(reason) and "not found" not in str(reason):
        return str(reason)
    folder = pathlib.Path(library_dir()) / "storyboards" / name
    others = sorted(p.name for p in folder.glob("*.json")) if folder.is_dir() else []
    head = ("缺少 storyboard.json：引擎只读 <剧本名>/storyboard.json 这一个文件。")
    if not others:
        return head + "这个文件夹里也没有别的 json。"
    return head + ("这个文件夹里现在只有：%s —— 里面很可能就是这份剧本，"
                   "只是文件名不对。" % "、".join(others))


def get_storyboard(name: str) -> dict:
    """One script asset: its JSON, its preview and its requirements."""
    with versions._save_lock:
        return _get_storyboard(name)


def _get_storyboard(name: str) -> dict:
    try:
        cleaned, path = _script_asset.load_storyboard(library_dir(), name)
    except (FileNotFoundError, ValueError) as exc:
        raise ValueError(unreadable_reason(name, str(exc))) from exc
    meta = _script_asset.read_storyboard_meta(library_dir(), name)
    state = execution_state(name, cleaned)
    changes = execution_changes(name, cleaned)
    if changes and state in ("confirmed", "unknown"):
        state = "changed"
    return {
        "name": cleaned.get("name", name),
        "path": path,
        "version": cleaned.get("version"),
        "json": cleaned,
        "preview": _script_asset.storyboard_preview(cleaned),
        "requirements": meta.get("requirements") or [],
        "sections": meta.get("sections") or [],
        "source_hash": source_fingerprint(cleaned),
        "revision": versions.fingerprint(cleaned),
        "content_version": versions.content_version(name),
        "authoring": versions.authoring_for(name, cleaned),
        "execution_changes": changes,
        "execution_state": state,
        "execution_reason": execution_reason(state),
    }


# --------------------------------------------------------------------------- #
# the source / execution-mirror pair
# --------------------------------------------------------------------------- #

def source_fingerprint(script: dict) -> str:
    """A hash of everything the English execution mirror describes.

    The mirror is written by hand (or by a model), so nothing keeps it in
    step with the Chinese source it was made from. This hash is what
    tells the page that the source moved and the mirror did not.
    """
    import hashlib

    source = {
        "look": script.get("look") or "",
        "setting": script.get("setting") or "",
        "scene": script.get("scene") or "",
        "light": script.get("light") or "",
        "light_text": script.get("light_text") or "",
        "roles": [{
            "id": role.get("id"), "name": role.get("name"),
            "presence": role.get("presence"), "position": role.get("position"),
            "voice": role.get("voice"),
        } for role in script.get("roles") or []],
        "events": [{
            "id": event.get("id"), "type": event.get("type"),
            "character": event.get("character"), "text": event.get("text"),
            "language": event.get("language"),
        } for shot in script.get("shots") or []
            for event in shot.get("events") or []],
        "designs": script.get("character_designs") or {},
    }
    blob = json.dumps(source, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _sync_file() -> pathlib.Path:
    return config.SETTINGS_FILE.parent / "execution_sync.json"


def _load_sync() -> dict:
    try:
        data = json.loads(_sync_file().read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def confirm_execution(name: str, script: dict) -> dict:
    """Record that the mirror matches the source, as of now.

    The record is the app's own business: the contract has no room for
    it (the payload rejects unknown fields), and it belongs to the work
    session rather than to the asset.

    Two fingerprints are kept, because "confirmed" is a claim about a
    PAIR: the mirror was confirmed against this source, and it has not
    been touched since. The source hash says the first half; the mirror
    hash says the second.
    """
    data = _load_sync()
    data[name] = {"hash": source_fingerprint(script),
                  "execution_hash": execution_fingerprint(script),
                  "execution_basis": execution_parts(script),
                  "confirmed_at": time.time()}
    config.ensure_dirs()
    jsonfile.write_json(_sync_file(), data)
    return {"name": name, "confirmed": True}


def execution_fingerprint(script: dict) -> str:
    """A hash of the English mirror itself.

    Without it, a hand-edit of the English text after the confirmation
    would still read as "confirmed" - the confirmation says nothing
    about a text that was written after it.

    The optional keys are dropped when they are empty: the contract
    removes them on save, and a hash that changed because a key was
    dropped would report a stale mirror that is in fact current.
    """
    import hashlib

    execution = dict(script.get("execution") or {})
    for key in ("scene", "light", "character_designs"):
        if not execution.get(key):
            execution.pop(key, None)
    blob = json.dumps(execution, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def execution_parts(script):
    """Track mirror inputs separately from verbatim speech, cuts and scheduling."""
    parts = {key: script.get(key) for key in (
        "look", "setting", "scene", "light", "light_text", "roles", "character_designs")}
    for group, label in (("event_locations", "场景"), ("thought_staging", "心声")):
        for event_id, place in (script.get(group) or {}).items():
            parts[label + " " + event_id] = place
    for shot in script.get("shots", []):
        for event in shot.get("events", []):
            for key, label in (("during", "同步动作"), ("delivery", "语气")):
                if event.get(key):
                    parts[label + " " + event["id"]] = event[key]
            if event["type"] not in ("dialogue", "thought"):
                parts["动作 " + event["id"]] = event
    parts["英文执行描述"] = execution_fingerprint(script)
    return {k: versions.fingerprint(v) for k, v in parts.items()}


def _execution_basis(name, script):
    record = _load_sync().get(name) or {}
    basis = record.get("execution_basis")
    if not basis and record.get("hash"):
        # Old confirmations cannot identify individual fields. Keep any
        # outstanding review when copying a board, even across multiple copies.
        state = execution_state(name, script)
        if state != "confirmed":
            return {**execution_parts(script), execution_reason(state): "pending"}
        return execution_parts(script)
    if not basis:
        index = versions.read_index(name)
        basis = index.get("execution_basis")
        if not basis and len(index["items"]) > 1:
            basis = execution_parts(versions.read_version(name, index["items"][0]["number"]))
    return basis or execution_parts(script)


def copy_execution_basis(origin, target):
    """Resolve the server's baseline, never a client-supplied list of changed fields."""
    if not isinstance(origin, dict) or not isinstance(origin.get("name"), str) or not origin.get("revision"):
        raise ValueError("另存时需要原剧本名称和版本。")
    name = _library.validate_name(origin["name"])
    try:
        source, _ = _script_asset.load_storyboard(library_dir(), name)
    except (FileNotFoundError, ValueError):
        source = None
    if source is None or versions.fingerprint(source) != origin["revision"]:
        # Saving under a new name is the escape hatch for a stale local draft.
        # Keep the work, but do not silently certify the current pair.
        return {**execution_parts(target), "原剧本版本已变化，请核对副本": "pending"}
    return _execution_basis(name, source)


def execution_changes(name, script):
    basis = _execution_basis(name, script)
    current = execution_parts(script)
    labels = {"look": "画风", "setting": "环境", "scene": "场景", "light": "光照",
              "light_text": "光照说明", "roles": "人物", "character_designs": "外貌"}
    return [labels.get(k, k) for k in sorted(current.keys() | basis.keys())
            if current.get(k) != basis.get(k)]


def execution_state(name: str, script: dict) -> str:
    """How the English mirror stands against the Chinese source.

    ``confirmed`` - the mirror was confirmed against this source and
                    has not been touched since.
    ``changed``   - it was confirmed against an EARLIER source, so the
                    source moved and the mirror may not describe it.
    ``edited``    - the mirror was changed after the confirmation, so
                    what was confirmed is not what is there now.
    ``unknown``   - nobody ever confirmed it (every script written
                    before this feature existed).
    """
    record = _load_sync().get(name) or {}
    if not record.get("hash"):
        return "unknown"
    if record.get("execution_basis"):
        previous = dict(record["execution_basis"])
        current = execution_parts(script)
        previous.pop("英文执行描述", None)
        current.pop("英文执行描述", None)
        if previous != current:
            return "changed"
    elif record["hash"] != source_fingerprint(script):
        return "changed"
    confirmed_mirror = record.get("execution_hash")
    if confirmed_mirror and confirmed_mirror != execution_fingerprint(script):
        return "edited"
    return "confirmed"


def execution_reason(state: str) -> str:
    """What the state means, in words the reader can act on."""
    return {
        "confirmed": "英文镜像与当前中文设定一致。",
        "changed": "剧本有改动。请更新英文描述，或核对旧描述是否仍然适用。",
        "edited": "英文镜像在确认之后被改过，这次确认不再作数。",
        "unknown": "这份剧本的英文镜像还没有确认过。",
    }.get(state, "")


def save_storyboard(payload: dict, note: str = "", *,
                    create_only: bool = False, expected_revision=None, expected_current=None,
                    copy_from=None, authoring=None) -> dict:
    """Validate and write a script asset.

    The write goes through the version store: the copy that is being
    replaced is kept, so nothing that was ever saved is lost. ``note``
    says how this version came about ("AI 修订", "手工修改"), and it
    shows up in the version list.
    """
    result = versions.save_versioned(str(payload.get("name") or ""), payload,
                                     note=note, create_only=create_only, expected_revision=expected_revision,
                                     expected_current=expected_current, copy_from=copy_from, authoring=authoring)
    cleaned = result.get("json") or {}
    return {
        "name": cleaned.get("name", ""),
        "path": result.get("path", ""),
        "status": result.get("status", ""),
        "preview": _script_asset.storyboard_preview(cleaned),
        "content_version": result.get("content_version", 0),
        "authoring": versions.authoring_for(cleaned["name"], cleaned),
        "revision": versions.fingerprint(cleaned),
        "execution_changes": execution_changes(cleaned["name"], cleaned),
    }


def delete_storyboard(name: str, expected_revision=None, expected_current=None) -> dict:
    with versions._save_lock:
        if expected_revision is not None or expected_current is not None:
            versions.check_revision(name, expected_revision, expected_current)
        return _script_asset.delete_storyboard(library_dir(), name)


def list_storyboards_meta() -> list[dict]:
    """One light summary row per script asset, for the list view.

    Loads every board (they are small JSON files) so the list can show
    roles/shots/duration without a second request per selection. Boards
    the library skips (broken JSON, name mismatch) still get a row - with
    the reason - so they can be spotted in the list instead of silently
    vanishing from it.
    """
    result = _script_asset.list_storyboards(library_dir())
    rows = []
    for line in (result.get("status") or "").splitlines():
        text = line.strip()
        if text.startswith("skipped ") and ": " in text:
            name, reason = text[len("skipped "):].split(": ", 1)
            rows.append({"name": name, "error": unreadable_reason(name, reason)})
    for name in [n for n in result.get("names", "").splitlines() if n.strip()]:
        try:
            cleaned, _path = _script_asset.load_storyboard(library_dir(), name)
            number = versions.content_version(name)
        except (ValueError, OSError) as exc:
            rows.append({"name": name,
                         "error": unreadable_reason(name, str(exc))})
            continue
        rows.append({
            "name": name,
            "roles": len(cleaned.get("roles", [])),
            "shots": len(cleaned.get("shots", [])),
            "duration_seconds": cleaned.get("target_duration_seconds"),
            "audio_mode": cleaned.get("audio_mode", "generated"),
            # 这一份剧本现在到第几版（内容版本，不是渲染次数）。
            "content_version": number,
        })
    return rows


def validate_storyboard(payload: dict, *, slow_events=()) -> dict:
    """Check a script asset without writing it.

    Returns the errors and the render-risk warnings separately: an error
    means the contract rejects it, a warning means it will render but
    something is tight.

    The warnings come with their classification (how serious, what to
    call it, what to do about it): the page shows what the server says
    instead of working the labels out again in the browser.
    """
    from mie_craft.script import contract
    from webapp.services import warnings as warning_service
    try:
        cleaned = contract.validate_v2(payload)
        versions.check_storyboard_execution(cleaned)
    except ValueError as exc:
        result = {"ok": False, "errors": [str(exc)], "warnings": []}
        result.update(warning_service.summary([]))
        return result
    from webapp.services.production_review import review
    report = review(cleaned, include_delivery=True, slow_events=slow_events)
    warnings = report["warnings"]
    result = {"ok": True, "errors": [], "warnings": warnings,
              "review_notes": report["notes"], "delivered_frames": report["delivered_frames"],
              "delivery": report.get("delivery"),
              "json": cleaned}
    result.update(warning_service.summary(warnings))
    return result
