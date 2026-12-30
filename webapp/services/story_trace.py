"""Local, bounded diagnostics for authoring, review and storyboard requests."""
import json
import logging
import re
import secrets
import sqlite3
import time
from contextlib import closing
from functools import wraps
from pathlib import Path

from flask import current_app, g, has_request_context, request

from webapp import config
from webapp.services import story_replay


def _db():
    root = config.SETTINGS_FILE.parent
    root.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(root / "story-diagnostics.sqlite3", timeout=.25)


def _initialize(db):
    # This database is diagnostic only. Keep existing rows on first upgrade.
    try:
        db.execute("PRAGMA journal_mode=WAL").fetchone()
    except sqlite3.OperationalError:
        pass  # Some filesystems only support the default journal.
    db.execute("CREATE TABLE IF NOT EXISTS story_steps (id INTEGER PRIMARY KEY, "
               "created TEXT DEFAULT CURRENT_TIMESTAMP, trace TEXT, stage TEXT, "
               "event TEXT, attempt INTEGER, elapsed_ms INTEGER, detail TEXT)")
    db.execute("CREATE INDEX IF NOT EXISTS story_trace_idx ON story_steps(trace,id)")
    db.execute("PRAGMA user_version=1")


def _failure(exc):
    # Use a source location instead of arbitrary model output, dialogue or URLs.
    tb = exc.__traceback__
    stack = []
    while tb:
        code = tb.tb_frame.f_code
        stack.append(f"{Path(code.co_filename).name}:{tb.tb_lineno}:{code.co_name}")
        if not tb.tb_next:
            break
        tb = tb.tb_next
    facts = {"error": type(exc).__name__, "site": stack[-1] if stack else ""}
    if isinstance(exc, TypeError):
        # Only Python's operator and built-in type names, never arbitrary exception text.
        operand = r"'(?:NoneType|int|float|bool|str|list|dict|tuple)'"
        if re.fullmatch(r"unsupported operand type\(s\) for [-+*/%]{1,2}: " + operand + " and " + operand, str(exc)):
            facts["reason"] = str(exc)
    if stack:
        facts["stack"] = stack[-6:]
    cause = exc.__cause__
    if isinstance(cause, json.JSONDecodeError):
        facts.update(json_line=cause.lineno, json_column=cause.colno, json_offset=cause.pos)
    # Only literal validation messages from our own code are safe to keep.
    # Interpolated errors can contain verbatim excerpts from the author's input.
    if tb and isinstance(exc, ValueError) and str(exc) in code.co_consts and (
            tb.tb_frame.f_globals.get("__name__", "").startswith(("webapp.services.", "mie_craft."))):
        facts["validation"] = str(exc)[:200]
    return facts


def current_attempt(stage):
    if has_request_context() and getattr(g, "story_stage", None) == stage:
        return g.story_attempt
    return 1


def record(stage, event="start", *, attempt=1, exc=None, **facts):
    if not has_request_context() or not getattr(g, "story_trace", None):
        return
    if stage == "review":
        stage = getattr(g, "review_kind", stage)
    now = time.monotonic()
    if event == "start":
        g.story_stage = stage
        g.story_step_time = now
        g.story_attempt = attempt
    if exc is not None:
        facts.update(_failure(exc))
    elapsed = int((now - g.story_start) * 1000)
    facts["step_ms"] = int((now - g.story_step_time) * 1000)
    detail = json.dumps(facts, ensure_ascii=False, separators=(",", ":"))
    if recording := getattr(g, "story_recording", None):
        recording["steps"].append(dict(stage=stage, event=event, attempt=attempt,
                                       elapsed_ms=elapsed, detail=facts))
    try:
        with closing(_db()) as db, db:
            if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                _initialize(db)
            cursor = db.execute("INSERT INTO story_steps(trace,stage,event,attempt,elapsed_ms,detail) "
                       "VALUES (?,?,?,?,?,?)", (g.story_trace,stage,event,attempt,elapsed,detail))
            if cursor.lastrowid % 100 == 0:
                db.execute("DELETE FROM story_steps WHERE id <= ?", (cursor.lastrowid - 5000,))
    except (OSError, sqlite3.Error):
        logging.getLogger(__name__).warning("Cannot store story step %s %s", g.story_trace, stage)
    if event in ("failed", "error", "retry", "ignored", "complete"):
        logging.getLogger(__name__).log(logging.INFO if event == "complete" else logging.WARNING,
                                      "story %s %s %s attempt=%s elapsed=%sms %s",
                                      g.story_trace, stage, event, attempt, elapsed, detail)


def handled_failure(exc):
    """Keep safe details when a route converts an exception to an HTTP response."""
    g.story_failure = _failure(exc)


def application_failure(action, exc):
    """Identify failed application steps without recording the script, assets or request body."""
    if action not in ("load", "save", "inspect", "confirm", "approve", "generate", "poll",
                      "repeat_seed", "restore_layout", "reference", "identities", "scene_design", "check_image"):
        action = "unknown"
    g.story_trace = secrets.token_hex(16)
    g.story_start = g.story_step_time = time.monotonic()
    record("application", "failed", action=action, exc=exc, http=400)
    return g.story_trace


def track(func):
    @wraps(func)
    def traced():
        data = request.get_json(silent=True)
        review = request.endpoint == "api_author_review"
        board = request.endpoint == "api_autodraft_script"
        if not isinstance(data, dict) or not (review or board or data.get("mode") in ("synopsis", "read_material")):
            return func()
        token = data.get("trace_id")
        g.story_trace = token if valid(token) else secrets.token_hex(16)
        g.story_start = time.monotonic()
        if not board and valid(data.get("replay_id")):
            story_replay.start(data)
        if review:
            g.review_kind = {"story": "review", "camera": "camera", "repair_actions": "repair",
                             "beat_edit": "beat_edit"}.get(data.get("stage"), "review") if isinstance(data.get("stage"), str) else "review"
        record("review_request" if review else "request", image=bool(data.get("image")), size=request.content_length,
               understand=data.get("phase") == "understand")
        try:
            response = current_app.make_response(func())
        except Exception as exc:
            record(g.story_stage, "failed", attempt=g.story_attempt, exc=exc)
            story_replay.finish()
            raise
        failed = response.status_code >= 400
        incomplete = review and response.is_json and response.get_json().get("incomplete")
        record(g.story_stage, "failed" if failed else "incomplete" if incomplete else "complete", attempt=g.story_attempt,
               http=response.status_code, **(getattr(g, "story_failure", {}) if failed else {}))
        story_replay.finish(response)
        response.headers["X-Story-Trace"] = g.story_trace
        if response.is_json and (incomplete or (failed and (review or board or valid(token)))):
            body = response.get_json()
            body["trace_id"] = g.story_trace
            response.set_data(current_app.json.dumps(body))
        return response
    return traced


def valid(token):
    return isinstance(token, str) and bool(re.fullmatch("[0-9a-f]{32}", token))


def progress(token):
    if not valid(token):
        return {}
    try:
        with closing(_db()) as db:
            row = db.execute("SELECT stage,attempt FROM story_steps WHERE trace=? "
                             "AND event='start' ORDER BY id DESC LIMIT 1", (token,)).fetchone()
            return {"stage":row[0], "attempt":row[1]} if row else {}
    except (OSError, sqlite3.Error):
        return {}
