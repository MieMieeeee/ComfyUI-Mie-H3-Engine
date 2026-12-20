"""Opt-in acceptance. Every scenario uses a new browser context, the original material and the real LLM."""
import json
import os
from pathlib import Path

import pytest


BASE = os.environ.get("MIE_H3_LIVE_URL", "").rstrip("/")
pytestmark = pytest.mark.skipif(not BASE, reason="requires a selected live workbench")


@pytest.mark.parametrize("sample", ["same-1", "same-2", "same-3", "wrong-speaker"])
def test_live_review_consistency(sample):
    """Repeat the same thought scene, then change only the final speaker."""
    from urllib.request import Request, urlopen
    from test_author_review import counter_story

    source = """顾客正在点餐。插队大姐挤到柜台前。
插队大姐：两个红豆派 快点我赶时间
服务员：不好意思 是这位女士先来的 请您排队
插队大姐退到顾客身后。切到顾客的幻想，顾客皱眉，心想「直接全买走」。回到柜台。
顾客：红豆派还有几个
服务员：九十五个"""
    board = counter_story()
    if sample == "wrong-speaker":
        board["events"][-1]["actor"] = "插队大姐"
    body = dict(stage="story", outline=board, messages=[
        dict(role="user", content=source), dict(role="assistant", outline=board)])
    req = Request(BASE+"/api/scripts/review", data=json.dumps(body).encode(),
                  headers={"Content-Type":"application/json"})
    with urlopen(req, timeout=300) as response:
        review = json.load(response)
    assert review["stage"] == "story" and not review.get("incomplete") and review["checks"]
    findings = [(c["location"], c["status"]) for c in review["checks"] if c["status"] in ("issue", "ask")]
    assert findings == ([("第 3 幕第 2 条", "issue")] if sample == "wrong-speaker" else [])


@pytest.mark.parametrize("case", ["red-bean-image", "breakfast", "unnamed-pair", "voiceover", "locations", "same-line", "silent", "english"])
def test_author_from_empty_browser(case):
    from playwright.sync_api import sync_playwright
    from webapp.services.intake import _first_person

    image = os.environ.get("MIE_H3_PIE_IMAGE")
    if case == "red-bean-image" and not image:
        pytest.skip("set MIE_H3_PIE_IMAGE to the original joke screenshot")
    materials = {
        "locations": ("只有阿禾和小林。镜头从面包店柜台切到站台，再切回同一个面包店柜台。"
                      "柜台前阿禾说“开门了。”站台上小林说“车来了。”回到柜台阿禾说“等你。”按这个顺序逐字保留。",
                      "只将小林的台词改成“车到了。”，三个场景段落和其他台词保持原样。"),
        "voiceover": ("门口，小雨闭着嘴看向门牌，心想：“我记得。”用留在现实的画外心声。阿禾听不到。随后阿禾开口说：“到了。”",
                      "只把小雨的心声改为“就是这里。”继续用现实画面的闭口画外心声。"),
        "red-bean-image": ("根据图片创作，保留原故事、数字和原台词。",
                           "去掉大姐窜到前面和后退排队这两个动作，保留她催两个红豆派和服务员的提醒。"
                           "把点餐者要买光的想法表达为她的心声；听见九十五个时，再加她先犯愁、后想到回敬办法的内心戏。"
                           "两段都切入她的幻想，在幻想中特写开口，然后切回柜台原站位。角色名称保持原样。"),
        "same-line": ("阿岚推开木门，说：“收到。”小唐合上地图，也说：“收到。”最后两人关灯。请逐字保留两句台词。",
                      "只把小唐的第二个“收到。”改为“明早见。”阿岚的台词和双方的其他动作保持原样。"),
        "silent": ("无声短剧。小岚修好了门铃，阿禾按三次都没响。始终在场的爷爷举起耳塞。三人全程不说话。",
                   "仅把耳塞改为一块写着静音的牌子，还是爷爷举起它。"),
        "breakfast": ("3月18日晚，张某约刘某到出租屋喝酒，期间刘某感慨有钱人太多，张某随即说“不如出去弄点钱”，刘某马上响应。\n"
                      "解放路监控显示：3月19日凌晨5点16分，张某和刘某的早餐摊支起来了。\n"
                      "场景1：只有旁白说话，张某和刘某在出租屋喝酒。张某只无声地动嘴做口型，刘某猛猛点头。\n"
                      "场景2：切到解放路，张某和刘某在卖早饭。两人无对白。", ""),
        "english": ('I am Ada. I cover the lamp. Ben says, “I see three lights.” Keep the exact line. Write in English.',
                    'Rename Ben to Robin. Keep Ada, all actions and the line exactly.'),
    }
    materials["unnamed-pair"] = (materials["breakfast"][0].split("场景1")[0] +
                                 "场景1：只有旁白说话，两个角色在喝酒，其中一个角色口型动，一个角色猛猛点头\n"
                                 "场景2：这两个角色在卖早饭", "")
    first, change = materials[case]
    log = {}
    def record(key, data):
        log[key] = data
        folder = os.environ.get("MIE_H3_ACCEPTANCE_DIR")
        if folder:
            dest = Path(folder)
            dest.mkdir(parents=True, exist_ok=True)
            (dest / (case + ".json")).write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf8")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(300000)
        page.goto(BASE + "/scripts?chat=1")
        assert not page.evaluate("localStorage.getItem('mie-script-chat:v1')")
        composer = page.get_by_role("textbox", name="给剧本助手留言")
        if case == "red-bean-image":
            page.get_by_label("添加素材图片").set_input_files(image)
        def submit(label, url):
            with page.expect_response(lambda r: r.url.endswith("/api/scripts/" + url)) as operation:
                page.get_by_role("button", name=label, exact=True).click()
            response = operation.value
            value = response.json()
            assert response.ok, value
            return value, response.request.post_data_json

        def check_reading(container, events):
            table = container.locator(".scene-timeline")
            table.wait_for()
            labels = {"action":"动作", "dialogue":"对白", "thought":"对白", "enter":"动作", "exit":"动作"}
            expected = []
            for event in events:
                stage = event.get("staging")
                label = labels[event["type"]]
                expected.append(["、".join(event.get("actors", [event["actor"]])), label, event["text"]])
            actual = table.evaluate("""t => Array.from(t.querySelectorAll('tbody tr:not([data-performance=true])'), row => [
              row.closest('tbody').querySelector('th[scope=rowgroup]').innerText,
              row.querySelector('.reading-kind').innerText, row.querySelector('.reading-text').innerText
            ])""")
            assert actual == expected
            for event in (e for e in events if e.get("staging")):
                stage = event["staging"]
                assert all(event["text"] not in stage[k] for k in ("scene", "resume", "scene_en", "resume_en"))
                cues = table.locator(".scene-description, .thought-cue")
                assert cues.filter(has_text=stage["scene"]).first.is_visible()
                assert cues.filter(has_text=stage["resume"]).first.is_visible()
            return table

        composer.fill(first)
        result, request = submit("生成剧情", "chat")
        assert len(request["messages"]) == 1
        record("first", result)
        original = result["outline"]
        assert original["scenes"] and all("blocking" in scene for scene in original["scenes"])
        names = [r["name"] for r in original["roles"]]
        assert len(names) == (3 if case in ("red-bean-image", "breakfast", "unnamed-pair", "silent") else 2)
        assert not _first_person(result["reply"])
        page.get_by_label("剧情人物表").get_by_text(names[0], exact=True).wait_for()
        reading = page.locator(".writing-synopsis")
        table = check_reading(reading, original["events"])
        if case in ("breakfast", "unnamed-pair"):
            from mie_craft.script.contract import to_runtime
            assert len(original["scenes"]) == 2
            first_scene, last_scene = original["scenes"]
            assert "出租" in first_scene["name"] and any(s in last_scene["name"] for s in ("解放路", "早餐"))
            speakers = [r["name"] for r in original["roles"] if r["presence"] == "off_screen"]
            assert len(speakers) == 1
            people = set(names) - set(speakers)
            assert set(first_scene["blocking"]) == set(last_scene["blocking"]) == people
            spoken = [e for e in original["events"] if e["type"] in ("dialogue", "thought")]
            assert spoken and all(e["actor"] == speakers[0] and e["type"] == "dialogue" for e in spoken)
            visible = [e for e in original["events"] if e["type"] == "action"]
            assert all(e["type"] not in ("enter","exit") for e in original["events"])
            first_actions = [e for e in visible if e.get("location", {}).get("name") == first_scene["name"]]
            assert len(first_actions) == 2 and all(set(e["actors"]) == people for e in first_actions)
            assert any(s in first_actions[0]["text"] for s in ("喝","酒杯","酒瓶","抿","碰杯","举杯","饮"))
            assert all(s in first_actions[1]["text"] for s in ("张", "无声", "口型", "刘", "点头"))
            last_actions = [e for e in visible if e.get("location", {}).get("name") == last_scene["name"]]
            assert all(not any(s in e["text"] for s in ("支起","搭建","布置摊","架起")) for e in last_actions)
            assert len(last_actions) == 1 and set(last_actions[0]["actors"]) == people
            assert any(s in last_actions[0]["text"] for s in (
                "卖","顾客","找零","收钱","打包","招呼","递","盛","装","夹","煎","取餐","蒸","铲","下单","收款"))
            assert len(reading.locator(".scene-visit").all()) == 2
            if os.environ.get("MIE_H3_ACCEPTANCE_DIR"):
                reading.screenshot(path=str(Path(os.environ["MIE_H3_ACCEPTANCE_DIR"]) / "早餐摊梗概.png"))
            result, _ = submit("先看分镜，调整拍法", "auto")
            asset = result["json"]
            record("asset", asset)
            runtime = to_runtime(asset)
            prompt = "\n".join(s["prompt"] for s in runtime["shots"])
            record("compiled_prompt", prompt)
            assert prompt.count("perform one shared action simultaneously") == 3
            assert len(asset["action_participants"]) == 3
            assert "connection" not in asset["shots"][0]
            assert asset["shots"][1]["connection"]["mode"] == "audio_only"
            assert asset["shots"][1]["connection"]["reason"]
            assert any(all(e["text"] in [a["text"] for a in shot["events"]] for e in first_actions)
                       and any(a["type"] == "dialogue" for a in shot["events"]) for shot in asset["shots"])
            assert "Only the off-screen narrator is audible." in prompt
            assert f"Cut to {last_scene['en']}." in prompt
            assert len({line["speaker"] for shot in runtime["shots"] for line in shot["lines"]}) == 1
            assert page.request.post(BASE + "/api/scripts/validate", data={"json":asset}).json()["ok"]
            return
        if case == "red-bean-image":
            page.set_viewport_size({"width": 390, "height": 844})
            assert table.evaluate("t => t.getBoundingClientRect().right <= innerWidth")
            page.set_viewport_size({"width": 1280, "height": 900})
            if os.environ.get("MIE_H3_ACCEPTANCE_DIR"):
                reading.screenshot(path=str(Path(os.environ["MIE_H3_ACCEPTANCE_DIR"]) / "首稿排版.png"))
        if case == "red-bean-image":
            assert "九十五" in result["image_text"] or "95" in result["image_text"]
            events = original["events"]
            def owner(events, pattern, kind):
                matches = [e["actor"] for e in events if e["type"] == kind and pattern in e["text"]]
                assert len(set(matches)) == 1, events
                return matches[0]
            customer = owner(events, "急什么", "dialogue")
            clerk = owner(events, "九十五", "dialogue") if "九十五" in str(events) else owner(events, "95", "dialogue")
            lady = owner(events, "赶时间", "dialogue")
            assert len({customer, clerk, lady}) == 3
            assert any(e["actor"] == customer and e["type"] == "thought" for e in events)
            assert any(e["actor"] == customer and e["type"] == "action" and
                       any(v in e["text"] for v in ("转", "回头", "回身")) and clerk not in e["text"]
                       for e in events)
            assert events[0]["actor"] == customer and events[0]["type"] == "action"
            assert "点餐" in events[0]["text"] or "点单" in events[0]["text"]
            assert not any("对着服务员喊" in e["text"] for e in events if e["type"] == "dialogue")
        composer.fill(change)
        edited, request = submit("修改剧情", "chat")
        record("edited", edited)
        outline = edited["outline"]
        assert request["messages"][-2]["outline"] == original
        updated = [r["name"] for r in outline["roles"]]
        assert updated == [("Robin" if case == "english" and n == "Ben" else n) for n in names]
        events = outline["events"]
        assert not _first_person(edited["reply"])
        if case == "red-bean-image":
            assert owner(events, "急什么", "dialogue") == customer and owner(events, "赶时间", "dialogue") == lady
            assert events[0] == original["events"][0]
            assert owner(events, "还有几个", "dialogue") == customer
            assert all("幻想" not in e["text"] for e in events if e["type"] in ("action", "exit", "enter"))
            index = next(i for i,e in enumerate(events) if e["actor"] == clerk and e["type"] == "dialogue" and
                         ("九十五" in e["text"] or "95" in e["text"]))
            assert all(any(e["type"] == "thought" and e["actor"] == customer for e in group)
                       for group in (events[:index], events[index+1:]))
            assert not any(e["type"] == "thought" and any(k in e["text"] for k in ("偏要全", "就把红豆派全买", "我全都要"))
                           for e in events[index+1:])
            assert not any(e["actor"] == lady and e["type"] == "action" and
                           any(term in e["text"] for term in ("插队", "退到", "排到", "窜")) for e in events)
        elif case == "locations":
            assert [e["text"] for e in events if e["type"] == "dialogue"] == ["开门了。", "车到了。", "等你。"]
        elif case == "voiceover":
            assert any(e["actor"] == "小雨" and "就是这里" in e["text"] and
                       e.get("staging", {}).get("mode") == "voiceover" for e in events)
            assert any(e["actor"] == "阿禾" and e["type"] == "dialogue" and "到了" in e["text"] for e in events)
        elif case == "same-line":
            before = original["events"]
            assert events == [{**e, "text":"明早见。"} if e["actor"] == "小唐" and e["type"] == "dialogue" else e for e in before]
        elif case == "silent":
            assert all(e["type"] != "dialogue" for e in events)
            assert any("静音" in e["text"] and e["actor"] == "爷爷" for e in events)
        else:
            assert any(e["text"] == "I see three lights." and e["actor"] == "Robin" for e in events)
        page.reload()
        page.get_by_label("剧情人物表").get_by_text(updated[0], exact=True).wait_for()
        check_reading(reading, events)
        sections = reading.locator(".scene-visit")
        numbers = [s.replace("切回", "").replace("切换到", "") for s in
                   sections.locator(".scene-title span:first-child").all_inner_texts()]
        assert sections.first.locator(".scene-blocking").is_visible()
        if case == "locations":
            assert numbers == ["场景 1", "场景 2", "场景 1"]
            assert sections.last.locator(".scene-transition").inner_text() == "切回场景 1"
            for i, line in enumerate(["开门了。", "车到了。", "等你。"]):
                assert line in sections.nth(i).inner_text()
        elif case == "voiceover":
            assert len(numbers) == 1
        elif case == "red-bean-image":
            assert numbers[0] == numbers[-1] == "场景 1"
            assert numbers.count("场景 1") >= 3
        if case == "red-bean-image" and os.environ.get("MIE_H3_ACCEPTANCE_DIR"):
            reading.screenshot(path=str(Path(os.environ["MIE_H3_ACCEPTANCE_DIR"]) / "改稿后梗概.png"))
        history = page.get_by_label("剧情改稿记录")
        versions = history.locator(".version-link")
        for link, expected in [(versions.first, original["events"]), (versions.last, events)]:
            link.click()
            check_reading(history.locator("dialog"), expected)
            history.get_by_role("button", name="关闭记录").click()
        board, request = submit("先看分镜，调整拍法", "auto")
        assert request["mode"] == "outline" and request["outline"] == outline
        asset = board["json"]
        assert asset["event_locations"]["event_001"]["blocking"] == outline["scenes"][0]["blocking"]
        record("asset", asset)
        assert [r["name"] for r in asset["roles"]] == updated
        result_events = [e for s in asset["shots"] for e in s["events"]]
        if case == "locations":
            from mie_craft.script.contract import to_runtime
            places = [asset["event_locations"][e["id"]] for e in result_events if e["type"] == "dialogue"]
            assert places[0]["name"] == places[2]["name"] != places[1]["name"]
            prompt = "\n".join(s["prompt"] for s in to_runtime(asset)["shots"])
            assert f"Cut to {places[2]['en']}." in prompt
        assert [(e["character"], e["type"], e["text"]) for e in result_events] == [
            ("character_" + str(updated.index(e["actor"]) + 1),
             "dialogue" if e["type"] == "thought" else e["type"], e["text"]) for e in events]
        if case in ("red-bean-image", "voiceover"):
            from mie_craft.script.contract import to_runtime
            prompt = "\n".join(s["prompt"] for s in to_runtime(asset)["shots"])
            for i, event in enumerate(events):
                if event["type"] == "thought":
                    stage = asset["thought_staging"][result_events[i]["id"]]
                    assert stage["mode"] == ("fantasy" if case == "red-bean-image" else "voiceover")
                    assert stage["scene"] == event["staging"]["scene"]
                    assert stage["scene_en"] in prompt and stage["resume_en"] in prompt
                    assert stage["performance_en"] in prompt
                    assert ("speaks aloud only inside the imagined scene" if case == "red-bean-image"
                            else "keeps their lips closed") in prompt
            record("compiled_prompt", prompt)
        assert page.request.post(BASE + "/api/scripts/validate", data={"json":asset}).json()["ok"]
        browser.close()
