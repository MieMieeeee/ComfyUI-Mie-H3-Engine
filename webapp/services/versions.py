"""The versions of a script.

This is about the CONTENT of a script: the copy you are editing, the
one before it, the one before that. It is not about how many times a
script was rendered - that counter lives in ``history.py`` and numbers
the renders of a script, not the script.

Where the versions live
-----------------------

Next to the script itself::

    <library>/storyboards/<name>/
        storyboard.json      <- the current version (the engine reads this one)
        versions/
            index.json       <- the list: which version is current, and what each was
            0001.json        <- one version, whole and unchanged

The engine only ever reads ``<name>/storyboard.json``; it never looks
inside the folder, so a ``versions/`` subdirectory is invisible to it
and the script keeps loading exactly as before. The version metadata
cannot go inside ``storyboard.json`` either: the contract rejects
unknown top-level fields.

The rule
--------

**Saving always makes a new version; an old version is never touched.**
A version's content is written the moment it becomes the current one,
so the copy that is being replaced is already on disk before the
replacement happens. Restoring an old version does not move a pointer
back: it saves that content as a new version, so the history only ever
grows and the current version always has the highest number.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import threading
import time

from mie_craft.assets import script_asset as _script_asset
from mie_craft.script import contract, review

from webapp.services.jsonfile import write_json as _write_json


class StoryboardExistsError(ValueError):
    """A new storyboard would replace an existing asset."""


_save_lock = threading.RLock()


class RevisionConflict(ValueError):
    pass


def check_revision(name, expected):
    live = _read_json(live_path(_resolve_name(name)))
    if not isinstance(live, dict) or expected != fingerprint(contract.validate_v2(live)):
        raise RevisionConflict("剧本已在别处修改，请保留当前编辑并重新打开最新版本。")

#: The folder inside a script's own directory.
VERSIONS_DIRNAME = "versions"
#: The file inside that folder that lists the versions.
INDEX_FILENAME = "index.json"


# --------------------------------------------------------------------------- #
# paths
# --------------------------------------------------------------------------- #

def _library_dir() -> pathlib.Path:
    """Where the asset library lives (the same place the engine reads)."""
    from webapp.services import library
    return pathlib.Path(library.library_dir())


def _resolve_name(name: str) -> str:
    """The directory name the engine will actually use.

    It matches an existing folder without regard to case, so the
    versions of a script live in the same folder as the script itself.
    """
    base = _library_dir() / "storyboards"
    if base.is_dir():
        folded = str(name).casefold()
        for entry in base.iterdir():
            if entry.is_dir() and entry.name.casefold() == folded:
                return entry.name
    return str(name)


def script_dir(name: str) -> pathlib.Path:
    """The folder that holds one script."""
    return _library_dir() / "storyboards" / name


def live_path(name: str) -> pathlib.Path:
    """The file the engine reads: the current version."""
    return script_dir(name) / "storyboard.json"


def versions_dir(name: str) -> pathlib.Path:
    """The folder that holds the version history of one script."""
    return script_dir(name) / VERSIONS_DIRNAME


def index_path(name: str) -> pathlib.Path:
    return versions_dir(name) / INDEX_FILENAME


def version_path(name: str, number: int) -> pathlib.Path:
    return versions_dir(name) / ("%04d.json" % int(number))


# --------------------------------------------------------------------------- #
# reading
# --------------------------------------------------------------------------- #

def fingerprint(board: dict) -> str:
    """A short hash of a whole board: "has this content changed?"."""
    blob = json.dumps(board, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _read_json(path: pathlib.Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _mtime(path: pathlib.Path) -> str:
    """When a file was last written, in a form a person can read."""
    try:
        stamp = path.stat().st_mtime
    except OSError:
        stamp = time.time()
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp))


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def read_index(name: str) -> dict:
    with _save_lock:
        pending = versions_dir(name) / "pending.json"
        if pending.is_file():
            intent = _read_json(pending)
            if not isinstance(intent, dict) or not intent.get("items"):
                raise ValueError("剧本版本记录不完整，请检查版本目录。")
            digest = intent["items"][-1]["hash"]
            if fingerprint(_read_json(live_path(name))) == digest:
                if fingerprint(_read_json(version_path(name, intent["current"]))) != digest:
                    raise ValueError("剧本快照与当前正文不符，无法恢复版本。")
                _write_json(index_path(name), intent)
            # When the live file never changed the previous index still applies.
            pending.unlink(missing_ok=True)
        return _read_index(name)


def _read_index(name: str) -> dict:
    """The version list of one script.

    A script that was never edited through the app has no index: it is
    still one version - the one on disk.
    """
    index = _read_json(index_path(name))
    if isinstance(index, dict) and isinstance(index.get("items"), list):
        return index
    live = live_path(name)
    if not live.is_file():
        return {"current": 0, "items": []}
    return {"current": 1, "items": [{
        "number": 1,
        "time": _mtime(live),
        "note": "（还没有历史）",
        "hash": "",
        "current": True,
    }]}


def list_versions(name: str) -> dict:
    """Every version of one script, newest first."""
    index = read_index(name)
    current = int(index.get("current") or 0)
    items = []
    for item in index.get("items") or []:
        number = int(item.get("number") or 0)
        items.append({
            "number": number,
            "time": item.get("time") or "",
            "note": item.get("note") or "",
            "hash": item.get("hash") or "",
            "current": number == current,
        })
    items.sort(key=lambda row: row["number"], reverse=True)
    return {"current": current, "items": items}


def read_version(name: str, number: int) -> dict:
    """One version's board, exactly as it was saved."""
    with _save_lock:
        index = read_index(name)
        row = next((r for r in index["items"] if r["number"] == number), None)
        if row is None:
            raise FileNotFoundError("版本 %s 不在了。" % number)
        board = _read_json(version_path(name, number))
        if not isinstance(board, dict) and number == index["current"]:
            board = _read_json(live_path(name))
        if not isinstance(board, dict):
            raise FileNotFoundError("版本 %s 不在了。" % number)
        if row.get("hash") and fingerprint(board) != row["hash"]:
            raise ValueError("版本 %s 的快照与索引不符，已停止恢复。" % number)
        return board


def count_versions(name: str) -> int:
    """How many versions this script has (used in the delete warning)."""
    return len(list_versions(name)["items"])


def content_version(name: str) -> int:
    """Which version of this script is current (0 when there is none)."""
    return int(read_index(name).get("current") or 0)


# --------------------------------------------------------------------------- #
# the version numbers
# --------------------------------------------------------------------------- #

def _next_number(name: str, index: dict) -> int:
    """The next version number.

    It never reuses a number: not even one that was deleted, and not
    even one that is on the disk but missing from the index (a save
    that died halfway through).
    """
    highest = 0
    for item in index.get("items") or []:
        highest = max(highest, int(item.get("number") or 0))
    folder = versions_dir(name)
    if folder.is_dir():
        for entry in folder.glob("*.json"):
            if entry.name == INDEX_FILENAME:
                continue
            if entry.stem.isdigit():
                highest = max(highest, int(entry.stem))
    return highest + 1


# --------------------------------------------------------------------------- #
# saving
# --------------------------------------------------------------------------- #

def check_storyboard_execution(cleaned: dict) -> None:
    # Older Craft releases can still open and save their own v2 assets.
    check = getattr(review, "check_execution_grounding", None)
    if check:
        check(cleaned)


def authoring_for(name, board, number=None):
    """Only expose notes from the matching saved snapshot, never a stale index."""
    index = read_index(name)
    version = number if number is not None else index.get("current")
    row = next((v for v in index.get("items", []) if v["number"] == version), {})
    return row.get("authoring", {}) if row.get("hash") == fingerprint(board) else {}


def _authoring(data, board):
    """Keep evidence and review notes outside the portable Craft V2 document."""
    from . import material, shot_pairs
    if not isinstance(data, dict):
        raise ValueError("创作依据格式无效")
    result = {}
    if data.get("intent"):
        intent = material.checked(data["intent"])
        result["intent"] = {k:intent[k] for k in ("lines","directives","version","kept_reviews","viewpoint","identity_cues") if k in intent}
    speech = {e["id"] for s in board["shots"] for e in s["events"] if e["type"] == "dialogue"}
    slow = data.get("slow_events", [])
    if not isinstance(slow,list) or any(not isinstance(e,str) or e not in speech for e in slow):
        raise ValueError("慢速发言必须指向本版的对白。")
    if slow:
        result["slow_events"] = sorted(set(slow))
    if pairs := shot_pairs.clean(board, data.get("shot_pairs")):
        result["shot_pairs"] = pairs
    review = data.get("camera")
    if review is not None:
        if not isinstance(review, dict):
            raise ValueError("分镜核对记录格式无效")
        notes = []
        checks = review.get("checks", [])
        if not isinstance(checks, list) or len(checks) > 3:
            raise ValueError("请核对分镜建议数量。")
        for row in checks:
            shot = row.get("shot") if isinstance(row,dict) else None
            if type(shot) is not int or not 1 <= shot <= len(board["shots"]):
                raise ValueError("分镜建议与当前稿不匹配。")
            notes.append(dict(shot=shot, note=str(row.get("note",""))[:600], fix=str(row.get("fix",""))[:300]))
        result["camera"] = dict(checks=notes, incomplete=bool(review.get("incomplete")))
    return result


def save_versioned(name: str, payload: dict, note: str = "", *,
                   create_only: bool = False, restore: bool = False, expected_revision=None,
                   copy_from=None, authoring=None) -> dict:
    cleaned = contract.validate_v2(payload)
    if not restore:
        check_storyboard_execution(cleaned)
    with _save_lock:
        if expected_revision is not None:
            check_revision(cleaned["name"], expected_revision)
        return _save_versioned(name, cleaned, note, create_only, copy_from, authoring)


def _save_versioned(name: str, cleaned: dict, note: str, create_only: bool, copy_from, authoring=None) -> dict:
    """Save a board as a new version of a script.

    The order matters. The version file is written before the live
    file is replaced, so the copy that is being replaced is already on
    disk when the replacement happens; and the index is written last,
    so it only ever points at a version that really is the live one.
    Nothing that was ever saved can be lost by a crash in between.
    """
    name = _resolve_name(cleaned.get("name") or name)
    target = live_path(name)
    if target.exists() and not target.is_file():
        # 那个名字被一个文件占着：让引擎去报这个错，别在这里建文件夹。
        raise ValueError("%s 已经被一个文件占着了，存不进去。" % name)
    existed = target.is_file()
    if create_only and existed:
        raise StoryboardExistsError("已有同名剧本「%s」。" % name)
    live = _read_json(target)
    index = read_index(name)

    # The very first save of a script that already exists on disk: its
    # content becomes version 1 before it is replaced.
    if not index_path(name).is_file() and isinstance(live, dict):
        _write_json(version_path(name, 1), live)
        index = {"current": 1, "items": [{
            "number": 1, "time": _mtime(live_path(name)),
            "note": "旧版本", "hash": fingerprint(live),
        }]}

    # Keep this even when the earliest snapshot is pruned.
    if "execution_basis" not in index:
        from webapp.services.library import copy_execution_basis, execution_parts
        if not existed and copy_from is not None:
            index["execution_basis"] = copy_execution_basis(copy_from, cleaned)
        else:
            index["execution_basis"] = execution_parts(live or cleaned)
    digest = fingerprint(cleaned)
    current = int(index.get("current") or 0)
    previous = authoring_for(name, live) if isinstance(live, dict) else {}
    if authoring is None:
        # Preserve evidence across camera-only edits, never reuse an outdated review.
        def story(doc):
            return (doc.get("roles"), [e for s in doc.get("shots", []) for e in s["events"]],
                    doc.get("thought_staging"), doc.get("event_locations"))
        authoring = previous if live and story(live) == story(cleaned) else {}
        if authoring and fingerprint(live) != digest:
            authoring = {k:v for k,v in authoring.items() if k != "camera"}
            if "shot_pairs" in authoring:
                from . import shot_pairs
                pairs = shot_pairs.clean(cleaned, authoring.pop("shot_pairs"))
                if pairs:
                    authoring["shot_pairs"] = pairs
    else:
        authoring = _authoring(authoring, cleaned)
    if isinstance(live, dict) and fingerprint(live) == digest and authoring == previous:
        # Nothing changed: no new version, no new number.
        return {"name": cleaned.get("name", name), "path": str(live_path(name)),
                "status": "unchanged", "content_version": current,
                "changed": False, "json": cleaned}

    number = _next_number(name, index)
    _write_json(version_path(name, number), cleaned)
    index.setdefault("items", []).append({
        "number": number, "time": _now(), "note": note or "保存",
        "hash": digest,
        **({"authoring": authoring} if authoring else {}),
    })
    index["current"] = number
    pending = versions_dir(name) / "pending.json"
    _write_json(pending, index)

    # The live file is the engine's business: it validates and writes
    # it atomically, exactly where the engine expects to find it.
    # The status is worked out here: the version file above has already
    # created the folder, so the engine would call a brand new script
    # "overwritten".
    _, path, _engine_status = _script_asset.save_storyboard(_library_dir(), cleaned)
    status = "overwritten" if existed else "created"

    _write_json(index_path(name), index)
    pending.unlink(missing_ok=True)
    return {"name": cleaned.get("name", name), "path": path, "status": status,
            "content_version": number, "changed": True, "json": cleaned}


def restore_version(name: str, number: int, expected_revision=None) -> dict:
    """Make an old version the current one - as a NEW version.

    The history only grows: the copy that is current now is not
    touched, and what comes back is a new version on top of it.
    """
    board = read_version(name, number)
    result = save_versioned(name, board, note="恢复自版本 %s" % number, restore=True,
                            expected_revision=expected_revision, authoring=authoring_for(name,board,number))
    result["json"] = board
    return result


def delete_version(name: str, number: int) -> dict:
    with _save_lock:
        return _delete_version(name, number)


def _delete_version(name: str, number: int) -> dict:
    """Throw an archived version away.

    The current version is not deletable this way: deleting it would
    mean deleting the script.
    """
    index = read_index(name)
    current = int(index.get("current") or 0)
    if int(number) == current:
        raise ValueError("当前版本不能这样删：删它等于删掉这份剧本。")
    path = version_path(name, number)
    if not path.is_file():
        raise FileNotFoundError("版本 %s 不在了。" % number)
    path.unlink()
    index["items"] = [item for item in index.get("items") or []
                       if int(item.get("number") or 0) != int(number)]
    _write_json(index_path(name), index)
    return {"ok": True, "content_version": current}
