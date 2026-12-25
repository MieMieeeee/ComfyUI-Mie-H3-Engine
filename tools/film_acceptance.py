"""Export or score an offline viewing checklist. Never edit render history."""
import argparse
import json
from pathlib import Path


def assess(job, review=None):
    params = job["params"]
    frozen = params.get("acceptance")
    if not frozen or not frozen.get("items") or frozen["plan_sha256"] != params["plan_sha256"]:
        raise ValueError("该任务没有匹配的验收清单，不能判为通过。")
    report = dict(job_id=job["job_id"], plan_sha256=frozen["plan_sha256"],
                  render=job["status"], items=[dict(i) for i in frozen["items"]])
    if review is not None:
        if any(report[k] != review.get(k) for k in ("job_id", "plan_sha256")):
            raise ValueError("验收记录与任务不匹配。")
        for original, mark in zip(report["items"], review["items"], strict=True):
            if any(original[k] != mark.get(k) for k in ("kind", "text")):
                raise ValueError("核对项已变化。")
            status = mark["status"]
            note = mark.get("evidence", "").strip()
            if status not in ("pass", "fail", "pending") or (status != "pending" and not note):
                raise ValueError("请为通过或失败的项目注明观察依据。")
            original.update(status=status, evidence=note)
    states = {item["status"] for item in report["items"]}
    report["film"] = "fail" if "fail" in states else (
        "pass" if states == {"pass"} and job["status"] == "success" else "pending")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jobs", type=Path)
    parser.add_argument("job_id")
    parser.add_argument("--review", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        data = json.loads(args.jobs.read_text("utf-8-sig"))
        rows = data if isinstance(data, list) else data.get("jobs", []) + data.get("archived", [])
        job = next((r for r in rows if r["job_id"] == args.job_id), None)
        if not job:
            parser.error("找不到该任务。")
        report = assess(job, json.loads(args.review.read_text("utf-8-sig")) if args.review else None)
        with args.out.open("x", encoding="utf8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.error(str(exc))
    print(report["render"], report["film"])


if __name__ == "__main__":
    main()
