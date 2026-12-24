"""Real browser and configured text model. Use an isolated library for save/reload."""

import json
import os
from pathlib import Path
from urllib.parse import quote

import pytest

BASE = os.environ.get("MIE_H3_LIVE_URL", "").rstrip("/")
pytestmark = pytest.mark.skipif(
    not BASE or os.getenv("MIE_H3_ISOLATED_REVISION_TESTS") != "1",
    reason="requires an isolated live workbench",
)
PHONE = ["你每次骂我的时候你考虑过我的感受吗？", "我考虑你了呀", "我都不用方言，怕你听不懂", "哈？"]
WHY = "为什么明明是喝酒的地方要叫做夜店呢？而睡觉的地方要叫做酒店呢？\n为什么明明是太阳晒我们，却要叫我们晒太阳呢？\n熬夜对身体不好，健身对身体好，那熬夜健身呢？ \u200b\u200b\u200b\u200b\n过期的老鼠药是没毒了还是更毒了？\n在去自首的路上被抓了，算自首吗？"
BENZ = "“你一个月玩手游充多少？“我…我充200多…”“你看见楼下停的那辆奔驰了吗？”“奔驰怎么了…我打游戏我开心！而且我不充钱我也攒不出一台奔驰呀！”..............................“不是，我是说那辆奔驰的车主…人家一个月充1W…”"
CASES = {
    "call": (
        "客厅里人物A、人物B面对面说话。仅保留以下四句对白，逐字保留，不加动作。\n"
        + "\n".join(f"人物{n}：{text}" for n, text in zip("ABBA", PHONE)),
        [
            "改成两人在不同的家里拿着手机打电话。人物A先在自己家说第一句，接着切到人物B家。不要让两人在同一间房里。",
            "人物B在自己家说第二、三句，解释不用方言时切为特写。保留全部四句台词。",
            "按刚才的方案。最后一句哈？时才用叠化进入左右分屏，左侧保留人物B，右侧人物A拿着手机愣住后回应。台词、顺序不变。",
        ],
    ),
    "benz": (BENZ, ["保留两个人对视一秒的动作，不要加对白。", "只在最后揭底的那句对白之前切至特写。"]),
    "questions": (
        WHY,
        ["五个问题都要保留，始终一个人面对镜头。", "只把第3段提问之前的动作换成打着哈欠做弯举。"],
    ),
}


@pytest.mark.parametrize("case", list(CASES))
def test_discussion_to_application(case, tmp_path):
    from playwright.sync_api import sync_playwright

    first, changes = CASES[case]
    dest = Path(os.environ.get("MIE_H3_ACCEPTANCE_DIR", tmp_path))
    dest.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1480, "height": 960})
        page.set_default_timeout(170000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/scripts?chat=1")
        assert not page.evaluate("localStorage.getItem('mie-script-chat:v1')")
        composer = page.get_by_label("给剧本助手留言")

        def button(label):
            return page.get_by_role("button", name=label, exact=True)

        def submit(label, endpoint, stamp):
            with page.expect_response(lambda r: r.url.endswith("/api/scripts/" + endpoint)) as res:
                button(label).click()
            data = res.value.json()
            (dest / f"{case}-{stamp}.json").write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8"
            )
            assert res.value.ok, data.get("error")
            return data, res.value.request.post_data_json

        def lines(board):
            return [e["text"] for s in board["shots"] for e in s["events"] if e["type"] == "dialogue"]

        composer.fill(first)
        submit("生成剧情", "chat", "outline")
        base, _ = submit("先看分镜，调整拍法", "auto", "first")
        if case == "call":
            composer.fill("只增加镜头调度，第二句中近景，第三、四句特写。保留四句原话，人物和场景完全不变。")
            cuts, _ = submit("生成修改建议", "auto", "camera")
            assert lines(cuts["json"]) == lines(base["json"])
            assert any(s.get("camera_cuts") for s in cuts["json"]["shots"])
            button("采纳修改").click()
        button("返回剧情").click()
        story_change = {"call": "改为两人在各自家中手持手机打电话。最后一句人物A先愣住再回应。保留四句原话。",
                        "questions": changes[-1], "benz": changes[0]}[case]
        composer.fill(story_change)
        submit("修改剧情", "chat", "story-change")
        changed, _ = submit("先看分镜，调整拍法", "auto", "rebuilt")
        assert lines(changed["json"]) == lines(base["json"])
        camera_changes = {
            "call": ["先单拍人物A说第一句，再单拍人物B说第二、三句。",
                     "最后一句才用叠化进入左右分屏，左侧人物B，右侧人物A。只调整画面，表演不变。"],
            "benz": [changes[-1]], "questions": ["只把第三句提问切为特写。"],
        }[case]
        for n, turn in enumerate(camera_changes):
            composer.fill(turn)
            submit("先讨论", "chat", f"talk{n}")
        page.reload(wait_until="networkidle")
        result, req = submit("生成修改建议", "auto", "revised")
        assert len(req["discussion"]["turns"]) == len(camera_changes) * 2
        if case == "call":
            composer.fill("保持已有分屏和切镜，只在第三句前切为特写。")
            result, _ = submit("生成修改建议", "auto", "insert")
        asset = result["json"]
        assert lines(asset) == lines(base["json"])
        events = [e for s in asset["shots"] for e in s["events"]]
        actions = [e for e in events if e["type"] != "dialogue"]
        assert set(asset["execution"]["directions"]) == {e["id"] for e in actions}
        if case == "call":
            places = [asset["event_locations"][e["id"]] for e in events if e["type"] == "dialogue"]
            assert lines(asset) == PHONE and len(asset["shots"]) == 3
            assert len(places) == 4 and places[0]["name"] != places[1]["name"] == places[2]["name"]
            assert [set(p["blocking"]) for p in places[:3]] == [{"人物A"}, {"人物B"}, {"人物B"}]
            assert not any(p.get("split") for p in places[:3])
            assert any(c["framing"] == "close_up" for c in asset["shots"][1].get("camera_cuts", []))
            assert places[-1]["split"] == {"left": "人物B", "right": "人物A"}
            assert places[-1]["transition"] == "dissolve"
            assert all(e["type"] == "action" for e in actions)
            assert "画外对白" not in page.locator(".writing-review").inner_text()
            assert (
                "分屏" in page.locator(".writing-diff").first.inner_text()
                or "分屏" in page.locator(".writing-review").inner_text()
            )
        if case == "benz":
            assert any("对视" in e["text"] or "沉默" in e["text"] for e in actions)
            assert any(c["framing"] == "close_up" for s in asset["shots"] for c in s.get("camera_cuts", []))
        if case == "questions":
            assert len(lines(asset)) == 5 and len(actions) == 5 and "哈欠" in actions[2]["text"]
            before = [e for s in changed["json"]["shots"] for e in s["events"] if e["type"] == "action"]
            assert actions == before
        page.locator(".script-chat-preview .writing-review").screenshot(path=dest / f"{case}-diff.png")
        button("采纳修改").click()
        name = "讨论验收-" + case
        page.get_by_label("剧本名称", exact=True).fill(name)
        with page.expect_response(
            lambda r: r.request.method == "POST" and r.url.endswith("/api/scripts")
        ) as saved:
            button("保存剧本资产").click()
        assert saved.value.ok, saved.value.text()[:260]
        board = page.request.get(BASE + "/api/scripts/" + quote(name)).json()["json"]
        assert lines(board) == lines(asset)
        assert board.get("event_locations") == asset.get("event_locations")
        page.goto(BASE + "/apply?script=" + quote(name), wait_until="networkidle")
        with page.expect_response(
            lambda r: r.request.method == "POST" and "script-applications" in r.url
        ) as conf:
            page.locator(".studio-menu summary").click()
            button("确认制作方案").click()
        assert conf.value.ok, conf.value.text()[:320]
        with page.expect_response(lambda r: "preview=1" in r.url) as preview:
            page.locator(".studio-menu summary").click()
            button("核对逐幕用料").click()
        assert preview.value.ok, preview.value.text()[:320]
        audit = preview.value.json()["audit"]
        assert [e["text"] for act in audit for e in act["lines"]] == lines(asset)
        assert not errors, errors
        browser.close()
