"""List private local recordings, show edits, or replay parsed replies without calling a model."""
import argparse
import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


CASE_DIR = Path.home() / ".mie-h3" / "story-regressions"


class MissingAnswer(Exception):
    pass


def _draft_answers(answers):
    """Adapt recordings made before direction and timing moved into cast/events."""
    from copy import deepcopy
    items = deepcopy(answers)
    for old, stage, field in (("direction", "cast", "direction"), ("beats", "events", "timing")):
        extra = [item for item in items if item["stage"] == old]
        target = next((item["data"] for item in reversed(items) if item["stage"] == stage), None)
        if extra and isinstance(target, dict) and field not in target:
            target[field] = extra[-1]["data"]
            # The former beats request returned a complete schedule, never a delta.
            if old == "beats" and isinstance(target[field], dict):
                target[field]["retime"] = True
            items = [item for item in items if item["stage"] != old]
    # An old critique that caused a rewrite is not equivalent to the first draft.
    if not any(item["stage"] == "revise" for item in items):
        items = [item for item in items if item["stage"] != "audit"]
    return items


def verify(entry):
    """Re-run application logic only. No provider, web server, credentials or media required."""
    from webapp.services import author_review, autodraft, beat_edit, intake, story_outline

    if "result" not in entry or entry.get("partial") or entry["result"].get("incomplete"):
        raise MissingAnswer("记录不完整")
    from copy import deepcopy
    inputs = deepcopy(entry["request"])
    answers = iter(_draft_answers(entry["answers"]) if entry["kind"] == "synopsis" else entry["answers"])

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
            result = intake.storyboard_chat(messages, image, synopsis=True, arrange_beats=bool(inputs.get("arrange_beats")))
        elif kind == "story":
            result = author_review.story(current, messages)
        elif kind == "keep_review":
            result = author_review.keep_review(current, inputs.get("choice"))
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


def _check_steps(cases):
    if not isinstance(cases, list) or not cases:
        raise ValueError("没有可回归的创作步骤")
    for number, entry in enumerate(cases, 1):
        # Do not print private input, provider replies or exception text in test logs.
        try:
            if verify(entry):
                continue
            error = "与预期结果不一致"
        except Exception as exc:
            error = type(exc).__name__
        raise ValueError(f"第 {number} 步（{entry['kind']}）{error}")


def check_case(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != "story-regression-v1":
        raise ValueError("无法识别的剧情回归文件")
    _check_steps(data.get("cases"))


def freeze(name, entries, *, retry_at=None):
    """Pin a reviewed session locally. Do not copy the database or its diagnostics."""
    from webapp.services.story_replay import _clean

    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", name):
        raise ValueError("用例名称请使用英文字母或数字开头，仅含字母、数字、短横线和下划线")
    cases = []
    for item in entries:
        if item["kind"] == "ui":
            continue
        if (item.get("partial") or item.get("status") != 200 or "result" not in item
                or item["result"].get("incomplete")):
            raise ValueError(f"第 {len(cases)+1} 步记录不完整，不能作为通过基线")
        cases.append(_clean({k: item[k] for k in ("kind", "request", "answers", "result")}))
    if retry_at is not None:
        if not 1 <= retry_at < len(cases):
            raise ValueError("复核步骤后必须有新答复")
        old, new = cases[retry_at-1:retry_at+1]
        if (old["kind"] != "story" or new["kind"] != "story" or old["request"] != new["request"]
                or not old["answers"] or not new["answers"]):
            raise ValueError("只能合并连续两次相同请求的剧情审稿")
        try:
            verify(old)
        except MissingAnswer:
            # Assert both the rejected reply followed by a correction AND a clean first attempt.
            cases[retry_at-1] = dict(new, answers=old["answers"] + new["answers"])
        else:
            raise ValueError("旧答复没有触发复核，不能替换原预期")
    _check_steps(cases)
    CASE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = CASE_DIR / (name + ".json")
    content = json.dumps(dict(format="story-regression-v1", cases=cases), ensure_ascii=False)
    with path.open("x", encoding="utf-8") as output:
        output.write(content)
    return path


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
        if data is None:
            yield f"助手回复格式无效 {stage} #{answer['attempt']}"
            continue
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
    parser.add_argument("--freeze", metavar="NAME", help="将已人工核对的会话留作本机回归，含明文，长期保存")
    parser.add_argument("--retry-at", type=int, metavar="N", help="第 N 步被拒的审稿答复用下一次同请求的结果复核，跳过 UI 记录计数")
    args = parser.parse_args()
    if args.retry_at is not None and not args.freeze:
        parser.error("--retry-at 需配合 --freeze 使用")
    if args.freeze is not None and (not args.prefix or args.history or args.json or args.verify):
        parser.error("--freeze 需要指定一个会话，请与其他查看模式分开运行")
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
    if args.freeze is not None:
        try:
            path = freeze(args.freeze, [entry for _, entry in entries], retry_at=args.retry_at)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(f"本机私有回归文件已验证并保存至 {path}。含明文，请勿提交或上传。")
        return 0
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
