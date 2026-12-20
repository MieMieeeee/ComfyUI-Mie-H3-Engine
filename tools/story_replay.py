"""List private local recordings, show edits, or replay parsed replies without calling a model."""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class MissingAnswer(Exception):
    pass


def verify(entry):
    """Re-run application logic only. No provider, web server, credentials or media required."""
    from webapp.services import author_review, autodraft, beat_edit, intake, story_outline

    if "result" not in entry or entry.get("partial") or entry["result"].get("incomplete"):
        raise MissingAnswer("记录不完整")
    from copy import deepcopy
    inputs = deepcopy(entry["request"])
    answers = iter(entry["answers"])

    class Tape:
        def invoke(self, *args, **kwargs):
            item = next(answers, None)
            if item is None:
                raise MissingAnswer("缺少对应的模型回复")
            return json.dumps(item["data"], ensure_ascii=False)

    messages = inputs.get("messages")
    image = "recorded-image" if inputs["has_image"] else None
    current = inputs.get("outline")
    kind = entry["kind"]
    # Offline only. Patch both connector factories, including nested timing and audit calls.
    tape = Tape()
    with patch.object(autodraft, "_connector", return_value=tape), \
         patch.object(intake, "_connector", return_value=tape), \
         patch.object(story_outline, "check_image_data_url", return_value=None):
        if kind == "read_material":
            result = dict(image_text=story_outline.read_material(tape, image))
        elif kind == "understand":
            result = story_outline.understand(tape, messages, image)
        elif kind == "synopsis":
            result = intake.storyboard_chat(messages, image, synopsis=True)
            if inputs.get("arrange_beats") and result.get("outline") and not result.get("line_edit"):
                result["outline"] = beat_edit.arrange(result["outline"], messages)
        elif kind == "story":
            result = author_review.story(current, messages)
        elif kind == "edit_line":
            result = author_review.edit_line(current, inputs.get("choice"))
        elif kind == "confirm_reading":
            result = author_review.confirm_reading(current, inputs.get("choice"))
        elif kind == "repair_actions":
            result = author_review.repair_actions(current, inputs.get("instruction"), messages)
        elif kind == "beat_edit":
            result = beat_edit.edit(current, inputs.get("change"))
        else:
            raise MissingAnswer("此步骤没有重放入口")
    from webapp.services.story_replay import _RESULT
    actual = json.loads(json.dumps({k: v for k, v in result.items() if k in _RESULT}))
    return next(answers, None) is None and actual == entry["result"]


def rows(db, prefix):
    if not 6 <= len(prefix) <= 32 or any(c not in "0123456789abcdef" for c in prefix):
        raise ValueError("请输入至少六位的对话号或排查编号")
    matches = db.execute("SELECT DISTINCT session FROM replay WHERE session LIKE ? OR trace LIKE ?",
                         (prefix+"%", prefix+"%")).fetchall()
    if len(matches) != 1:
        raise ValueError("找不到唯一的对话，请核对编号")
    for created, payload in db.execute("SELECT datetime(created,'localtime'),payload FROM replay "
                                       "WHERE session=? ORDER BY id", matches[0]):
        yield created, json.loads(payload)


def timeline(item):
    if item["kind"] == "ui":
        yield f"第 {item['version']} 版 · {item['action']} {item.get('items', [])}"
        return
    if item.get("partial"):
        yield "记录不完整"
        return
    request, result = item["request"], item.get("result", {})
    history = request.get("messages") or []
    if history and history[-1].get("role") == "user":
        yield "作者要求  " + history[-1].get("content", "")
    if request.get("instruction") or request.get("choice") or request.get("change"):
        yield str(request.get("instruction") or request.get("choice") or request.get("change"))
    before = request.get("outline") or (history[-2].get("outline") if len(history)>1 else {}) or {}
    after = result.get("outline")
    if reading := (result.get("material") or (after or {}).get("intent")):
        old = before.get("intent", {}).get("lines", [])
        lines = reading.get("lines", [])
        yield f"发言清单  {len(old)} → {len(lines)}"
        for sign, source, other in (("-", old, lines), ("+", lines, old)):
            for line in source:
                if line not in other:
                    yield f"{sign} {line.get('id')} {line.get('speaker')} {line.get('text')}"
    for answer in item["answers"]:
        stage, data = answer["stage"], answer["data"]
        if stage == "understand" and "line_edit" in data:
            yield f"助手定位 #{answer['attempt']}  {data['line_edit']}"
        if stage in ("events", "revise") and "changes" in data:
            yield f"助手提议 {stage} #{answer['attempt']}  {data['changes']}"
    if after:
        from difflib import unified_diff
        def events(outline):
            return [json.dumps(event, ensure_ascii=False, sort_keys=True) for event in outline["events"]]
        changes = list(unified_diff(events(before or {"events":[]}), events(after), n=0, lineterm=""))
        yield from changes[2:] or ["事件未改变"]
        for key in ("roles", "setting", "scenes", "event_beats", "cut_before"):
            if before.get(key) != after.get(key):
                yield f"{key}  {before.get(key)} → {after.get(key)}"
    for check in result.get("checks", []):
        yield f"{check.get('status')} {check.get('location','')} {check.get('note','')} {check.get('fix','')}"
    for step in item["steps"]:
        if step["event"] in ("failed", "retry", "ignored", "invalid_reference", "invalid_anchor",
                             "order_satisfied", "incomplete"):
            yield f"{step['stage']} #{step['attempt']} {step['event']} {step['detail']}"


def _readonly_uri(path):
    # SQLite rejects file://server/share as a non-local URI authority.
    # Keep UNC paths in the path component and preserve percent encoding.
    uri = path.as_uri()
    if uri.startswith("file://") and not uri.startswith("file:///"):
        uri = "file:////" + uri[len("file://"):]
    return uri + "?mode=ro"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--history", type=Path, help="只读查看浏览器导出的改稿记录")
    parser.add_argument("prefix", nargs="?", help="对话号或排查编号前缀")
    parser.add_argument("--verify", action="store_true", help="离线重算，逐项核对结果")
    parser.add_argument("--json", action="store_true", help="输出完整记录，含敏感正文")
    args = parser.parse_args()
    if args.history:
        if args.db or args.verify or args.json or args.prefix:
            parser.error("浏览器导出只含版本快照，请单独使用 --history。")
        try:
            history = json.loads(args.history.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        if not isinstance(history, dict) or history.get("format") != "story-versions-v1" or not isinstance(history.get("versions"), list):
            parser.error("文件不是工作台导出的剧情版本。")
        prior = {}
        for version in history["versions"]:
            print("第", version["version"], "版", version.get("instruction", ""))
            result = dict(version.get("review") or {}, outline=version.get("outline"), material=version.get("reading"))
            for line in timeline(dict(kind="snapshot", request={"outline":prior}, result=result, answers=[], steps=[])):
                print(" ", line)
            prior = version.get("outline") or {}
        return 0
    if not args.db:
        from webapp import config
        args.db = config.SETTINGS_FILE.parent / "story-replay.sqlite3"
    failures = 0
    try:
        with closing(sqlite3.connect(_readonly_uri(args.db.resolve()), uri=True)) as db:
            if not args.prefix:
                for session, last, count in db.execute("SELECT session,datetime(max(created),'localtime'),count(*) "
                                                      "FROM replay GROUP BY session ORDER BY max(id) DESC"):
                    print(last, session[:12], count)
                return 0
            entries = list(rows(db, args.prefix.lower()))
    except (sqlite3.Error, ValueError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps([dict(created=dt, **entry) for dt, entry in entries], ensure_ascii=False, indent=2))
        return 0
    for dt, entry in entries:
        print(dt, entry["kind"], entry["trace"][:12], entry.get("status", ""),
              entry.get("build", ""), entry.get("model", ""))
        for line in timeline(entry):
            print(" ", line)
        if args.verify and entry["kind"] != "ui":
            try:
                ok = verify(entry)
                print("  一致" if ok else "  结果不一致")
                failures += int(not ok)
            except Exception as exc:
                failures += 1
                print("  无法复现", type(exc).__name__, str(exc)[:160])
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
