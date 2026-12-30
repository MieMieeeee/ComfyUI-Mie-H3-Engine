"""Private, short-lived authoring recordings. No HTTP reader or raw provider traffic."""
import json
import logging
import os
import sqlite3
from contextlib import closing

from flask import current_app, g, has_request_context

from webapp import config


KEEP = 200
MAX_BYTES = 1024 * 1024
_FIELDS = ("mode", "phase", "arrange_beats", "stage", "outline", "choice", "instruction", "change")
_TURN = ("role", "content", "image_text", "image_correction", "reading", "performance", "outline", "actionRepair", "reuse_cast", "use_source")
_RESULT = ("reply", "image_text", "image_correction", "line_edit", "material", "outline", "stage", "incomplete", "reuse_cast",
           "review_warning", "checks", "speech", "evidence", "warning", "decision", "use_source")
_PRIVATE = {"image", "image_url", "base64", "authorization", "password", "secret", "token",
            "api_key", "apikey", "access_token", "headers", "api_base", "endpoint"}
_ACTIONS = {"speech_unchanged", "speech_blank", "speech_written", "suggestion_written",
            "undo", "proposal_accepted", "proposal_dismissed"}


def enabled():
    return os.environ.get("MIE_STORY_REPLAY", "1") != "0"


def _select(data, keys):
    return {k: data[k] for k in keys if k in data}


def _clean(value):
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if k.casefold() not in _PRIVATE}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, str) and ";base64," in value.lower():
        return "[media omitted]"
    return value


def start(data):
    if not enabled():
        return
    kind = data.get("stage") or data.get("phase") or data.get("mode")
    if kind not in ("story", "beat_edit", "confirm_reading", "repair_actions", "edit_line", "keep_review",
                    "synopsis", "read_material", "understand"):
        return
    inputs = _select(data, _FIELDS)
    inputs["has_image"] = bool(data.get("image"))
    turns = data.get("messages")
    if isinstance(turns, list):
        inputs["messages"] = [_select(t, _TURN) for t in turns[-42:] if isinstance(t, dict)]
    try:
        # Freeze before parsing. Some edit handlers update the input in place.
        snapshot = json.loads(json.dumps(inputs, ensure_ascii=False))
        g.story_recording = dict(session=data["replay_id"], trace=g.story_trace, kind=kind,
                                 build=current_app.jinja_env.globals.get("app_version","dev"),
                                 request=snapshot, answers=[], steps=[])
    except (ValueError, TypeError, RecursionError):
        logging.getLogger(__name__).warning("Cannot start story recording %s", g.story_trace)


def model_name(name):
    if has_request_context() and (item := getattr(g, "story_recording", None)):
        if isinstance(name, str) and len(name) <= 160 and "://" not in name:
            item["model"] = name


def answer(stage, attempt, data):
    if has_request_context() and (item := getattr(g, "story_recording", None)):
        try:
            item["answers"].append(dict(stage=stage, attempt=attempt, data=json.loads(json.dumps(data))))
        except (ValueError, TypeError, RecursionError):
            item["partial"] = True


def finish(response=None):
    item = getattr(g, "story_recording", None)
    if not item:
        return
    item["status"] = response.status_code if response is not None else 500
    if item["status"] < 400 and response.is_json:
        body = response.get_json(silent=True)
        if isinstance(body, dict):
            item["result"] = _select(body, _RESULT)
    _save(item)


def interaction(session, data):
    action, version = data.get("action"), data.get("version")
    items = data.get("items", [])
    if not isinstance(items, list) or len(items)>80 or any(type(n) is not int or not 0 <= n <= 10000 for n in items):
        return False
    if not isinstance(action, str) or action not in _ACTIONS or type(version) is not int or not 0 <= version <= 10000:
        return False
    if enabled():
        _save(dict(session=session, trace="", kind="ui", action=action, version=version, items=items))
    return True


def _save(item):
    try:
        payload = json.dumps(_clean(item), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(payload.encode("utf-8")) > MAX_BYTES:
            payload = json.dumps(dict(_select(item, ("trace", "session", "kind", "status", "build")), partial=True))
        root = config.SETTINGS_FILE.parent
        root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(root / "story-replay.sqlite3", timeout=.25)) as db, db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version < 2:
                try:
                    db.execute("PRAGMA journal_mode=WAL").fetchone()
                    target = 2
                except sqlite3.OperationalError:
                    target = 1  # Retry the migration after transient contention.
            if not version:
                db.execute("CREATE TABLE IF NOT EXISTS replay (id INTEGER PRIMARY KEY, "
                           "created TEXT DEFAULT CURRENT_TIMESTAMP, session TEXT, trace TEXT, payload TEXT)")
            if version < 2:
                db.execute(f"PRAGMA user_version={target}")
            db.execute("PRAGMA secure_delete=ON")
            cursor = db.execute("INSERT INTO replay(session,trace,payload) VALUES (?,?,?)",
                                (item["session"], item["trace"], payload))
            db.execute("DELETE FROM replay WHERE id<=? OR created<datetime('now','-3 days')",
                       (cursor.lastrowid - KEEP,))
    except (OSError, sqlite3.Error, TypeError, ValueError, RecursionError):
        logging.getLogger(__name__).warning("Cannot save story recording %s", item["trace"])
