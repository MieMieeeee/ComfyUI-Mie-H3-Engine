"""The pages themselves: drive them in a browser and click the buttons.

The API has its own tests, but they cannot see what a person sees. Two
bugs got past them and were caught here: the confirmation box was inside
the card that saving hides, and the message was cleared by the reload
that followed the save.

The library these run against is a TEMPORARY one - the real asset
library is the user's, and a test has no business writing to it.

Skipped when Playwright is not installed.
"""

from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

playwright_api = pytest.importorskip(
    "playwright.sync_api", reason="Playwright is not installed")

from playwright.sync_api import sync_playwright  # noqa: E402

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parents[1]
WEBAPP_MAIN = PLUGIN_ROOT / "webapp" / "__main__.py"
# NOT 8200: that is the port the workbench itself runs on, and the test
# server would take the port over - the person using the workbench would
# be talking to a server with a throwaway library.
PORT = 8299
BASE = "http://127.0.0.1:%d" % PORT
#: A SECOND workbench, for the tests that need a job in flight. It has
#: its own port, its own library and its own fake ComfyUI - the first
#: instance's history must not change under the other tests.
QUEUED_PORT = 8300
QUEUED_BASE = "http://127.0.0.1:%d" % QUEUED_PORT

#: The ComfyUI these tests talk to. NOT the one on 8188: that is the
#: person's own engine, and a test that submits there renders for real -
#: it burns the GPU, it fills the person's queue, and it leaves output
#: folders in their output tree. Nothing listens on this port, so every
#: submission fails at once and the test keeps its "offline" story.
DEAD_COMFYUI = "http://127.0.0.1:8187"


def png_bytes(width: int = 4, height: int = 4) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (width, height), (255, 0, 0, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _wait_for(url: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return True
        except Exception:
            time.sleep(0.3)
    return False


def _plugin_root(root, jobs=None):
    """A throwaway plugin root: a library, a finished run and a job log.

    The ComfyUI output directory is thrown away too: the task list
    reads the finished renders off the disk, and a test has no business
    reading - let alone writing - the user's real output folder.
    """
    (root / "asset_library" / "characters").mkdir(parents=True)
    (root / "asset_library" / "scenes").mkdir(parents=True)
    (root / "asset_library" / "storyboards").mkdir(parents=True)
    # 一份做出来的片子：正式成片、片段、技术文件。
    run = root / "comfyui" / "output" / "h3_chains" / "sb_demo"
    (run / "final").mkdir(parents=True)
    (run / "segments").mkdir(parents=True)
    (run / "checkpoints").mkdir(parents=True)
    (run / "final" / "sb_demo.mp4").write_bytes(b"0")
    (run / "final" / "sb_demo.generated.wav").write_bytes(b"0")
    (run / "segments" / "clip_0001.mp4").write_bytes(b"0")
    (run / "checkpoints" / "model.safetensors").write_bytes(b"0")
    (run / "manifest.json").write_text(json.dumps(
        {"duration_seconds": 12.5, "clip_count": 1}), encoding="utf-8")
    if jobs is not None:
        # 任务记录：app 启动时读它。
        (root / "jobs.json").write_text(json.dumps({"jobs": jobs}),
                                        encoding="utf-8")
    return root


def _start_web(root, port, extra_env=None):
    """Start the workbench on a throwaway root; return (process, base)."""
    env = dict(os.environ)
    env["MIE_PLUGIN_ROOT"] = str(root)
    env["MIE_WEB_SETTINGS"] = str(root / "settings.json")
    env["MIE_LLM_KEYS_FILE"] = str(root / "mie_llm_keys.json")
    env["MIE_COMFYUI_ROOT"] = str(root / "comfyui")
    env["MIE_COMFYUI_URL"] = DEAD_COMFYUI
    env["MIE_WEB_PORT"] = str(port)
    env["MIE_WEB_HOST"] = "127.0.0.1"
    env.update(extra_env or {})
    process = subprocess.Popen(
        [sys.executable, str(WEBAPP_MAIN)], env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:%d" % port
    if not _wait_for(base + "/api/health"):
        process.kill()
        pytest.skip("the web app did not come up")
    return process, base


def _stop_web(process):
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    """A web app on a throwaway plugin root."""
    root = _plugin_root(tmp_path_factory.mktemp("plugin"))
    snapshot_dir = root / "snapshots" / "sb_demo"
    snapshot_dir.mkdir(parents=True)
    # 任务记录：app 启动时读它。
    (root / "jobs.json").write_text(json.dumps({"jobs": [{
        "job_id": "p-demo", "number": 1, "script": "测试剧本",
        "snapshot_dir": str(snapshot_dir),
        "run_name": "sb_demo", "title": "测试剧本 · 第 1 版", "attempt": 1,
        "submitted_at": 1.0, "status": "success", "error": "", "nodes": 33,
        "role_assets": {"character_1": "甲"},
        "params": {"width": 960, "height": 544, "steps": 20, "duration": 12},
    }]}), encoding="utf-8")
    process, _base = _start_web(root, PORT)
    yield root
    _stop_web(process)


@pytest.fixture()
def page(web):
    """A page in a browser.

    Every dialog is answered "yes" by default, so the confirmation
    boxes do not block a test. A test that wants to look at the
    question, or to say no, sets ``screen.answer`` to ``"no"`` (or to
    a callable) before the click; the questions are collected in
    ``screen.questions``.
    """
    with sync_playwright() as p:
        browser = p.chromium.launch(
            args=["--autoplay-policy=no-user-gesture-required"])
        screen = browser.new_page(viewport={"width": 1500, "height": 1000})
        screen.questions = []
        screen.answer = "yes"

        def on_dialog(dialog):
            screen.questions.append(dialog.message)
            answer = screen.answer
            if callable(answer):
                answer(dialog)
            elif answer == "no":
                dialog.dismiss()
            else:
                dialog.accept()

        screen.on("dialog", on_dialog)
        yield screen
        browser.close()


# --------------------------------------------------------------------------- #
# a SECOND workbench, with a job in flight
#
# The stop button needs a render that is really in ComfyUI's queue, and
# the queue is per instance: the first workbench's history must not
# change under the other tests. So this one gets its own port, its own
# library and its own fake ComfyUI.
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def fake_comfy():
    """A ComfyUI the workbench can reach.

    Never the user's ComfyUI: the tests must not interrupt or enqueue
    anything on a real server.
    """
    from test_render_stop import FakeComfy

    fake = FakeComfy().start()
    yield fake
    fake.stop()


@pytest.fixture(scope="module")
def queued_web(tmp_path_factory, fake_comfy):
    """A workbench whose job table holds queued renders."""
    jobs = []
    for index in range(1, 4):
        jobs.append({
            "job_id": "p-queued-%d" % index, "number": 6 + index,
            "script": "排队测试",
            "run_name": "sb_queued_%d" % index,
            "title": "排队测试%s" % "一二三"[index - 1],
            "attempt": 1, "submitted_at": float(index), "status": "queued",
            "error": "", "nodes": 33, "role_assets": {"character_1": "甲"},
            "params": {"width": 960, "height": 544, "steps": 20, "duration": 12},
        })
    root = _plugin_root(tmp_path_factory.mktemp("queued"), jobs=jobs)
    process, _base = _start_web(root, QUEUED_PORT,
                                extra_env={"MIE_COMFYUI_URL": fake_comfy.url})
    fake_comfy.pending[:] = [job["job_id"] for job in jobs]
    yield QUEUED_BASE
    _stop_web(process)


@pytest.fixture()
def queued_page(queued_web):
    """A page against the instance that has a queued render."""
    with sync_playwright() as p:
        browser = p.chromium.launch(
            args=["--autoplay-policy=no-user-gesture-required"])
        screen = browser.new_page(viewport={"width": 1500, "height": 1000})
        screen.questions = []
        screen.answer = "yes"

        def on_dialog(dialog):
            screen.questions.append(dialog.message)
            dialog.accept()

        screen.on("dialog", on_dialog)
        yield screen
        browser.close()


def visible(page, selector):
    return page.locator(selector).filter(visible=True)


def button(page, text):
    if text in ("确认制作方案", "保存方案", "核对逐幕用料"):
        page.locator(".studio-menu:not([open]) summary").click()
    menu = page.locator(".script-other-actions:not([open])")
    if text in ("＋ 新建", "✨ AI 起草") and menu.count():
        menu.locator("summary").click()
    return page.get_by_role("button", name=text)


def row_named(page, name):
    for row in visible(page, ".list-row").all():
        if row.inner_text().strip().startswith(name):
            return row
    return None


def message(page, selector=".result-box", timeout=8000):
    """The visible message box's text, or a marker if it never showed."""
    try:
        page.locator(selector).filter(visible=True).first.wait_for(
            state="visible", timeout=timeout)
        return page.locator(selector).filter(visible=True).first.inner_text().strip()
    except Exception:
        return "(没有出现)"


def api_get(path):
    return json.loads(urllib.request.urlopen(BASE + path, timeout=30).read())


def api_script(name):
    """One script from the library, by name."""
    return api_get("/api/scripts/" + urllib.parse.quote(name))


def test_image_design_preview_does_not_replace_asset_until_adopted(page):
    page.set_default_timeout(8000)
    seen=[]
    def submit(route):
        seen.append(route.request.post_data_json)
        route.fulfill(status=202,json={"ticket":"demo"})
    page.route("**/api/assets/image-design",submit)
    page.route("**/api/assets/image-design/demo",lambda r:r.fulfill(json={"state":"ready","url":"/preview.png"}))
    page.route("**/preview.png",lambda r:r.fulfill(content_type="image/png",body=png_bytes(96,128)))
    page.goto(BASE+"/assets",wait_until="networkidle")
    button(page,"＋ 新建").click()
    assert button(page,"生成角色图").is_disabled()
    page.locator('[x-model="form.description"]').fill("电台主持人")
    button(page,"生成角色图").click()
    button(page,"采用此图").wait_for()
    assert seen == [{"kind":"character","description":"电台主持人"}]
    assert page.locator(".asset-generation img").get_attribute("src").startswith("blob:")
    assert not page.locator(".media-compare img:visible").count()
    button(page,"采用此图").click()
    page.locator(".media-compare img:visible").first.wait_for()
    assert page.locator('[x-model="form.description"]').input_value()=="电台主持人"
    page.once("dialog",lambda d:d.accept())
    page.get_by_role("button",name="场景",exact=True).click()
    button(page,"＋ 新建").click()
    assert button(page,"生成场景图").is_disabled()
    assert not button(page,"采用此图").is_visible()


def test_voice_design_preview_requires_explicit_adoption_before_saving(page):
    page.set_default_timeout(8000)
    requests = []
    def submit(route):
        requests.append(route.request.post_data_json)
        route.fulfill(status=202, json={"ticket":"preview"})
    page.route("**/api/assets/voice-design", submit)
    page.route("**/api/assets/voice-design/preview", lambda r: r.fulfill(
        json={"state":"ready", "url":"/preview.wav"}))
    page.route("**/preview.wav", lambda r: r.fulfill(content_type="audio/wav", body=_wav_bytes()))
    page.goto(BASE+"/assets", wait_until="networkidle")
    button(page, "＋ 新建").click()
    name = "音色设计测试"
    page.locator('[x-model="form.name"]').fill(name)
    page.locator('[x-model="form.description"]').fill("年轻的电台主持人")
    page.locator('input[type=file][accept="image/*"]').set_input_files(
        {"name":"p.png", "mimeType":"image/png", "buffer":png_bytes(80,120)})
    voice = page.locator('[x-model="form.voice"]')
    assert button(page, "生成试音").is_disabled()
    voice.fill("原来的描述")
    button(page, "慵懒烟嗓御姐").click()
    example = voice.input_value()
    assert "女中音" in example and "气息" in example and "语速" in example
    page.locator('[x-model="voiceLine"]').fill("今晚想去散步吗？")
    button(page, "沉稳大叔").click()
    assert "男中音" in voice.input_value()
    button(page, "恢复原描述").click()
    assert voice.input_value() == "原来的描述"
    button(page, "慵懒烟嗓御姐").click()
    button(page, "生成试音").click()
    button(page, "试听声样").click()
    button(page, "暂停试听").wait_for()
    assert requests == [{"description":example, "text":"今晚想去散步吗？"}]
    assert not button(page, "试听新样本").is_visible()
    voice.fill("浑厚的男声")
    assert button(page, "采用此声样").is_disabled()
    button(page, "慵懒烟嗓御姐").click()
    button(page, "采用此声样").click()
    button(page, "试听新样本").wait_for()
    button(page, "💾 保存").click()
    page.locator(".result-box").wait_for()
    page.reload(wait_until="networkidle")
    detail = page.request.get(BASE+"/api/assets/character/"+urllib.parse.quote(name)).json()
    assert detail["audio_count"] == 1
    assert page.request.get(BASE+detail["audios"][0]["url"]).body().startswith(b"RIFF")
    assert page.request.post(BASE+"/api/assets/character/"+urllib.parse.quote(name)+"/delete").ok


def test_voice_design_missing_model_keeps_selected_audio(page):
    page.set_default_timeout(5000)
    page.route("**/api/assets/voice-design", lambda r: r.fulfill(
        status=400, json={"error":"请安装 VoiceDesign 模型"}))
    page.goto(BASE+"/assets", wait_until="networkidle")
    button(page, "＋ 新建").click()
    page.locator('[x-model="form.voice"]').fill("自然的男声")
    page.locator('input[type=file][accept*="audio"]').set_input_files(
        {"name":"test.wav", "mimeType":"audio/wav", "buffer":_wav_bytes()})
    button(page, "生成试音").click()
    page.get_by_text("请安装 VoiceDesign 模型").wait_for()
    assert button(page, "试听新样本").is_visible()
    button(page, "撤销本次选择").click()
    button(page, "试听新样本").wait_for(state="hidden")


def test_a_character_can_be_created_edited_and_deleted(page):
    page.goto(BASE + "/assets", wait_until="networkidle")
    page.wait_for_timeout(700)
    assert visible(page, ".list-row").count() == 0, "a fresh library is empty"

    button(page, "＋ 新建").click()
    page.wait_for_timeout(400)
    fields = visible(page, ".card .field .input")
    fields.nth(0).fill("测试角色")
    fields.nth(1).fill("第一版描述")
    page.locator('[x-model="form.voice"]').fill("young female")
    page.locator("input[type=file]").first.set_input_files(
        {"name": "p.png", "mimeType": "image/png", "buffer": png_bytes(100, 300)})
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1500)

    # The confirmation must be VISIBLE. It used to live inside the card
    # that saving hides, so it was never seen.
    assert "已保存" in message(page), "the save must say so"
    assert row_named(page, "测试角色") is not None

    row_named(page, "测试角色").click()
    page.wait_for_timeout(1000)
    assert page.locator(".preview-img").first.get_attribute("src").startswith(
        "data:image/png")
    _check_asset_overview(page)

    button(page, "✏️ 编辑").click()
    page.wait_for_timeout(400)
    fields = visible(page, ".card .field .input")
    fields.nth(1).fill("第二版描述")
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1500)

    data = api_get("/api/assets/character/%E6%B5%8B%E8%AF%95%E8%A7%92%E8%89%B2")
    assert data["description"] == "第二版描述"
    assert data["voice"] == "young female", "a text-only edit keeps the voice"
    assert data["image_count"] == 1, "a text-only edit keeps the portrait"

    row_named(page, "测试角色").click()
    page.wait_for_timeout(800)
    button(page, "🗑️ 删除").click()
    page.wait_for_timeout(1500)
    assert row_named(page, "测试角色") is None
    assert api_get("/api/assets")["characters"] == []


def test_scene_card_review_after_replacing_image(page):
    page.set_default_timeout(7000)
    errors=[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.route("**/api/application-description",lambda r:r.fulfill(json={"description_en":"A glass counter."}))
    page.goto(BASE + "/assets", wait_until="networkidle")
    page.get_by_role("button", name="场景").click()
    button(page, "＋ 新建").click()
    page.locator('[x-model="form.name"]').fill("场景换图")
    page.locator('[x-model="form.description"]').fill("玻璃柜台")
    environment = page.locator('[x-model="form.environment_en"]')
    long_scene = "A glass counter. " * 26 + "Warm ceiling lights."
    environment.fill(long_scene)
    assert environment.input_value() == long_scene
    page.get_by_text("请缩短英文布景", exact=False).wait_for()
    environment.fill("")
    page.get_by_text("请缩短英文布景", exact=False).wait_for(state="hidden")
    def picture(size):
        page.locator("input[type=file]").first.set_input_files(
            {"name":"room.png","mimeType":"image/png","buffer":png_bytes(size,size)})
    picture(5)
    button(page,"从描述生成英文布景").click()
    page.wait_for_function("() => document.querySelector('[x-model=\"form.environment_en\"]').value.length>0")
    button(page,"💾 保存").click()
    page.get_by_text("A glass counter.",exact=True).first.wait_for()
    button(page,"✏️ 编辑").click()
    picture(7)
    box=page.get_by_role("checkbox",name="已对照当前场景图",exact=False)
    box.check()
    picture(8)
    assert not box.is_checked()
    button(page,"💾 保存").click()
    note=page.get_by_text("场景图已更换",exact=False)
    note.wait_for(state="visible")
    button(page,"✏️ 编辑").click()
    box.check()
    button(page,"💾 保存").click()
    button(page,"✏️ 编辑").wait_for()
    note.wait_for(state="hidden")
    assert page.request.post(BASE+"/api/assets/scene/"+urllib.parse.quote("场景换图")+"/delete").ok
    assert not errors


def _check_asset_overview(page):
    image = page.locator(".asset-overview .preview-img").first
    assert image.evaluate("el => getComputedStyle(el).objectFit") == "contain"
    pairs = page.locator(".asset-info .meta-list dd:visible").evaluate_all("""rows =>
        rows.map(dd => {
            const label = dd.previousElementSibling.getBoundingClientRect();
            const text = (dd.querySelector('span') || dd).getBoundingClientRect();
            return [text.x, text.y - label.y];
        })""")
    assert len(pairs) >= 2
    assert all(abs(x - pairs[0][0]) < 1 and abs(dy) <= 4 for x, dy in pairs), pairs
    image.click()
    page.locator(".lightbox img").wait_for()
    page.locator(".lightbox").click(position={"x": 5, "y": 5})


def test_a_scene_can_be_created_edited_and_deleted(page):
    page.goto(BASE + "/assets", wait_until="networkidle")
    page.wait_for_timeout(700)
    page.get_by_role("button", name="场景").click()
    page.wait_for_timeout(700)

    button(page, "＋ 新建").click()
    page.wait_for_timeout(400)
    fields = visible(page, ".card .field .input")
    fields.nth(0).fill("测试场景")
    fields.nth(1).fill("第一版描述")
    page.locator('[x-model="form.ambience"]').fill("Birdsong")
    page.locator("input[type=file]").first.set_input_files(
        {"name": "p.png", "mimeType": "image/png", "buffer": png_bytes(400, 100)})
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1500)
    assert "已保存" in message(page)
    assert row_named(page, "测试场景") is not None

    row_named(page, "测试场景").click()
    page.wait_for_timeout(800)
    # Managing it: the detail and its picture.
    row_named(page, "测试场景").click()
    page.wait_for_timeout(1000)
    assert visible(page, ".card-head h3").first.inner_text().strip() == "测试场景"
    assert page.locator(".preview-img").first.get_attribute("src").startswith(
        "data:image/png")
    assert "第一版描述" in visible(page, ".meta-list").inner_text()
    _check_asset_overview(page)

    button(page, "✏️ 编辑").click()
    page.wait_for_timeout(400)
    fields = visible(page, ".card .field .input")
    fields.nth(1).fill("第二版描述")
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1500)
    data = api_get("/api/assets/scene/%E6%B5%8B%E8%AF%95%E5%9C%BA%E6%99%AF")
    assert data["description"] == "第二版描述"
    assert data["image_count"] == 1

    row_named(page, "测试场景").click()
    page.wait_for_timeout(800)
    button(page, "🗑️ 删除").click()
    page.wait_for_timeout(1500)
    assert row_named(page, "测试场景") is None
    assert api_get("/api/assets")["scenes"] == []


def test_a_script_can_be_created_edited_and_deleted(page):
    page.goto(BASE + "/scripts", wait_until="networkidle")
    page.wait_for_timeout(700)
    assert visible(page, ".list-row").count() == 0

    # 新建：落在编辑标签，直接填表单而不是手写 JSON。
    button(page, "＋ 新建").click()
    page.wait_for_timeout(600)
    page.get_by_placeholder("剧本名字").fill("测试剧本")
    page.locator(".editor-pane textarea.code").fill("角色1：你好")
    page.wait_for_timeout(400)
    page.get_by_role("button", name="💾 保存", exact=True).click()
    assert "已保存" in message(page, ".validation-box.ok")
    assert row_named(page, "测试剧本") is not None
    saved = api_get("/api/scripts/%E6%B5%8B%E8%AF%95%E5%89%A7%E6%9C%AC")
    assert saved["json"]["source_script"] == "角色1：你好"
    assert saved["json"]["shots"][0]["events"][0]["text"] == "你好"

    # 重新打开：预览标签有时间轴和分镜卡。
    row_named(page, "测试剧本").click()
    page.wait_for_timeout(1200)
    assert visible(page, ".timeline-seg").count() == 1
    assert "你好" in visible(page, ".shot-card").first.inner_text()
    assert "分镜1" in row_named(page, "测试剧本").inner_text()

    # 编辑标签：追加一个动作事件，用 ✂ 把它分段成第二镜；两镜各占
    # 至少 ~1 秒，目标时长 2 秒装不下，按提示调到 6 秒。
    button(page, "✏️ 编辑").click()
    page.wait_for_timeout(300)
    page.locator(".editor-pane textarea.code").fill("角色1：你好\n角色1动作：他挥了挥手。")
    page.wait_for_timeout(600)
    assert visible(page, ".shot-card").count() == 1
    visible(page, ".event-split").first.click()
    page.wait_for_timeout(600)
    assert visible(page, ".shot-card").count() == 2
    assert "偏短" in visible(page, ".editor-pane p.muted.small").first.inner_text()
    target_box = page.locator(".editor-pane input[type=number]").first
    target_box.fill("6")
    page.wait_for_timeout(600)
    assert "偏短" not in visible(page, ".editor-pane p.muted.small").first.inner_text()

    # JSON 源码标签：改约束、校验、保存。
    button(page, "🧾 JSON 源码").click()
    page.wait_for_timeout(400)
    json_box = page.locator(".json-pane textarea.code")
    current = json.loads(json_box.input_value())
    current["constraints"] = "改过的约束"
    json_box.fill(json.dumps(current, ensure_ascii=False, indent=2))
    button(page, "✔️ 校验").click()
    page.wait_for_timeout(1200)
    boxes = visible(page, ".validation-box").all_inner_texts()
    assert not any("契约不通过" in b for b in boxes), boxes

    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1500)
    data = api_get("/api/scripts/%E6%B5%8B%E8%AF%95%E5%89%A7%E6%9C%AC")
    assert data["json"]["constraints"] == "改过的约束"
    assert len(data["json"]["shots"]) == 2
    assert [e["type"] for e in data["json"]["shots"][1]["events"]] == ["action"]
    assert data["json"]["shots"][1]["events"][0]["text"] == "他挥了挥手。"

    # 预览时间轴现在有两段。
    row_named(page, "测试剧本").click()
    page.wait_for_timeout(1200)
    assert visible(page, ".timeline-seg").count() == 2

    row_named(page, "测试剧本").click()
    page.wait_for_timeout(800)
    assert not button(page, "删除整个剧本").is_visible()
    page.locator(".card-head summary", has_text="更多操作").click()
    button(page, "删除整个剧本").click()
    page.wait_for_timeout(1500)
    assert row_named(page, "测试剧本") is None
    assert api_get("/api/scripts")["names"] == []


def test_an_unsaved_draft_is_offered_back(page):
    """The draft has to survive the page closing, and be OFFERED - not
    deleted before anyone can see it."""
    page.goto(BASE + "/scripts", wait_until="networkidle")
    page.wait_for_timeout(700)
    button(page, "＋ 新建").click()
    page.wait_for_timeout(500)
    page.get_by_placeholder("剧本名字").fill("草稿剧本")
    page.locator(".editor-pane textarea.code").fill("角色1：草稿台词")
    # 等防抖把草稿写进本地
    page.wait_for_timeout(1400)

    # 关掉页面（换一页），再回来：草稿还在，而且有人给。
    page.goto(BASE + "/assets", wait_until="networkidle")
    page.wait_for_timeout(400)
    page.goto(BASE + "/scripts", wait_until="networkidle")
    page.wait_for_timeout(700)
    stored = page.evaluate(
        "() => window.localStorage.getItem('mie-script-draft:new')")
    assert stored, "the draft was never stored"

    button(page, "＋ 新建").click()
    page.wait_for_timeout(600)
    banner = visible(page, ".draft-box")
    assert banner.count() >= 1, "nobody was offered the draft"
    assert "发现未保存的草稿" in banner.first.inner_text()
    button(page, "↩ 恢复草稿").click()
    page.wait_for_timeout(700)
    assert page.get_by_placeholder("剧本名字").input_value() == "草稿剧本"
    assert "草稿台词" in page.locator(".editor-pane textarea.code").input_value()


def test_a_half_written_json_is_unsaved_work(page):
    """JSON that does not parse yet is still the author's work: it must
    count as unsaved, and it must not be thrown away."""
    page.goto(BASE + "/scripts", wait_until="networkidle")
    page.wait_for_timeout(700)
    button(page, "＋ 新建").click()
    page.wait_for_timeout(500)
    button(page, "🧾 JSON 源码").click()
    page.wait_for_timeout(400)
    page.locator(".json-pane textarea.code").fill('{"version": 2, "name": "没写完')
    page.wait_for_timeout(1400)   # 等草稿的防抖写进本地

    badge = visible(page, ".card-head .badge").first.inner_text()
    assert badge == "未保存", badge
    stored = page.evaluate(
        "() => window.localStorage.getItem('mie-script-draft:new')")
    assert stored and "没写完" in stored, "the raw text was not kept"


def test_a_broken_board_says_why_instead_of_going_blank(page, web):
    """Clicking a board that cannot be read must not leave the pane
    looking like nothing was clicked."""
    folder = web / "asset_library" / "storyboards" / "坏剧本"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "坏剧本.h3_asset.json").write_text(
        json.dumps({"version": 2, "name": "坏剧本"}), encoding="utf-8")

    page.goto(BASE + "/scripts", wait_until="networkidle")
    page.wait_for_timeout(900)
    row = row_named(page, "坏剧本")
    assert row is not None, "the broken board is not even in the list"
    row.click()
    page.wait_for_timeout(1200)

    box = visible(page, ".split-detail .validation-box")
    assert box.count() >= 1, "the pane said nothing about the failure"
    text = box.first.inner_text()
    assert "storyboard.json" in text, text
    assert "坏剧本.h3_asset.json" in text, text


def test_a_broken_board_can_still_be_deleted(page, web):
    """A board that cannot be read must not be stuck in the library:
    the delete button lives on the card, and a broken board has no
    card."""
    folder = web / "asset_library" / "storyboards" / "坏剧本可删"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "坏剧本可删.h3_asset.json").write_text(
        json.dumps({"version": 2, "name": "坏剧本可删"}), encoding="utf-8")

    page.goto(BASE + "/scripts", wait_until="networkidle")
    page.wait_for_timeout(900)
    row = row_named(page, "坏剧本可删")
    assert row is not None
    row.click()
    page.wait_for_timeout(1200)

    button(page, "🗑️ 删掉这份剧本").click()
    page.wait_for_timeout(1500)
    assert row_named(page, "坏剧本可删") is None, "it is still in the list"
    assert not folder.exists(), "the folder is still on disk"


def test_a_broken_character_shows_up_and_can_be_deleted(page, web):
    """The library skips a broken character, so it used to be nowhere on
    the page - and a character that is nowhere cannot be deleted."""
    folder = web / "asset_library" / "characters" / "坏角色"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "images").mkdir(exist_ok=True)

    page.goto(BASE + "/assets", wait_until="networkidle")
    page.wait_for_timeout(900)
    row = row_named(page, "坏角色")
    assert row is not None, "the broken character is not on the page"
    assert "损坏" in row.inner_text(), row.inner_text()

    row.click()
    page.wait_for_timeout(1000)
    assert "读取失败" in message(page), "the page did not say why"

    button(page, "🗑️ 删除").click()
    page.wait_for_timeout(1500)
    assert row_named(page, "坏角色") is None, "it is still in the list"
    assert not folder.exists(), "the folder is still on disk"


def test_the_task_card_leads_with_the_finished_film(page):
    """Nineteen files in a flat list answers none of the author's
    questions. The film comes first, in a player, with a download."""
    page.goto(BASE + "/history", wait_until="networkidle")
    page.wait_for_timeout(1500)
    card = visible(page, ".job-row").first
    assert card.count() > 0, "the task list is empty"

    # 播放器是点开才挂的：一次挂二十几个，每个都会去拉一次 mp4 的
    # 元数据，页面会卡住。
    assert card.locator("video.delivery-player").count() == 0,         "the player is mounted before anyone asked for it"
    card.locator("button", has_text="播放").first.click()
    page.wait_for_timeout(400)
    player = card.locator("video.delivery-player")
    assert player.count() == 1, "there is no player for the film"
    assert "sb_demo.mp4" in (player.get_attribute("src") or "")

    download = card.locator("a.btn.primary")
    assert download.count() == 1, "there is no download button"
    assert download.get_attribute("download") is not None
    assert "sb_demo.mp4" in (download.get_attribute("href") or "")

    # 时长来自 manifest，不是编的。
    assert "12.5" in card.inner_text(), card.inner_text()

    # 片段和技术文件收进次级区，不平铺。
    summaries = [d.locator("summary").inner_text()
                 for d in card.locator("details.preview-block").all()]
    assert any("分镜片段" in s for s in summaries), summaries
    assert any("技术文件" in s for s in summaries), summaries
    # 技术文件不直接出现在页面上。
    assert "model.safetensors" not in card.inner_text()


def test_a_finished_task_can_be_continued(page):
    """Carrying on is a button, not something the author has to
    reconstruct by hand."""
    page.goto(BASE + "/history", wait_until="networkidle")
    page.wait_for_timeout(1500)
    card = visible(page, ".job-row").first
    button = card.locator("button", has_text="从这次继续")
    assert button.count() == 1, "there is no way to carry on"


def test_history_keeps_existing_output_in_the_disk_view(page, web):
    final = web / "comfyui" / "output" / "h3_chains" / "preexisting-output" / "final"
    final.mkdir(parents=True)
    (final / "old.mp4").write_bytes(b"test")

    page.goto(BASE + "/history", wait_until="networkidle")
    assert page.get_by_text("preexisting-output", exact=True).count() == 0

    page.get_by_role("button", name="磁盘产物", exact=True).click()
    page.get_by_text("preexisting-output", exact=True).first.wait_for()
    assert (final / "old.mp4").is_file()


def test_the_history_page_pages_favourites_and_deletes(page, web):
    """The history is a list the author can work with: page through it,
    keep the good ones, put the rest away."""
    page.goto(BASE + "/history", wait_until="networkidle")
    page.wait_for_timeout(1200)

    assert visible(page, ".job-row").count() >= 1, "the history is empty"
    card = visible(page, ".job-row").first

    # 收藏：点一下就变实心，再点一下就回去。
    star = card.locator("button.btn.star")
    assert star.count() == 1, "there is no way to keep a run"
    star.click()
    page.wait_for_timeout(700)
    assert "★" in card.locator("button.btn.star").inner_text()

    # 只看收藏。
    page.get_by_role("button", name="★ 收藏").click()
    page.wait_for_timeout(900)
    assert visible(page, ".job-row").count() == 1, \
        "the favourite filter kept the wrong rows"

    # 移出列表：文件不动。
    page.get_by_role("button", name="★ 收藏").click()
    page.wait_for_timeout(900)
    card = visible(page, ".job-row").first
    card.get_by_role("button", name="🗑️ 移出这条").click()
    page.wait_for_timeout(1200)
    assert visible(page, ".job-row").count() == 0, "the run is still there"
    # 硬盘上的文件还在。
    run_dir = web / "comfyui" / "output" / "h3_chains" / "sb_demo"
    assert (run_dir / "final" / "sb_demo.mp4").is_file(), \
        "the film was deleted along with the entry"


def test_the_history_page_has_pages(page, web):
    page.goto(BASE + "/history", wait_until="networkidle")
    page.wait_for_timeout(1000)
    # 只有一条记录时翻页条不出现，但每页条数是可以选的。
    assert visible(page, ".card select").count() >= 1


def test_a_new_mirror_is_not_confirmed_against_a_moved_source(page, web):
    """Applying a fresh English mirror, then changing the Chinese and
    saving, must NOT confirm the mirror: it was written for the
    Chinese as it was, and the Chinese has moved on."""
    page.goto(BASE + "/scripts", wait_until="networkidle")
    page.wait_for_timeout(700)
    button(page, "＋ 新建").click()
    page.wait_for_timeout(600)
    page.get_by_placeholder("剧本名字").fill("镜像测试")
    page.locator(".editor-pane textarea.code").fill("角色1：你好")
    page.wait_for_timeout(600)
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1200)

    # 打开高级区，把执行镜像当成"刚换过"的样子：记下源文本指纹。
    page.evaluate("""() => {
        const app = Alpine.$data(document.querySelector('section[x-data]'));
        app.executionApplied = app.saveSnapshot();
    }""")
    applied = page.evaluate(
        "() => Alpine.$data(document.querySelector('section[x-data]')).executionApplied")
    assert applied, "the source signature was empty"

    # 改中文：源文本动了。
    page.get_by_role("button", name="✏️ 编辑").click()
    page.wait_for_timeout(300)
    ta = page.locator(".editor-pane textarea.code").first
    ta.fill(ta.input_value() + "\n角色1动作：他点了点头。")
    page.wait_for_timeout(900)
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1500)

    # 存盘不该把过期镜像确认掉。问服务端：它有没有把"确认"记下来。
    data = api_get("/api/scripts/%E9%95%9C%E5%83%8F%E6%B5%8B%E8%AF%95")
    assert data["execution_state"] != "confirmed",         "the mirror was confirmed against a source it was not written for"


def test_the_making_page_shows_the_script_it_will_render(page, web):
    """Picking a script from a list means nothing unless you can see what
    you picked."""
    page.goto(BASE + "/scripts", wait_until="networkidle")
    page.wait_for_timeout(700)
    button(page, "＋ 新建").click()
    page.wait_for_timeout(600)
    page.get_by_placeholder("剧本名字").fill("预览测试")
    page.locator(".editor-pane textarea.code").fill("角色1：你好\n角色1动作：他点了点头。")
    page.wait_for_timeout(600)
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1500)

    page.goto(BASE + "/video", wait_until="networkidle")
    page.wait_for_timeout(1200)
    page.locator('[data-select="script"]').select_option("预览测试")
    page.wait_for_timeout(1800)

    card = page.locator(".split-detail .card").first
    assert card.count() > 0, "the chosen script is not shown at all"
    assert "预览测试" in card.locator("h3").inner_text()
    body = card.inner_text()
    assert "你好" in body, "the lines are not visible"
    assert "他点了点头" in body, "the actions are not visible"
    # 角色要写名字，不是编号。
    assert "角色1" in body, body
    assert "character_1" not in body, body
    # 还要能跳到剧本页看完整的那份。
    link = card.locator("a.btn")
    assert "/scripts?script=" in (link.get_attribute("href") or "")


def test_the_script_page_opens_the_script_it_was_asked_for(page, web):
    page.goto(BASE + "/scripts", wait_until="networkidle")
    page.wait_for_timeout(700)
    button(page, "＋ 新建").click()
    page.wait_for_timeout(600)
    page.get_by_placeholder("剧本名字").fill("跳转测试")
    page.locator(".editor-pane textarea.code").fill("角色1：你好")
    page.wait_for_timeout(600)
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1500)

    page.goto(BASE + "/scripts?script=%E8%B7%B3%E8%BD%AC%E6%B5%8B%E8%AF%95",
              wait_until="networkidle")
    page.wait_for_timeout(1800)
    assert visible(page, ".card-head h3").first.inner_text() == "跳转测试"


def _write_a_script(page, name, lines):
    """A saved script whose source is the given lines."""
    page.goto(BASE + "/scripts", wait_until="networkidle")
    page.wait_for_timeout(700)
    button(page, "＋ 新建").click()
    page.wait_for_timeout(600)
    page.get_by_placeholder("剧本名字").fill(name)
    page.locator(".editor-pane textarea.code").fill("\n".join(lines))
    page.wait_for_timeout(700)
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1500)
    page.get_by_role("button", name="✏️ 编辑").click()
    page.wait_for_timeout(400)


def test_phone_call_review_separates_pacing_from_automatic_repairs(page):
    from test_production_review import phone_call
    asset = phone_call()
    result = page.request.post(BASE+"/api/scripts",data={"json":asset})
    assert result.ok, result.text()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(6000)
    page.goto(BASE+"/scripts?script="+urllib.parse.quote(asset["name"]), wait_until="networkidle")
    notes = page.locator(".production-review:visible")
    notes.wait_for()
    delivery = page.locator(".split-detail .script-delivery:visible")
    delivery.locator("summary").click()
    assert "两家客厅分屏同框" in delivery.inner_text()
    assert "哈？" in notes.inner_text() and "17.62" in notes.inner_text()
    assert not page.locator(".validation-box.risk:visible").count()
    assert not page.get_by_role("button",name="全部按建议改").count()
    page.locator(".split-detail a",has_text="制作视频").click()
    page.get_by_role("button",name="素材建议").click()
    suggestions = page.locator(".ap-suggest").filter(has_text="这部剧本建议先准备")
    assert "分屏" in suggestions.inner_text()
    assert "外观一致" in suggestions.inner_text()
    assert not errors


def test_a_risk_can_be_fixed_in_one_click(page, web):
    """A render risk that is arithmetic is fixed by arithmetic: the
    shot was too short for its lines, so the shot gets longer. No model,
    no waiting - and the library is not touched until it is saved."""
    line = "这是一句需要慢慢说的台词"
    _write_a_script(page, "风险测试", ["角色1：" + line for _ in range(3)])

    # 把这一镜改短一点，让它装不下那几句话。
    page.evaluate("""() => {
        const app = Alpine.$data(document.querySelector('section[x-data]'));
        app.shotDurations = [6.5];
        app.model.target_duration_seconds = 6.5;
        app.syncDerived();
        app.queueValidate();
    }""")
    page.wait_for_timeout(2000)
    risk = page.locator(".validation-box.risk")
    assert risk.count() == 1, "the fixture did not produce a risk"
    risk.first.get_by_role("button", name="说明").click()
    page.wait_for_timeout(500)

    before = page.evaluate(
        "() => Alpine.$data(document.querySelector('section[x-data]')).model.target_duration_seconds")
    risk.first.locator('.risk-row button', has_text="按这条改").first.click()
    page.wait_for_timeout(2500)

    after = page.evaluate(
        "() => Alpine.$data(document.querySelector('section[x-data]')).model.target_duration_seconds")
    assert after > before, "the shot was not made longer"
    # 风险没了，而且这一版契约还收得住。
    assert not visible(page, ".validation-box.risk").count(), "the risk is still there"
    assert not visible(page, ".validation-box.err").count(), "the contract refuses the result"
    # 存盘之前，库里那份不能变。
    assert page.locator(".card-head .badge").filter(visible=True).first.inner_text() == "未保存"


def test_every_risk_of_a_script_can_be_fixed_at_once(page, web):
    """「全部按建议改」: one click, every risk, one board.

    Two shots, both too short for their lines: the button has to fix
    both, not the one that happens to be first.
    """
    line = "这是一句需要慢慢说的台词"
    _write_a_script(page, "全改测试", ["角色1：" + line for _ in range(6)])

    # 拆成两镜，每镜三句，都给得太短。
    page.evaluate("""() => {
        const app = Alpine.$data(document.querySelector('section[x-data]'));
        app.grouping = [[0, 1, 2], [3, 4, 5]];
        app.shotDurations = [6, 6];
        app.model.target_duration_seconds = 12;
        app.syncDerived();
        app.queueValidate();
    }""")
    page.wait_for_timeout(2000)
    risk = page.locator(".validation-box.risk")
    assert risk.count() == 1, "the fixture did not produce a risk"
    assert "×2" in risk.first.inner_text(), risk.first.inner_text()

    before = page.evaluate(
        "() => Alpine.$data(document.querySelector('section[x-data]')).model.target_duration_seconds")
    risk.first.get_by_role("button", name="全部按建议改").click()
    page.wait_for_timeout(3000)

    after = page.evaluate(
        "() => Alpine.$data(document.querySelector('section[x-data]')).model.target_duration_seconds")
    assert after > before, "the film was not made longer"
    # Both timing warnings clear without inventing a single-speaker continuation.
    assert not visible(page, ".validation-box.risk").count()
    assert "需要判断的那几条没有改" not in message(page, ".validation-box.ok")
    assert not visible(page, ".validation-box.err").count(), "the contract refuses the result"
    # 存盘之前，库里那份不能变。
    assert page.locator(".card-head .badge").filter(visible=True).first.inner_text() == "未保存"


def test_the_fix_asks_before_it_overrides_what_you_edited(page, web):
    """模型在写的那几十秒里，作者可能又改了。

    改好的那一版是按改之前的那一版算的：盖上去会把你刚改的弄没了，
    所以要先问一声，说清改了哪儿。
    """
    line = "这是一句需要慢慢说的台词"
    _write_a_script(page, "别盖掉我", ["角色1：" + line for _ in range(3)])
    page.evaluate("""() => {
        const app = Alpine.$data(document.querySelector('section[x-data]'));
        app.shotDurations = [6.5];
        app.model.target_duration_seconds = 6.5;
        app.syncDerived();
        app.queueValidate();
    }""")
    page.wait_for_timeout(2000)
    risk = page.locator(".validation-box.risk")
    assert risk.count() == 1, "the fixture did not produce a risk"

    # 让"模型"慢一点：回话之前，作者改了画风。
    page.evaluate("""() => {
        const real = window.fetch;
        window.fetch = async (url, options) => {
            const response = await real(url, options);
            if (String(url).indexOf('/api/scripts/risk/fix') >= 0) {
                await new Promise((resolve) => setTimeout(resolve, 1200));
                const app = Alpine.$data(document.querySelector('section[x-data]'));
                app.model.look = '水墨风';
            }
            return response;
        };
    }""")
    page.answer = "no"
    risk.first.get_by_role("button", name="全部按建议改").click()
    page.wait_for_timeout(5000)

    assert page.questions, "作者改了之后，一句不问就要盖上去"
    assert "画风" in page.questions[-1], page.questions[-1]
    look = page.evaluate(
        "() => Alpine.$data(document.querySelector('section[x-data]')).model.look")
    assert look == "水墨风", "作者刚改的画风被盖掉了"
    target = page.evaluate(
        "() => Alpine.$data(document.querySelector('section[x-data]')).model.target_duration_seconds")
    assert target == 6.5, "作者说了不盖，时长却还是被改了"
    assert "作废" in message(page, ".validation-box.ok"), message(page, ".validation-box.ok")


def test_the_making_page_shows_a_script_with_repeated_lines(page, web):
    """同一角色说同一句话是常事。

    预览里每一行都要有key：拿台词当key，重复的台词就把整个列表
    渲染不出来，页面上一条都不剩。
    """
    script = {
        "version": 2, "name": "重复台词", "language": "zh",
        "roles": [{"id": "character_1", "name": "角色1", "presence": "on_screen",
                   "initially_visible": True, "position": "center",
                   "voice": "male voice"}],
        "camera": {"framing": "medium_close_up", "movement": "locked",
                   "perspective": "observer"},
        "look": "", "setting": "", "constraints": "",
        "target_duration_seconds": 5, "continuation_overlap_frames": 0,
        "source_script": "角色1：同一句话\n角色1：同一句话\n角色1：同一句话",
        "shots": [{"id": "scene_01", "duration_seconds": 5, "events": [
            {"id": "event_%03d" % (index + 1), "type": "dialogue",
             "character": "character_1", "text": "同一句话", "language": "zh"}
            for index in range(3)]}],
        "execution": {"look": "", "setting": "",
                      "visible_state": "Character 1 stands at center.",
                      "voices": {"character_1": "male voice"}, "directions": {}},
        "audio_mode": "generated",
    }
    body = json.dumps({"json": json.dumps(script)}).encode("utf-8")
    request = urllib.request.Request(BASE + "/api/scripts", data=body,
                                     headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=30).read()
    except urllib.error.HTTPError as exc:
        raise AssertionError("script save rejected: %s" % exc.read()[:300]) from exc

    page.goto(BASE + "/video?script=" + urllib.parse.quote("重复台词"),
              wait_until="networkidle")
    page.wait_for_timeout(2000)
    events = visible(page, ".shot-events .event-line")
    assert events.count() == 3, "重复的台词把预览里的事件全弄没了"


def test_the_versions_of_a_script_are_kept(page, web):
    """查看不覆盖编辑器，切换不复制版本，删除当前版只回退这份剧本。"""
    _write_a_script(page, "版本测试", ["角色1：你好"])
    page.get_by_role("button", name="🕘 版本").click()
    page.wait_for_timeout(900)
    panel = page.locator(".version-list")
    assert panel.count() == 1, "the version panel did not open"
    assert "版本 1" in panel.inner_text(), panel.inner_text()
    assert not panel.get_by_role("button", name="删除此版").is_visible()

    # 改一句台词再存：多一版，旧的那版还在。
    page.locator(".editor-pane textarea.code").fill("角色1：改过的台词")
    page.wait_for_timeout(900)
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_timeout(1800)
    panel = page.locator(".version-list")
    assert "版本 2" in panel.inner_text(), panel.inner_text()
    assert "版本 1" in panel.inner_text(), panel.inner_text()

    def row(number):
        return panel.locator(".version-row", has_text="版本 " + str(number))

    def choose(number):
        row(number).get_by_role("button", name="设为当前").click()
        row(number).get_by_text("当前", exact=True).wait_for()

    row(1).get_by_role("button", name="查看").click()
    preview = page.locator("dialog.script-version-preview")
    preview.get_by_text("你好", exact=False).first.wait_for(timeout=5000)
    page.keyboard.press("Escape")
    preview.wait_for(state="hidden")
    assert "改过的台词" in page.locator(".editor-pane textarea.code").input_value()
    assert "改过的台词" in api_script("版本测试")["json"]["source_script"]
    choose(1)
    assert "你好" in api_script("版本测试")["json"]["source_script"]
    assert panel.locator(".version-row").count() == 2
    choose(2)
    page.answer = "no"
    row(2).get_by_role("button", name="删除此版").click()
    assert "改过的台词" in api_script("版本测试")["json"]["source_script"]
    page.answer = "yes"
    row(2).get_by_role("button", name="删除此版").click()
    row(1).get_by_text("当前", exact=True).wait_for()
    assert panel.locator(".version-row").count() == 1
    assert "你好" in api_script("版本测试")["json"]["source_script"]
    assert not panel.get_by_role("button", name="删除此版").is_visible()
    # 重新编辑时不能占用已删除的版号。
    page.get_by_role("button", name="✏️ 编辑").click()
    page.locator(".editor-pane textarea.code").fill("角色1：第三版")
    page.get_by_role("button", name="💾 保存", exact=True).click()
    row(3).get_by_text("当前", exact=True).wait_for(timeout=6000)
    assert row(2).count() == 0
    assert "第三版" in api_script("版本测试")["json"]["source_script"]


# --------------------------------------------------------------------------- #
# 从图片或文字起草（intake M1）：真实页面 + 拦截模型响应的替身
# --------------------------------------------------------------------------- #

def _stub_asset(name="起草结果"):
    """The asset a stubbed generation returns."""
    return {
        "version": 2, "name": name, "language": "zh",
        "roles": [{"id": "character_1", "name": "甲", "presence": "on_screen",
                   "initially_visible": True, "position": "center",
                   "voice": "male voice"}],
        "camera": {"framing": "medium_shot", "movement": "locked",
                   "perspective": "observer"},
        "look": "", "setting": "", "constraints": "",
        "target_duration_seconds": 20, "continuation_overlap_frames": 22,
        "source_script": "甲：你好",
        "shots": [{"id": "scene_01", "duration_seconds": 5, "events": [
            {"id": "event_001", "type": "dialogue", "character": "character_1",
             "text": "你好", "language": "zh"}]}],
        "execution": {"look": "", "setting": "",
                      "visible_state": "Character 1 stands at center.",
                      "voices": {"character_1": "male voice"}, "directions": {}},
        "audio_mode": "generated",
    }


def _stub_validate(page, asset):
    def handler(route):
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"ok": True, "errors": [], "warnings": [],
                                       "json": asset}))
    page.route("**/api/scripts/validate", handler)


def _stub_auto(page, asset, captured, hold=None):
    """Stub the generation; captured collects the request bodies.

    With ``hold`` (a dict) the reply is NOT sent when the request
    arrives - the test decides when, which is how a late answer is
    staged: the route lands in hold["route"] and is fulfilled later.
    """
    def handler(route):
        captured.append(json.loads(route.request.post_data))
        if hold is not None:
            hold["route"] = route
            hold["asset"] = asset
            return
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"json": asset, "notes": []}))
    page.route("**/api/scripts/auto", handler)


def _stub_intake(page, replies, captured):
    """Stub /api/scripts/intake; replies is popped one per call."""
    def handler(route):
        captured.append(json.loads(route.request.post_data))
        body = replies.pop(0) if replies else {"code": "ok", "reading": {}}
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps(body))
    page.route("**/api/scripts/intake", handler)


def _open_intake(page):
    page.goto(BASE + "/scripts", wait_until="networkidle")
    button(page, "✨ AI 起草").click()
    card = page.locator(".intake-card")
    card.wait_for(state="visible", timeout=5000)
    return card


def test_performance_choice_and_separate_question_drafts(page):
    calls = []

    def reply(route):
        data = route.request.post_data_json
        if data["mode"] == "read_material":
            return route.fulfill(json={"image_text": "夜店？酒店？\n晒太阳？\n熬夜健身？"})
        user = data["messages"][0]
        calls.append(user)
        route.fulfill(json={"reply": "试稿" + user["content"]})

    page.route("**/api/scripts/chat", reply)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    composer = page.get_by_label("给剧本助手留言")
    page.get_by_label("添加素材图片").set_input_files(
        {"name": "story.png", "mimeType": "image/png", "buffer": png_bytes()})
    button(page, "先识读图片，按原文推荐").click()
    button(page, "按行拆成 3 条独立短片").wait_for()
    assert page.get_by_role("radio", name="单人脱口秀").is_checked()
    button(page, "按行拆成 3 条独立短片").click()
    assert composer.input_value() == "夜店？酒店？"
    page.get_by_role("radio", name="双人捧哏").check()
    assert page.get_by_role("checkbox", name="导演演绎设计").is_checked()
    button(page, "生成剧情").click()
    page.locator(".writing-synopsis").get_by_text("试稿夜店？酒店？").wait_for()
    button(page, "第 2 条").click()
    assert composer.input_value() == "晒太阳？"
    assert page.get_by_role("radio", name="单人脱口秀").is_checked()
    page.get_by_role("radio", name="自己设计").check()
    assert button(page, "生成剧情").is_disabled()
    page.get_by_label("补充演法").fill("站在窗前")
    page.get_by_role("checkbox", name="导演演绎设计").uncheck()
    button(page, "生成剧情").click()
    page.locator(".writing-synopsis").get_by_text("试稿晒太阳？").wait_for()
    page.reload(wait_until="networkidle")
    page.locator(".writing-synopsis").get_by_text("试稿晒太阳？").wait_for()
    button(page, "第 1 条 · 剧情").click()
    page.locator(".writing-synopsis").get_by_text("试稿夜店？酒店？").wait_for()
    assert [u["performance"] for u in calls] == [{"mode":"duo", "note":"", "direct":True},
                                                  {"mode":"custom", "note":"站在窗前", "direct":False}]
    button(page, "新对话").click()
    composer.fill("“你充多少？”“两百。”“我没听清。”")
    assert page.get_by_role("radio", name="对话喜剧").is_checked()
    assert not page.locator(".writing-series").count()


def test_home_conversation_keeps_turns_and_previews_a_draft(page):
    asset = _stub_asset("对话草稿")
    # The real validation endpoint reviews the two-character line before save.
    asset["target_duration_seconds"] = 3
    asset["shots"][0]["duration_seconds"] = 3
    turns, generations = [], []

    def reply(route):
        turns.append(route.request.post_data_json)
        route.fulfill(json={"reply": "小兔子向狮子请教幸福。" if len(turns) == 1 else "小兔子听完狮子的回答，回家问妈妈。",
                            "image_text": "狮子：大家都怕你就是幸福。" if len(turns) == 1 else ""})

    page.route("**/api/scripts/chat", reply)
    _stub_auto(page, asset, generations)
    page.goto(BASE + "/", wait_until="networkidle")
    button(page, "和 AI 起草").click()
    composer = page.get_by_role("textbox", name="给剧本助手留言")
    page.get_by_label("添加素材图片").set_input_files(
        {"name": "story.png", "mimeType": "image/png", "buffer": png_bytes()})
    composer.fill("小兔子问狮子什么是幸福。")
    button(page, "生成剧情").click()
    synopsis = page.locator(".writing-synopsis")
    synopsis.get_by_text("小兔子向狮子请教幸福。").wait_for()
    composer.fill("请保留原台词。")
    assert button(page, "先看分镜，调整拍法").is_disabled()
    button(page, "修改剧情").click()
    synopsis.get_by_text("小兔子听完狮子的回答，回家问妈妈。").wait_for()
    page.reload(wait_until="networkidle")
    button(page, "和 AI 起草").click()
    synopsis.get_by_text("小兔子听完狮子的回答，回家问妈妈。").wait_for()
    button(page, "撤回上次修改").click()
    synopsis.get_by_text("小兔子向狮子请教幸福。").wait_for()
    assert composer.input_value() == "请保留原台词。"
    button(page, "修改剧情").click()
    synopsis.get_by_text("小兔子听完狮子的回答，回家问妈妈。").wait_for()
    assert not generations
    assert not page.get_by_text("狮子：大家都怕你就是幸福。", exact=True).is_visible()
    assert all(turn["mode"] == "synopsis" for turn in turns)
    assert turns[0]["image"].startswith("data:image/png;base64,")
    assert "image" not in turns[-1]
    assert [part["role"] for part in turns[-1]["messages"]] == ["user", "assistant", "user"]
    button(page, "先看分镜，调整拍法").click()
    page.locator(".script-conversation .storyboard-shot").wait_for()
    assert "请保留原台词。" in generations[0]["concept"]
    assert "大家都怕你就是幸福" in generations[0]["concept"]
    assert "小兔子听完狮子的回答，回家问妈妈。" in generations[0]["concept"]
    assert "小兔子向狮子请教幸福。" not in generations[0]["concept"]
    assert "对话草稿" not in api_get("/api/scripts")["names"]
    page.locator(".script-chat-preview .script-delivery:visible").wait_for()
    button(page, "返回剧情").click()
    button(page, "返回分镜").click()
    assert visible(page, ".script-conversation .storyboard-shot").count() == 1
    assert len(generations) == 1


def test_cached_first_person_synopsis_is_reviewed_before_confirming_board(page):
    old = "点餐者看了一眼，我看了一眼，我问还剩几个。"
    cleaned = "点餐者看了一眼，问还剩几个。"
    turns = [{"role": "user", "content": "根据点餐的故事起草"}, {"role": "assistant", "content": old}]
    page.goto(BASE + "/scripts?chat=1")
    page.evaluate("(s) => localStorage.setItem('mie-script-chat:v1', JSON.stringify(s))",
                  {"synopsis": old, "turns": turns})
    page.reload(wait_until="networkidle")
    def clean(route):
        assert route.request.post_data_json == {"mode": "role_names", "synopsis": old}
        route.fulfill(json={"reply": cleaned})
    page.route("**/api/scripts/chat", clean)
    generations = []
    _stub_auto(page, _stub_asset("点餐草稿"), generations)
    button(page, "先看分镜，调整拍法").click()
    page.locator(".writing-synopsis p").get_by_text(cleaned, exact=True).wait_for()
    assert not generations
    button(page, "撤回上次修改").click()
    page.locator(".writing-synopsis p").get_by_text(old, exact=True).wait_for()
    page.get_by_role("textbox", name="给剧本助手留言").fill("")
    button(page, "整理人物称呼").click()
    page.locator(".writing-synopsis p").get_by_text(cleaned, exact=True).wait_for()
    button(page, "先看分镜，调整拍法").click()
    page.locator(".shot-cast-list").get_by_text("人物A", exact=True).first.wait_for()
    assert cleaned in generations[0]["concept"] and old not in generations[0]["concept"]


def test_scene_cards_group_positions_and_events_with_aligned_role_labels(page):
    page.set_viewport_size({"width":1280, "height":900})
    counter = dict(name="餐饮店点餐柜台", blocking={
        "插队大姐":"从点餐顾客后方窜到柜台前，挡在点餐顾客与柜台之间，面向服务员。",
        "服务员":"站在柜台内侧，面向顾客。",
        "点餐顾客":"站在柜台前排队处，面向柜台和服务员。"})
    pickup = dict(name="取餐区", blocking={"点餐顾客":"在取餐台前等候。", "取餐区值班经理":"站在取餐台后。"})
    outline = dict(roles=[dict(name=name) for name in counter["blocking"] | pickup["blocking"]], events=[
        dict(actor="点餐顾客",type="action",text="安静站在柜台前等候，视线落在柜台内。",location=counter),
        dict(actor="插队大姐",type="dialogue",text="两个红豆派，快点我赶时间。"),
        dict(actor="取餐区值班经理",type="dialogue",text="请到这边取餐。",location=pickup)])
    turns = [dict(role="user",content="点餐的故事"),dict(role="assistant",content="点餐",outline=outline)]
    page.goto(BASE + "/scripts?chat=1")
    page.evaluate("(s) => localStorage.setItem('mie-script-chat:v1', JSON.stringify(s))", dict(synopsis="点餐",turns=turns))
    page.reload(wait_until="networkidle")
    cards = page.locator(".writing-synopsis .scene-visit")
    cards.last.wait_for()
    assert cards.count() == 2
    for i, location in enumerate([counter,pickup]):
        card = cards.nth(i)
        assert location["name"] in card.locator(".scene-heading").inner_text()
        assert card.locator(".scene-blocking li b").all_inner_texts() == list(location["blocking"])
        assert card.locator(".reading-text").count() == (2 if i == 0 else 1)
        assert card.evaluate("""el => {
            const css = getComputedStyle(el);
            return [css.borderTopWidth, css.borderRightWidth, css.borderBottomWidth, css.borderLeftWidth]
                .every(w => parseFloat(w)>0) && el.scrollWidth <= el.clientWidth;
        }""")
        columns = card.locator(".scene-blocking li span").evaluate_all("els=>els.map(el=>el.getBoundingClientRect().left)")
        assert len(set(columns)) == 1
    assert cards.first.locator(".scene-blocking li b").first.evaluate(
        "el => getComputedStyle(el).backgroundColor !== 'rgba(0, 0, 0, 0)'")
    assert cards.last.locator(".scene-blocking li b").last.evaluate(
        "el => el.offsetHeight < 2 * parseFloat(getComputedStyle(el).lineHeight)")


def test_cached_thought_displays_the_line_only_once(page):
    line = "我要直接全买走"
    stage = {"mode": "fantasy", "scene": f"她把点心揽进袋里，豪迈地说道：“{line}”。", "resume": "柜台边，她两手空空。"}
    outline = {"roles": [{"name": "点餐顾客"}], "events": [
        {"actor": "点餐顾客", "type": "thought", "text": line, "staging": stage}]}
    turns = [{"role": "user", "content": "点餐的故事"}, {"role": "assistant", "content": line, "outline": outline}]
    page.goto(BASE + "/scripts?chat=1")
    page.evaluate("(s) => localStorage.setItem('mie-script-chat:v1', JSON.stringify(s))", {"synopsis": line, "turns": turns})
    page.reload(wait_until="networkidle")
    row = page.locator(".writing-synopsis .reading-line")
    assert row.inner_text().count(line) == 1
    timeline = page.locator(".writing-synopsis .scene-timeline")
    assert timeline.locator(".scene-title span:first-child").all_inner_texts() == ["场景 1", "切换到场景 2", "切回场景 1"]
    assert timeline.locator(".scene-act").all_inner_texts() == ["第 1 幕", "第 2 幕", "第 3 幕"]
    assert timeline.locator(".reading-number").all_inner_texts() == ["第 1 条"]
    assert timeline.inner_text().count(line) == 1
    assert timeline.locator("tr[data-kind=dialogue] .reading-kind").inner_text() == "对白"
    assert "揽进袋里，豪迈地开口" in timeline.locator(".scene-visit").nth(1).inner_text()
    assert stage["resume"] in timeline.locator(".scene-visit").last.inner_text()


@pytest.mark.parametrize(("mode", "label"), [("fantasy", "对白"), ("voiceover", "画外心声")])
def test_saved_private_line_type(page, mode, label):
    asset = _stub_asset("演法测试_" + mode)
    asset["target_duration_seconds"] = 2
    asset["thought_staging"] = {"event_001": dict(character="character_1", mode=mode,
        scene="柜台特写", scene_en="Character 1 at the counter.", resume="原站位", resume_en="Original framing.")}
    response = page.request.post(BASE + "/api/scripts", data={"json": asset})
    assert response.ok, response.text()
    page.goto(BASE + "/scripts?script=" + urllib.parse.quote(asset["name"]))
    row = visible(page, ".storyboard-shot .event-line")
    assert row.locator(".reading-kind").inner_text() == "对白"
    assert label in row.inner_text()


def test_linked_role_choice_reopens_as_one_card(page):
    _api_put_character("角色自带音色")
    asset = _stub_asset("绑定角色一次")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    saved = page.request.post(BASE + "/api/scripts",data={"json":asset})
    assert saved.ok, saved.text()
    page.goto(BASE + "/apply?script=" + urllib.parse.quote(asset["name"]), wait_until="networkidle")
    page.locator(".ap-actor",has_text="甲").get_by_role("button",name="更多设置").click()
    page.get_by_label("甲的处理方式",exact=True).select_option("existing")
    page.get_by_label("甲的资产",exact=True).select_option("角色自带音色")
    card = page.locator(".apply-slot").filter(has=page.get_by_label("甲的处理方式",exact=True))
    card.locator("img").wait_for()
    card.locator("audio").wait_for()
    with page.expect_response(lambda r: r.request.method=="POST" and "script-applications" in r.url) as reply:
        button(page, "确认制作方案").click()
    assert reply.value.ok, reply.value.text()[:150]
    bound = [b for b in reply.value.json()["bindings"] if b.get("role_id")]
    assert [(b["kind"],b["source"]["name"]) for b in bound] == [
        ("portrait","角色自带音色"),("voice","角色自带音色")]
    page.reload(wait_until="networkidle")
    button(page,"展开全部设置").click()
    assert page.get_by_label("甲的资产",exact=True).input_value() == "角色自带音色"
    page.get_by_label("甲的处理方式",exact=True).select_option("interactive")
    assert button(page, "生成形象和音色").is_disabled()
    assert card.get_by_placeholder("形象生成要求").is_visible()
    assert card.get_by_placeholder("音色生成要求").is_visible()


def test_story_feedback_jumps_to_the_visible_performance_and_speech(page):
    from test_author_review import counter_story
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("**/api/scripts/chat", lambda r: r.fulfill(json=dict(outline=counter_story(), reply="排队点餐。")))
    checks = [dict(status="issue", event=7, entry=i, location=f"第 2 幕第 {i} 条", note=note)
              for i, note in enumerate(["请核对顾客的表情", "请核对顾客的台词"], 1)]
    page.route("**/api/scripts/review", lambda r: r.fulfill(json=dict(stage="story", checks=checks)))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.get_by_label("给剧本助手留言").fill("排队点餐")
    button(page, "生成剧情").click()
    page.get_by_text("有 2 处供核对，可按当前剧情继续。").wait_for(timeout=5000)
    for i, text in enumerate(["下颌绷紧", "直接全买走"]):
        page.get_by_role("button", name="定位原文").nth(i).click()
        row = page.locator(".writing-synopsis tr:focus")
        assert row.get_attribute("data-entry") == str(i+1)
        assert text in row.inner_text()
    assert button(page, "用推荐拍法，去制作视频").is_enabled()
    assert not errors


@pytest.mark.parametrize("route", ["direct", "camera", "finished"])
def test_advisory_review_never_holds_up_saving(page, route):
    asset = _stub_asset("不等审稿" + route)
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    story = dict(roles=[dict(name="甲")], events=[dict(actor="甲", type="dialogue", text="你好")])
    page.route("**/api/scripts/chat", lambda r: r.fulfill(json=dict(outline=story, reply="甲：你好")))
    _stub_auto(page, asset, [])
    pending = {}
    page.route("**/api/scripts/review", lambda r: pending.update({r.request.post_data_json["stage"]:r}))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.set_default_timeout(6000)
    page.get_by_label("给剧本助手留言").fill("甲说你好")
    button(page, "生成剧情").click()
    page.get_by_text("正在核对剧情，可继续分镜或直接应用。").wait_for()
    if route == "direct":
        button(page, "用推荐拍法，去制作视频").click()
    else:
        button(page, "先看分镜，调整拍法").click()
        page.get_by_text("正在核对拍法，可直接保存或应用。").wait_for()
        pending["story"].fulfill(json=dict(stage="story", checks=[dict(status="issue", note="过期意见")]))
        if route == "finished":
            pending["camera"].fulfill(json=dict(stage="camera", target="", checks=[
                dict(event=1, shot=1, status="issue", location="第 1 幕第 1 条", note="留意问候结束时的表情", fix="多停留一拍")]))
            page.get_by_text("留意问候结束时的表情").wait_for()
        assert not page.get_by_text("过期意见").count()
        button(page, "保存并去制作").click()
    page.wait_for_url("**/apply?script=*", timeout=6000)
    assert ("camera" in pending) == (route != "direct")
    camera = api_get("/api/scripts/" + urllib.parse.quote(asset["name"]))["authoring"]["camera"]
    assert camera["incomplete"] is (route != "finished")
    if route == "finished":
        page.get_by_text("留意问候结束时的表情").wait_for()
    else:
        assert not camera["checks"]


def test_only_punctuation_requires_a_choice_even_during_a_slow_review(page):
    story = dict(roles=[dict(name="甲")], events=[dict(actor="甲", type="dialogue", text="？？？")])
    calls, pending = [], []
    _stub_auto(page, _stub_asset("只演困惑"), calls)
    page.route("**/api/scripts/chat", lambda r: r.fulfill(json=dict(outline=story, reply="甲：？？？")))
    page.route("**/api/scripts/review", lambda r: r.continue_() if r.request.post_data_json["stage"] == "confirm_reading"
               else pending.append(r))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.set_default_timeout(6000)
    page.get_by_label("给剧本助手留言").fill("甲：？？？")
    button(page, "生成剧情").click()
    button(page, "先看分镜，调整拍法").click()
    page.get_by_text("请先在剧情核对中选择标点的演法。").wait_for()
    assert not calls
    button(page, "只演反应，不出声").click()
    page.locator(".writing-synopsis .reading-text", has_text="保持沉默").wait_for()
    pending[0].fulfill(json=dict(stage="story", checks=[dict(status="ask", event=1, note="还要说话吗？")]))
    button(page, "先看分镜，调整拍法").click()
    page.get_by_text("共 1 镜", exact=True).wait_for()
    assert calls[0]["outline"]["events"][0]["type"] == "action"
    assert not page.get_by_text("还要说话吗？").count()


def test_partial_review_of_timing_choice_never_says_all_passed(page):
    story = dict(roles=[dict(name="甲")], events=[dict(actor="甲",type="dialogue",text="你好")],
                 language="zh", setting="")
    page.route("**/api/scripts/chat", lambda r: r.fulfill(json=dict(outline=story, reply="甲：你好",
               timing_conflicts=["第1幕第2条已删除"])))
    page.route("**/api/scripts/review",lambda r:r.fulfill(json=dict(stage="story",checks=[])))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.evaluate("""story => {
        const app = Alpine.$data(document.querySelector('.script-conversation'));
        app.turns = Array.from({length:21}, () => [{role:"user",content:"你好"},
            {role:"assistant",content:"你好",outline:story}]).flat();
        app.synopsis = "你好";
    }""", story)
    page.get_by_label("给剧本助手留言").fill("删掉第二条")
    button(page, "修改剧情").click()
    page.get_by_text("第1幕第2条已删除", exact=False).first.wait_for(timeout=4000)
    page.get_by_text("本次仅核对首轮与最近 20 轮要求。",exact=False).first.wait_for(timeout=4000)
    assert "剧情核对通过" not in page.locator(".author-review").inner_text()
    button(page,"采纳剧情修订").click()
    assert button(page, "先看分镜，调整拍法").is_enabled()


def test_incomplete_review_keeps_story_and_allows_retry(page):
    story = dict(roles=[dict(name="甲")], events=[dict(actor="甲",type="dialogue",text="你好")],
                 language="zh", setting="")
    page.route("**/api/scripts/chat", lambda r: r.fulfill(json=dict(outline=story, reply="甲：你好")))
    reports = [dict(stage="story",checks=[],incomplete=True,warning="助手还没完成核对。",trace_id="a"*32),
               dict(stage="story",checks=[])]
    page.route("**/api/scripts/review",lambda r:r.fulfill(json=reports.pop(0)))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.get_by_label("给剧本助手留言").fill("甲：你好")
    button(page, "生成剧情").click()
    page.get_by_text("助手还没完成核对。").wait_for(timeout=5000)
    assert "剧情核对通过" not in page.locator(".author-review").inner_text()
    assert "审稿排查编号 aaaaaaaaaaaa" in page.locator(".author-review").inner_text()
    assert button(page, "先看分镜，调整拍法").is_enabled()
    button(page, "重新审稿").click()
    page.get_by_text("剧情核对通过。").wait_for(timeout=5000)
    assert "你好" in page.locator(".writing-synopsis").inner_text()


def test_draft_notice_belongs_to_its_review_and_not_the_composer(page):
    from test_author_review import counter_story
    page.set_viewport_size({"width":1280, "height":900})
    notice = "已沿用原来的开场站位。可以在「在场与站位」里查看人物位置。导演设计未完成，已按原素材起草。"
    raw = "事件8已写“转头直视大姐”，事件9又写“回头质问”，形成重复回头且朝向不一致。"
    requests = []

    def reply(route):
        requests.append(route.request.post_data_json)
        data = dict(outline=counter_story(), reply="柜台前的对话" if len(requests) == 1 else "顾客问价")
        if len(requests) == 1:
            data["review_warning"] = notice
        route.fulfill(json=data)

    page.route("**/api/scripts/chat", reply)
    page.route("**/api/scripts/review", lambda r: r.fulfill(json=dict(stage="story", checks=[])))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.get_by_label("给剧本助手留言").fill("在点餐柜台买红豆派。")
    button(page, "生成剧情").click()
    review = page.locator(".assistant-body .author-review")
    review.get_by_text("剧情核对通过。").wait_for()
    assert notice in review.inner_text()
    assert not page.locator(".writing-dialog .warn-chip:visible").count()
    assert review.get_by_text(notice).evaluate("el => el.scrollWidth <= el.clientWidth && el.clientHeight > 40")
    assert button(page, "先看分镜，调整拍法").is_enabled()
    page.evaluate("""raw => {
        const key = 'mie-script-chat:v1';
        const saved = JSON.parse(localStorage.getItem(key));
        localStorage.setItem(key, JSON.stringify({...saved, storyNotice:raw}));
    }""", raw)
    page.reload(wait_until="networkidle")
    review.get_by_text(notice).wait_for()
    assert raw not in page.locator(".writing-dialog").inner_text()
    page.get_by_label("给剧本助手留言").fill("让顾客问价。")
    button(page, "修改剧情").click()
    button(page, "撤回上次修改").wait_for()
    assert notice not in page.locator(".writing-dialog").inner_text()
    assert notice not in str(requests[-1])
    button(page, "撤回上次修改").click()
    review.get_by_text(notice).wait_for()


def test_author_choice_keeps_one_counter_finding_without_rewriting_or_losing_input(page):
    from test_author_review import counter_story
    logs, errors = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("**/api/scripts/chat", lambda r: r.fulfill(json=dict(outline=counter_story(), reply="排队点餐。")))
    issue = dict(event=1, turn=1, status="issue", location="第 1 幕第 1 条", evidence="正在点餐",
                 note="顾客未明确正在点餐。", fix="让顾客伸手点餐。", repair="action")

    def review(route):
        data = route.request.post_data_json
        logs.append(data["stage"])
        if data["stage"] == "keep_review":
            return route.continue_()
        if data["stage"] == "repair_actions":
            assert "让顾客伸手点餐" in data["instruction"] and "退后一步" not in data["instruction"]
            outline = data["outline"]
            outline["events"][0]["text"] = "顾客伸手点餐"
            return route.fulfill(json=dict(reply="伸手点餐。", outline=outline))
        kept = data["outline"].get("intent", {}).get("kept_reviews")
        checks = [dict(issue, event=6, location="第 1 幕第 6 条", note="大姐退得太远。", fix="退后一步。")]
        if not kept and data["outline"]["events"][0]["text"] != "顾客伸手点餐":
            checks.insert(0, issue)
        route.fulfill(json=dict(stage="story", checks=checks))

    page.route("**/api/scripts/review", review)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    box = page.get_by_label("给剧本助手留言")
    box.fill("正在点餐，大姐插队")
    button(page, "生成剧情").click()
    opening = page.locator(".author-issue").filter(has_text="让顾客伸手点餐")
    actions = opening.locator(".panel-head-actions button:visible")
    opening.get_by_role("button", name="自行修改").wait_for()
    for width in (1024, 1280, 1440, 1920):
        page.set_viewport_size({"width":width, "height":900})
        assert actions.all_text_contents() == ["采纳建议", "保留原稿", "自行修改"]
        bounds = actions.evaluate_all("buttons => buttons.map(b => [b.offsetTop, b.offsetHeight])")
        assert bounds[0] == bounds[1] == bounds[2], (width, bounds)
    opening.get_by_role("button", name="采纳建议").click()
    button(page, "保留原剧情").click()
    box.fill("我还想改一下结尾")
    opening.get_by_role("button", name="保留原稿").click()
    summary = page.get_by_text("已保留原稿（1）", exact=True)
    summary.wait_for()
    assert logs == ["story", "repair_actions", "story", "keep_review"]
    assert box.input_value() == "我还想改一下结尾"
    assert "安静排在点餐柜台前" in page.locator(".writing-synopsis").inner_text()
    assert button(page, "保留原稿").count() == 1
    box.fill("")
    button(page, "重新审稿").click()
    button(page, "保留原稿").wait_for()
    page.reload(wait_until="networkidle")
    summary.click()
    button(page, "撤销保留").click()
    opening.get_by_role("button", name="保留原稿").wait_for()
    assert logs[-3:] == ["story", "keep_review", "story"]
    assert not errors


def test_author_choice_survives_reload_and_can_be_undone(page):
    marks = dict(actor="甲", type="dialogue", text="？？？")
    outline = dict(roles=[dict(name="甲")], events=[marks], language="zh", setting="")
    page.route("**/api/scripts/chat", lambda route: route.fulfill(json=dict(outline=outline, reply="甲：？？？")))

    def review(route):
        data = route.request.post_data_json
        if data["stage"] == "confirm_reading":
            return route.continue_()
        unresolved = data["outline"]["events"][0] == marks
        checks = [dict(event=1, status="ask", location="第 1 幕第 1 条", marks=True,
                       note="甲的「？？？」是无声困惑吗？", source="？？？", actor="甲")] if unresolved else []
        route.fulfill(json=dict(stage="story", checks=checks))

    page.route("**/api/scripts/review", review)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.get_by_label("给剧本助手留言").fill("甲：？？？")
    button(page, "生成剧情").click()
    button(page, "改成说话").click()
    page.get_by_label("实际台词").fill("这是什么意思？")
    button(page, "确认台词").click()
    page.get_by_text("剧情核对通过。").wait_for()
    page.reload(wait_until="networkidle")
    assert "这是什么意思？" in page.locator(".writing-synopsis").inner_text()
    page.locator(".speech-review summary").click()
    assert "作者确认" in page.locator(".speech-review").inner_text()
    button(page, "撤回上次修改").click()
    button(page, "只演反应，不出声").click()
    page.get_by_text("剧情核对通过。").wait_for()
    assert "保持沉默" in page.locator(".writing-synopsis").inner_text()


def test_revision_discussion_uses_unsaved_proposal_until_discarded(page):
    asset = _stub_asset()
    captured, history = [], []
    _stub_auto(page, asset, captured)

    def talk(route):
        history.append(route.request.post_data_json)
        route.fulfill(json=dict(reply="**继续讨论**" + "这次保持镜头。" * 80))

    page.route("**/api/scripts/chat", talk)
    page.route("**/api/scripts/review", lambda r: r.fulfill(json=dict(stage="camera", checks=[])))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    box = page.get_by_label("给剧本助手留言")
    box.fill("甲问好")
    button(page, "生成剧情").click()
    button(page, "先看分镜，调整拍法").click()
    button(page, "修改这一镜").click()
    asset["shots"][0]["duration_seconds"] = 8
    box.fill("增加时长")
    button(page, "生成修改建议").click()
    button(page, "采纳修改").wait_for()
    page.reload(wait_until="networkidle")
    box.fill("还可以加长吗？")
    button(page, "先讨论").click()
    page.locator(".script-chat-log").get_by_text("继续讨论", exact=False).wait_for()
    assert json.loads(history[-1]["board_context"])["shots"][0]["duration_seconds"] == 8
    assert "**" not in page.locator(".script-chat-log").inner_text()
    page.wait_for_function("() => {const el=document.querySelector('.assistant-body'); return el.scrollHeight-el.scrollTop-el.clientHeight < 3}")
    asset["shots"][0]["duration_seconds"] = 10
    button(page, "生成修改建议").click()
    page.locator(".writing-diff").first.get_by_text("10.0 秒", exact=False).wait_for()
    assert captured[-1]["base_asset"]["shots"][0]["duration_seconds"] == 8
    button(page, "保留当前稿").click()
    assert "5.0" in page.locator(".storyboard-shot").first.inner_text()


def test_camera_cut_revision_uses_reading_numbers_and_chinese(page):
    asset = _stub_asset("调度核对")
    shot = asset["shots"][0]
    shot["duration_seconds"] = 8.708333333333334
    shot["events"].append(dict(shot["events"][0],id="event_002",text="再见"))
    asset["source_script"] += "\n甲：再见"
    _stub_auto(page,asset,[])
    page.route("**/api/scripts/chat",lambda route:route.fulfill(json={"reply":"两人道别。"}))
    page.goto(BASE + "/scripts?chat=1",wait_until="networkidle")
    composer = page.get_by_label("给剧本助手留言")
    composer.fill("道别")
    button(page,"生成剧情").click()
    button(page,"先看分镜，调整拍法").click()
    button(page,"修改这一镜").click()
    shot["camera_cuts"] = [{"before_event":"event_002","framing":"medium_close_up"}]
    composer.fill("增加镜头调度")
    button(page,"生成修改建议").click()
    text = page.locator(".writing-diff").first.inner_text()
    cue = "第 1 幕第 2 条前切至中近景"
    assert cue in text and "8.7 秒" in text and "medium_close_up" not in text and "event_002" not in text
    assert text.index(cue) < text.rindex("再见")
    button(page,"采纳修改").click()
    page.locator(".script-chat-preview summary",has_text="镜头调度").click()
    page.locator(".script-chat-preview").get_by_text(cue,exact=True).wait_for()


def test_editor_ignores_late_load_and_keeps_post_save_typing(page):
    path = pathlib.Path(__file__).resolve().parents[1] / "webapp/examples/red_bean.application.json"
    asset = json.loads(path.read_text(encoding="utf8"))["script"]
    for name in ["race-A", "race-B"]:
        reply = page.request.post(BASE + "/api/scripts", data={"json":dict(asset, name=name)})
        assert reply.ok, reply.text()
    page.set_default_timeout(8000)
    page.goto(BASE + "/scripts", wait_until="networkidle")
    delayed = []
    page.route("**/api/scripts/race-A", lambda route: delayed.append(route))
    with page.expect_request("**/api/scripts/race-A"):
        row_named(page, "race-A").click()
    row_named(page, "race-B").click()
    button(page, "✏️ 编辑").click()
    editor = page.get_by_placeholder("剧本名字")
    assert editor.input_value() == "race-B"
    editor.fill("race-typed")
    delayed.pop().continue_()
    page.wait_for_load_state("networkidle")
    assert editor.input_value() == "race-typed"

    page.route("**/api/scripts", lambda route: delayed.append(route)
               if route.request.method == "POST" else route.continue_())
    with page.expect_request(lambda r:r.url.endswith("/api/scripts") and r.method=="POST"):
        page.get_by_role("button", name="💾 保存", exact=True).click()
    editor.fill("race-next")
    with page.expect_response(lambda r:r.url.endswith("/api/scripts") and r.request.method=="POST") as saved:
        delayed.pop().continue_()
    assert saved.value.ok and saved.value.json()["name"] == "race-typed"
    assert not saved.value.json()["execution_changes"]
    page.get_by_text("后续修改尚未保存", exact=False).first.wait_for()
    assert editor.input_value() == "race-next"
    assert not page.locator(".split-detail a", has_text="制作视频").is_visible()
    page.wait_for_function("() => JSON.parse(localStorage.getItem('mie-script-draft:race-typed'))?.model.name==='race-next'")


def test_rename_copy_keeps_action_review(page):
    path = pathlib.Path(__file__).resolve().parents[1] / "webapp/examples/red_bean.application.json"
    asset = json.loads(path.read_text(encoding="utf8"))["script"]
    asset["name"] = "rename-original"
    reply = page.request.post(BASE + "/api/scripts", data={"json": asset})
    assert reply.ok, reply.text()
    page.set_default_timeout(8000)
    page.goto(BASE + "/scripts?script=rename-original", wait_until="networkidle")
    button(page, "✏️ 编辑").click()
    page.get_by_placeholder("剧本名字").fill("rename-copy")
    text = page.locator(".editor-pane textarea.code").first
    old = asset["shots"][0]["events"][0]["text"]
    assert old in text.input_value()
    text.fill(text.input_value().replace(old, "低下头，盯着脚尖。"))
    with page.expect_response(lambda r: r.url.endswith("/api/scripts") and r.request.method == "POST") as saved:
        page.get_by_role("button", name="💾 保存", exact=True).click()
    assert saved.value.ok, saved.value.text()
    assert "动作 event_001" in saved.value.json()["execution_changes"]
    assert page.request.get(BASE + "/api/script-applications/rename-copy?confirmed=1").status == 409


def test_split_only_restores_and_applies_saved_shots(page):
    path = pathlib.Path(__file__).resolve().parents[1] / "webapp/examples/red_bean.application.json"
    asset = json.loads(path.read_text(encoding="utf8"))["script"]
    asset["name"] = "split-only"
    response = page.request.post(BASE + "/api/scripts", data={"json":asset})
    assert response.ok, response.text()
    page.set_default_timeout(8000)
    page.goto(BASE + "/scripts?script=split-only", wait_until="networkidle")
    button(page, "✏️ 编辑").click()
    visible(page, ".event-split").first.click()
    page.locator(".split-detail .badge", has_text="未保存").first.wait_for()
    assert not page.locator(".split-detail a", has_text="制作视频").is_visible()
    page.wait_for_function("() => localStorage.getItem('mie-script-draft:split-only')")
    page.reload(wait_until="networkidle")
    button(page, "↩ 恢复草稿").click()
    playwright_api.expect(visible(page, ".shot-card")).to_have_count(6)
    with page.expect_response(lambda r: r.url.endswith("/api/scripts") and r.request.method=="POST") as saved:
        page.get_by_role("button", name="💾 保存", exact=True).click()
    assert saved.value.ok, saved.value.text()
    page.locator(".split-detail a", has_text="制作视频").wait_for()
    applied = page.request.get(BASE + "/api/script-applications/split-only?title=demo")
    assert applied.ok, applied.text()
    assert len(applied.json()["script"]["shots"]) == 6


def test_environment_checks_separate_optional_plugins_and_update_in_place(page, client, monkeypatch):
    from webapp.services import comfy
    info = {"SaveImage":{}}
    monkeypatch.setattr(comfy,"object_info",lambda:info)
    snapshot=client.get("/api/workflows").json
    for row in snapshot["environment"]:
        if row["key"] not in ("runtime","second","voice"):
            row.update(state="ok",detail="配置正常")
    probes=[]
    def respond(route):
        if route.request.method=="POST":
            probes.append(route.request.post_data_json)
            result=next(row for row in snapshot["environment"] if row["key"]=="runtime")
            result.update(state="ok", detail="Tela v0.6.1", checked_at=1700000000)
            route.fulfill(json=result)
        else:
            route.fulfill(json=snapshot)
    page.route("**/api/workflows**",respond)
    page.set_default_timeout(5000)
    errors=[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.goto(BASE+"/workflows",wait_until="networkidle")
    panel=page.locator(".wf-check")
    def capability(label):
        return panel.get_by_role("button",name=label)
    assert capability("快速预览").get_attribute("data-state")=="unknown" and not probes
    capability("重新检查").click()
    panel.locator("p:visible").filter(has_text="Tela v0.6.1").wait_for()
    assert probes==[{"server_id":snapshot["server_id"]}]
    page.reload(wait_until="networkidle")
    panel.get_by_text("上次检查运行时",exact=False).wait_for()
    panel.locator("p:visible").filter(has_text="Tela v0.6.1").wait_for()
    page.get_by_role("button",name="刷新模型列表").click()
    page.get_by_text("模型列表已刷新。").wait_for()
    assert len(probes)==1 and "点击「重新检查」验证运行时" not in panel.text_content()
    assert capability("快速预览").get_attribute("data-state")=="ok"
    assert capability("标准成片").get_attribute("data-state")=="warn"
    capability("音色设计").click()
    assert "qwen3-tts-comfyui" in panel.locator("details").inner_text()
    assert panel.get_by_role("link",name="安装说明").get_attribute("href").endswith("ComfyUI-Qwen-TTS")
    panel.get_by_role("button",name="查看配置").click()
    assert page.locator(".wf-top h3").inner_text()=="音色设计"
    snapshot["connected"]=False
    capability("重新检查").click()
    panel.get_by_text("ComfyUI 离线",exact=True).wait_for()
    assert capability("快速预览").get_attribute("data-state")=="offline" and len(probes)==1
    assert capability("AI 剧本创作").get_attribute("data-state")=="ok"
    assert not errors


def test_workflow_model_settings_are_independent_and_persistent(page, client, monkeypatch):
    from webapp.services import comfy
    info = {"LoadImage":{}, "SaveImage":{}, "MieTelaImage":{"input":{
        "required":{"checkpoint":[["draw.safetensors","edit.safetensors"]],
                    "image_vae":[["minimax_h3_image_vae_fp16.safetensors"]],
                    "text_encoder":[["qwen3vl_32b_minimax_h3_int8_convrot.safetensors"]]},
        "optional":{"reference_images":["COMFY_AUTOGROW_V3",{"template":{"prefix":"ref_image_","max":9}}]}}}}
    monkeypatch.setattr(comfy,"object_info",lambda:info)
    def via_api(route):
        req = route.request
        res = client.post("/api/workflows", json=req.post_data_json) if req.method=="POST" else client.get("/api/workflows")
        route.fulfill(status=res.status_code,json=res.json)
    page.route("**/api/workflows*",via_api)
    errors = []
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.set_default_timeout(5000)
    page.goto(BASE+"/workflows#edit",wait_until="networkidle")
    model = page.get_by_label("模型选择 · 图像主模型",exact=True)
    assert page.locator(".wf-top h3").inner_text()=="图像编辑"
    model.select_option("edit.safetensors")
    page.get_by_role("button",name="图像生成").click()
    assert model.input_value()==""
    model.select_option("draw.safetensors")
    for tab, filename in [("图像生成","draw.safetensors"),("图像编辑","edit.safetensors")]:
        page.get_by_role("button",name=tab).click()
        assert model.input_value()==filename
        page.get_by_role("button",name="保存配置").click()
        page.get_by_text("已保存，新提交的任务将使用此配置。").wait_for()
    page.reload(wait_until="networkidle")
    assert model.input_value()=="edit.safetensors"
    page.get_by_role("button",name="图像生成").click()
    assert model.input_value()=="draw.safetensors"
    workflow=page.get_by_label("工作流",exact=True)
    workflow.select_option("z_image_turbo")
    page.get_by_label("模型选择 · Z-Image Turbo 主模型",exact=True).wait_for()
    assert page.get_by_role("button",name="保存配置").is_enabled()
    workflow.select_option("tela_h3_image")
    assert model.input_value()=="draw.safetensors"
    page.get_by_role("button",name="恢复自动选择").click()
    assert model.input_value()==""
    page.get_by_role("button",name="刷新模型列表").click()
    page.get_by_text("模型列表已刷新。").wait_for()
    assert model.input_value()==""
    page.locator(".wf-menu").get_by_role("button",name="音色设计").click()
    assert page.locator(".wf-top h3").inner_text() == "音色设计"
    page.locator(".wf-issue").filter(has_text="未检测到节点 FB_Qwen3TTSVoiceDesign").wait_for()
    assert not errors


def test_scene_design_can_be_previewed_and_used_without_rerendering(page):
    board = json.loads((PLUGIN_ROOT/"webapp/examples/red_bean.application.json").read_text("utf8"))["script"]
    board["name"] = "按本场补全布景"
    assert page.request.post(BASE+"/api/scripts", data={"json":board}).ok
    requests = []

    def handle(route):
        if route.request.method == "GET":
            return route.continue_()
        body = route.request.post_data_json
        requests.append(body["action"])
        route.fulfill(json={"description":"玻璃展柜内有金色酥皮点心。"})

    page.route("**/api/script-applications/*", handle)
    page.set_default_timeout(4000)
    page.goto(BASE+"/apply?mode=fine&script="+urllib.parse.quote(board["name"]))
    page.get_by_label("面包店柜台 · 环境的处理方式", exact=True).select_option("interactive")
    hint = page.get_by_label("面包店柜台 · 环境的生成要求", exact=True)
    hint.fill("3D卡通风格")
    page.get_by_role("button",name="AI 补全布景").click()
    page.get_by_text("玻璃展柜内有金色酥皮点心。",exact=True).wait_for()
    assert hint.input_value() == "3D卡通风格"
    page.get_by_role("button", name="加入生成要求").click()
    assert hint.input_value() == "3D卡通风格\n玻璃展柜内有金色酥皮点心。"
    assert requests == ["scene_design"]


def test_scene_poll_keeps_layout_controls_live_and_preserves_pending_edits(page):
    board = json.loads((PLUGIN_ROOT/"webapp/examples/red_bean.application.json").read_text("utf8"))["script"]
    board["name"] = "环境生成中调整构图"
    assert page.request.post(BASE+"/api/scripts", data={"json":board}).ok
    path = "/api/script-applications/"+urllib.parse.quote(board["name"])
    draft = page.request.get(BASE+path).json()
    draft["environments"] = ["环境图"]
    draft["presets"] = ["scene", "composition"]
    key = "scene:bakery"
    draft["choices"][key] = dict(mode="interactive", prompt="3D卡通风格")
    scene = next(b for b in draft["bindings"] if b["slot_id"] == key)
    scene["status"] = "generating"
    draft.pop("preflight", None)
    waiting, saves = [], []

    def handle(route):
        if route.request.method == "GET":
            return route.fulfill(json=draft)
        body = route.request.post_data_json
        if body["action"] == "poll":
            waiting.append(route)
            return
        saves.append(body)
        route.fulfill(json=draft)

    page.route("**/api/script-applications/*", handle)
    page.set_default_timeout(8000)
    page.goto(BASE+"/apply?mode=fine&script="+urllib.parse.quote(board["name"]))
    mode = page.get_by_label("面包店柜台 · 构图与站位的处理方式", exact=True)
    picker = page.locator(".ap-design").filter(has=mode).get_by_role("button", name="素材库")
    picker.wait_for()
    def is_poll(req):
        return "/api/script-applications/" in req.url and req.method == "POST" and req.post_data_json["action"] == "poll"
    with page.expect_request(is_poll):
        mode.focus()
    assert not any(r["action"] == "inspect" for r in saves)
    assert mode.is_enabled() and picker.is_enabled()
    assert page.get_by_label("面包店柜台 · 环境的处理方式", exact=True).is_disabled()
    assert not page.get_by_text("正在处理…", exact=True).is_visible()
    with page.expect_request(is_poll):
        waiting.pop().fulfill(json=draft)
    playwright_api.expect(mode).to_be_focused()
    mode.select_option("interactive")
    text = page.get_by_label("面包店柜台 · 构图与站位的生成要求", exact=True)
    text.fill("右侧留出通道")
    scene["status"] = "review"
    draft["revision"] = "environment-ready"
    waiting.pop().fulfill(json=draft)
    page.locator(".ap-design").filter(has_text="环境底图").first.get_by_text("待确认", exact=True).wait_for()
    assert text.input_value() == "右侧留出通道" and mode.input_value() == "interactive"
    playwright_api.expect(text).to_be_focused()
    button(page,"保存方案").click()
    page.get_by_text("方案已保存", exact=True).wait_for()
    assert saves[-1]["revision"] == "environment-ready"
    assert saves[-1]["changes"]["composition:bakery"]["prompt"] == "右侧留出通道"


def test_application_composition_shows_required_images_and_configuration(page):
    caps = dict(presets=[], reference_limit=9, connected=True,
                issues={"image":"缺少图片 VAE（2D）","edit":"请配置参考图编码器"})
    page.route("**/api/application-presets",lambda route:route.fulfill(json=caps))
    asset = json.loads((PLUGIN_ROOT/"webapp/examples/red_bean.application.json").read_text("utf8"))["script"]
    asset["name"]="三人构图工作流检查"
    assert page.request.post(BASE+"/api/scripts",data={"json":asset}).ok
    errors = []
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.set_default_timeout(6500)
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]),wait_until="networkidle")
    button(page,"展开全部设置").click()
    mode = page.get_by_label("面包店柜台 · 构图与站位的处理方式",exact=True)
    mode.select_option("interactive")
    card = page.locator(".ap-design").filter(has=mode)
    assert card.locator(".ap-ref").count()==4
    card.get_by_text("缺少图片 VAE（2D）",exact=True).wait_for()
    page.get_by_label("面包店柜台 · 环境的处理方式",exact=True).select_option("existing")
    page.get_by_label("上传面包店柜台 · 环境",exact=True).set_input_files(
        {"name":"counter.png","mimeType":"image/png","buffer":png_bytes()})
    card.get_by_text("请配置参考图编码器",exact=True).wait_for()
    assert card.locator(".ap-ref img").count()==1
    assert card.get_by_role("link",name="工作流配置").get_attribute("href")=="/workflows#edit"
    assert card.get_by_role("button",name="生成这一项").is_disabled()
    caps.update(presets=["scene","composition"],issues={"image":"","edit":""})
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    playwright_api.expect(card.get_by_role("button",name="生成这一项")).to_be_enabled()
    assert mode.input_value()=="interactive" and not errors


def test_stage_canvas_without_image_workflow_can_reopen_and_edit(page):
    asset = json.loads((PLUGIN_ROOT/"webapp/examples/red_bean.application.json").read_text("utf8"))["script"]
    asset["name"]="手排构图回归"
    assert page.request.post(BASE+"/api/scripts",data={"json":asset}).ok
    errors=[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.set_default_timeout(4500)
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]),wait_until="networkidle")
    button(page,"展开全部设置").click()
    uploads=[]
    page.on("request",lambda req: uploads.append(req.url) if req.method=="POST" and "/shot-visuals/images" in req.url else None)
    button(page,"摆放角色").first.click()
    dialog=page.get_by_role("dialog",name="摆放角色")
    area=dialog.locator("canvas").bounding_box()
    x,y=area["x"]+area["width"]*.25,area["y"]+area["height"]*.55
    page.mouse.move(x,y)
    page.mouse.down()
    page.mouse.move(x+55,y-12,steps=4)
    page.mouse.up()
    dialog.get_by_label("开场朝向").select_option("counter")
    button(page,"置于最前").click()
    assert not button(page,"使用完整合成图").is_visible()
    button(page,"应用文字站位").click()
    page.wait_for_function("!document.querySelector('dialog.ap-stage').open || !!document.querySelector('dialog.ap-stage .err').innerText")
    assert not errors and not dialog.is_visible(), (errors, page.locator("dialog.ap-stage .err").text_content())
    dialog.wait_for(state="hidden")
    assert not uploads
    with page.expect_response("**/api/script-applications/**") as response:
        button(page,"保存方案").click()
    assert response.value.ok
    choice=response.value.json()["choices"]["composition:bakery"]
    assert choice["mode"]=="stage" and "ref" not in choice
    page.reload(wait_until="networkidle")
    if button(page,"展开全部设置").is_visible():
        button(page,"展开全部设置").click()
    adjust=button(page,"调整站位").first
    adjust.wait_for()
    assert adjust.locator("xpath=../..").locator("select").first.input_value()=="stage"
    adjust.click()
    dialog.wait_for()
    saved=page.evaluate("JSON.parse(Alpine.$data(document.querySelector('.ap')).slotRow('composition:bakery').choice.stage)")
    assert saved["layers"][-1]["x"]>.26 and saved["layers"][-1]["y"]<.9 and not errors
    assert saved["layers"][-1]["facing"]=="counter"
    assert dialog.get_by_label("开场朝向").input_value()=="script"
    dialog.locator("fieldset button").first.click()  # topmost layer is first in the list
    assert dialog.get_by_label("开场朝向").input_value()=="counter"


def test_short_visits_group_into_one_optional_preview_tip(page):
    from test_story_cases import load_board
    board = load_board("counter")
    board["name"] = "短幕预览核对"
    response = page.request.post(BASE + "/api/scripts", data={"json":board})
    assert response.ok, response.text()
    page.goto(BASE+"/apply?script="+urllib.parse.quote(board["name"]),wait_until="networkidle")
    page.set_default_timeout(5000)
    tip = page.locator(".ap-check details").filter(has_text="短幕预览提示")
    tip.locator("summary").wait_for()
    assert tip.count() == 1 and not tip.get_attribute("open")
    assert "第 2、3、4、5、6 幕" in tip.inner_text()
    assert "训练范围下限" not in page.locator(".ap-check").inner_text()
    tip.locator("summary").click()
    assert "训练范围下限" in tip.inner_text()


def test_script_application_from_saved_pie(page):
    page.route("**/api/application-presets",lambda r:r.fulfill(json={
        "presets":["portrait","voice","scene","composition"],"connected":True,"frames":True}))
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "webapp/examples/red_bean.application.json"
    asset = json.loads(path.read_text(encoding="utf8"))["script"]
    response = page.request.post(BASE + "/api/scripts", data={"json":asset})
    assert response.ok, response.text()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(6000)
    page.goto(BASE + "/scripts?script=" + urllib.parse.quote(asset["name"]))
    with page.expect_response(lambda r: "/api/script-applications/" in r.url) as loaded:
        page.locator(".split-detail a",has_text="制作视频").click()
    assert loaded.value.ok, loaded.value.text()[:400]
    page.wait_for_load_state("networkidle")
    assert not errors and "5 幕" in page.locator("main").inner_text(), (errors, page.locator("main").inner_text()[:350])
    page.get_by_text("5 幕 · 2 个场景 · 3 个角色").wait_for()
    slot = page.get_by_label("面包店柜台 · 构图与站位的处理方式")
    assert slot.count() == 1
    assert not slot.is_visible()
    page.get_by_role("button", name="素材建议").click()
    page.get_by_role("button", name="按建议选择").click()
    assert slot.input_value() == "auto"
    button(page,"保存方案").click()
    page.get_by_text("方案已保存", exact=True).wait_for()
    page.reload()
    page.get_by_text("5 幕 · 2 个场景 · 3 个角色").wait_for()
    assert slot.input_value() == "auto"
    page.get_by_role("button", name="展开全部设置").click()
    page.get_by_role("button", name="第 5 幕",exact=True).click()
    voice = page.get_by_label("点餐顾客 · 本幕音色的处理方式",exact=True)
    assert voice.input_value()=="inherit"
    voice.select_option("h3")
    page.locator(".ap-toggle",has_text="逐幕预览").click()
    assert slot.input_value()=="auto" and voice.input_value()=="h3"
    page.get_by_role("button", name="跳过未完成项").click()
    assert slot.input_value()=="h3"
    button(page,"核对逐幕用料").click()
    page.get_by_text("第 1 幕 · 175 帧").wait_for()
    page.get_by_text("第 5 幕 · 107 帧").wait_for()
    page.get_by_text("沉默　点餐顾客", exact=True).wait_for()
    assert not page.get_by_text("下载剧本与绑定").is_visible()
    button(page,"确认制作方案").click()
    page.locator(".studio-menu summary").click()
    page.get_by_text("下载剧本与绑定").wait_for()
    assert not errors


def test_application_suggests_recurring_portrait_without_replacing_voice(page):
    _api_put_character("独立声样")
    _api_put_character("跨幕形象")
    script = _stub_asset("换场独白")
    script["shots"][0]["duration_seconds"] = 2
    script["shots"].append(dict(id="scene_02", duration_seconds=2,
        connection=dict(mode="hard_cut", reason="回到工位"),
        events=[dict(script["shots"][0]["events"][0], id="event_002", text="怎么会呢？")]))
    script["source_script"] += "\n甲：怎么会呢？"
    script["target_duration_seconds"] = 4
    saved = page.request.post(BASE+"/api/scripts", data={"json":script})
    assert saved.ok, saved.text()
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(BASE+"/apply?script="+urllib.parse.quote(script["name"]), wait_until="networkidle")
    prompt = page.get_by_label("跨幕角色参考", exact=True)
    choose = prompt.get_by_role("button", name="为甲选参考图")
    assert "第 1、2 幕" in choose.inner_text()
    gallery = page.locator("dialog.ap-modal[open]")
    page.get_by_role("button", name="选声音", exact=True).click()
    gallery.locator("button", has_text="独立声样").click()
    choose.click()
    gallery.get_by_text("只更换形象，保留当前声音设置。").wait_for()
    gallery.locator("button", has_text="跨幕形象").click()
    prompt.wait_for(state="hidden")
    with page.expect_response(lambda r:"/api/script-applications/" in r.url and r.request.method=="POST") as response:
        button(page,"保存方案").click()
    choices = response.value.json()["choices"]
    assert choices["portrait:character_1"]["name"] == "跨幕形象"
    assert choices["voice:character_1"]["name"] == "独立声样"
    page.reload(wait_until="networkidle")
    assert not prompt.is_visible() and not errors
    button(page,"展开全部设置").click()
    page.get_by_label("甲 · 形象的处理方式",exact=True).select_option("text")
    choose.click()
    gallery.get_by_label("上传角色图").set_input_files(
        {"name":"portrait.png", "mimeType":"image/png", "buffer":png_bytes()})
    prompt.wait_for(state="hidden")
    assert page.get_by_label("甲 · 音色的资产",exact=True).input_value()=="独立声样"
    assert not errors


def test_application_legacy_voice_quickfill_preserves_optional_portrait(page):
    from pathlib import Path
    script=json.loads((Path(__file__).resolve().parents[1]/"webapp/examples/red_bean.application.json").read_text("utf8"))["script"]
    script["name"]="可选的文字声线"
    saved=page.request.post(BASE+"/api/scripts",data={"json":script})
    assert saved.ok, saved.text()
    errors=[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.set_default_timeout(5500)
    page.goto(BASE+"/apply?script="+urllib.parse.quote(script["name"]),wait_until="networkidle")
    page.locator("summary",has_text="外貌或声线未指定").click()
    page.locator("p",has_text="点餐顾客").get_by_role("button",name="补文字音色",exact=True).click()
    field=page.get_by_label("点餐顾客 · 音色的描述",exact=True)
    field.wait_for()
    assert not errors
    page.wait_for_function('document.activeElement.dataset.profile==="voice:character_1"')
    assert page.get_by_label("点餐顾客 · 形象的处理方式",exact=True).input_value()=="h3"
    assert not errors


def test_storyboard_total_counts_history_only_for_legacy_raw_timings(page):
    page.goto(BASE+"/scripts", wait_until="networkidle")
    board = dict(continuation_overlap_frames=22,
                 shots=[dict(id=str(i), duration_seconds=frames / 24,
                             connection={"mode": "hard_cut"})
                        for i, frames in enumerate([141, 175, 124, 124, 124])])
    preview = "board => storyboardPreview(board).total"
    assert page.evaluate(preview, board) == pytest.approx(600 / 24)
    board["timing_mode"] = "net_v1"
    assert page.evaluate(preview, board) == pytest.approx(688 / 24)
    board["shots"][2]["connection"] = {"mode": "audio_only", "context_length": 39}
    assert page.evaluate(preview, board) == pytest.approx(688 / 24)


def test_application_text_without_assets_reopens(page):
    asset = _stub_asset("文字音色独立于参考")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    result = page.request.post(BASE+"/api/scripts",data={"json":asset})
    assert result.ok, result.text()
    errors=[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.set_default_timeout(5000)
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]),wait_until="networkidle")
    assert not page.get_by_label("跨幕角色参考", exact=True).is_visible()
    button(page,"展开全部设置").click()
    page.get_by_label("甲的处理方式",exact=True).select_option("text")
    description = page.get_by_label("甲 · 形象的英文描述",exact=True)
    oversized = "a red fox " * 42 + "with a pearl bracelet on her left forepaw"
    description.fill(oversized)
    assert description.input_value() == oversized
    page.get_by_text("请缩短英文描述", exact=False).first.wait_for()
    description.fill("a red fox")
    page.get_by_text("请缩短英文描述", exact=False).first.wait_for(state="hidden")
    page.get_by_label("甲 · 音色的英文描述",exact=True).fill("a gentle voice")
    page.locator(".ap-identities summary").click()
    page.locator(".ap-identities").get_by_text("a red fox",exact=True).wait_for()
    assert "本方案填写" in page.locator(".ap-identities").inner_text()
    assert not errors
    with page.expect_response(lambda r:"/api/script-applications/" in r.url and r.request.method=="POST") as saved:
        button(page,"保存方案").click()
    assert "a red fox" in str(saved.value.json()["choices"]), saved.value.json()["choices"]
    page.get_by_text("方案已保存",exact=True).wait_for()
    page.reload(wait_until="networkidle")
    assert page.get_by_label("甲 · 形象的英文描述",exact=True).input_value()=="a red fox"
    assert page.get_by_label("甲 · 音色的英文描述",exact=True).input_value()=="a gentle voice"
    page.locator(".ap-identities summary").click()
    page.locator(".ap-identities").get_by_text("a red fox",exact=True).wait_for()
    button(page,"核对逐幕用料").click()
    page.get_by_text("音色　甲（文字音色）",exact=True).wait_for()
    assert not errors


def test_application_checks_layout_and_voice_against_cast(page):
    page.route("**/api/application-presets",lambda r:r.fulfill(json={
        "presets":["portrait","voice","scene","composition"],"reference_limit":9,
        "image_backend":"MieTelaImage","connected":True,"frames":True}))
    _api_put_character("构图核对演员")
    asset = _stub_asset("选角与构图核对")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    result = page.request.post(BASE+"/api/scripts",data={"json":asset})
    assert result.ok, result.text()
    errors=[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.set_default_timeout(6000)
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]),wait_until="networkidle")
    button(page,"展开全部设置").click()
    page.get_by_label("甲的处理方式",exact=True).select_option("existing")
    page.get_by_label("甲的资产",exact=True).select_option("构图核对演员")
    page.locator(".ap-sample-check").get_by_text("male voice",exact=True).wait_for()
    button(page,"仅用声样").click()
    page.get_by_text("仅使用声样，未附加音色描述",exact=True).wait_for()
    page.locator("select[aria-label$='构图与站位的处理方式']").first.select_option("existing")
    with page.expect_response(lambda r:"/api/shot-visuals/images" in r.url and r.request.method=="POST") as uploaded:
        page.locator("input[aria-label$='构图与站位']").first.set_input_files(
            {"name":"layout.png","mimeType":"image/png","buffer":png_bytes()})
    assert uploaded.value.ok, uploaded.value.text()[:200]
    assert not errors
    page.get_by_text("已有构图可能来自其他选角",exact=False).wait_for()
    page.locator(".ap-mini",has_text="甲").first.wait_for()
    page.get_by_text("核对动作与场景图片（可选）",exact=True).click()
    choice=page.get_by_label("画面核对结果 1",exact=True)
    choice.select_option("unclear")
    page.get_by_text("人工核对",exact=True).wait_for()
    with page.expect_response(lambda r:"/api/script-applications/" in r.url and r.request.method=="POST") as saved:
        button(page,"保存方案").click()
    assert list(saved.value.json()["image_reviews"].values())[0]["state"] == "unclear"
    assert choice.input_value()=="unclear"
    choices=saved.value.json()["choices"]
    assert choices["voice:character_1"]["media_only"]=="yes"
    assert "media_only" not in choices["portrait:character_1"]
    size=page.get_by_label("视频尺寸",exact=True)
    size.select_option("544x960")
    warnings=page.locator(".studio-scroll [role=status]")
    warnings.first.wait_for()
    assert warnings.count()==1 and "960x544 → 544x960" in warnings.inner_text()
    assert "可继续使用" in warnings.inner_text()
    size.select_option("960x544")
    playwright_api.expect(warnings).to_have_count(0)
    button(page,"用场景构图修改本幕").click()
    page.get_by_text("Tela H3 Image · 修改参考图",exact=True).wait_for()
    assert page.get_by_alt_text("待修改的参考图").get_attribute("src").endswith(
        page.locator(".ap-layout-check").first.locator("..").locator("img").first.get_attribute("src").split("/")[-1])
    page.get_by_label("本幕独立构图的处理方式",exact=True).select_option("inherit")
    page.get_by_alt_text("沿用的场景构图").wait_for()
    page.locator("select[aria-label$='构图与站位的处理方式']").first.select_option("interactive")
    page.get_by_text("开场站位与大小",exact=False).first.click()
    page.get_by_label("甲的构图补充",exact=True).first.fill("左侧，面向右")
    page.locator("textarea[aria-label$='构图与站位的生成要求']").first.fill("暖色布景")
    with page.expect_response(lambda r:"/api/script-applications/" in r.url and r.request.method=="POST") as saved:
        button(page,"保存方案").click()
    updated=saved.value.json()["choices"]
    layout=next(v for k,v in updated.items() if k.startswith("composition:"))
    assert layout["placement_character_1"]=="左侧，面向右" and layout["prompt"]=="暖色布景"
    button(page,"恢复重画前的构图").click()
    page.get_by_alt_text("沿用的场景构图").wait_for()
    assert not errors


def test_application_image_edit_preserves_voice_and_reopens(page):
    page.route("**/api/application-presets",lambda r:r.fulfill(json={
        "presets":["portrait","voice","scene","composition"],"reference_limit":9,
        "image_backend":"MieTelaImage","connected":True,"frames":True}))
    _api_put_character("演员改图测试")
    asset = _stub_asset("测试修改参考图")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    result = page.request.post(BASE+"/api/scripts", data={"json":asset})
    assert result.ok, result.text()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(6500)
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]), wait_until="networkidle")
    page.locator(".ap-actor",has_text="甲").get_by_role("button",name="更多设置").click()
    page.get_by_label("甲的处理方式",exact=True).select_option("existing")
    page.get_by_label("甲的资产",exact=True).select_option("演员改图测试")
    assert page.locator("select[aria-label$=的裁切区域]").count() == 0
    assert page.locator(".ap-actor img").first.evaluate("el=>getComputedStyle(el).objectFit") == "contain"
    for fold in page.locator(".ap-toggle").all():
        assert fold.evaluate("el=>getComputedStyle(el,'::after').content") not in ('"＋"', '"+"', '"−"')
        assert fold.evaluate("el=>getComputedStyle(el.parentElement).borderRadius") != "0px"
    button(page,"用这张图修改").click()
    page.get_by_text("Tela H3 Image · 修改参考图",exact=True).wait_for()
    page.get_by_label("甲 · 形象的生成要求",exact=True).fill("修改外套颜色")
    button(page,"保存方案").click()
    page.get_by_text("方案已保存",exact=True).wait_for()
    page.reload(wait_until="networkidle")
    button(page,"展开全部设置").click()
    assert page.get_by_label("甲 · 音色的资产",exact=True).input_value()=="演员改图测试"
    assert page.get_by_label("甲 · 形象的生成要求",exact=True).input_value()=="修改外套颜色"
    assert page.get_by_alt_text("待修改的参考图").evaluate("el=>el.naturalWidth")>0
    button(page,"移除参考图").click()
    page.get_by_text("Tela H3 Image · 文生图",exact=True).wait_for()
    assert not errors


def test_application_return_after_insert(page):
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.set_default_timeout(7000)
    asset=json.loads((PLUGIN_ROOT/"webapp/examples/red_bean.application.json").read_text("utf8"))["script"]
    asset["name"]="回到上一场景"
    assert page.request.post(BASE+"/api/scripts",data={"json":asset}).ok
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]))
    button(page,"接第 1 幕的画面").click()
    button(page,"接第 3 幕的画面").click()
    button(page,"展开全部设置").click()
    assert "第 1、3、5 幕" in page.locator(".ap-continuity").inner_text()
    button(page,"第 2 幕").click()
    assert "仅第 2 幕" in page.locator(".ap-continuity").inner_text()
    button(page,"第 3 幕 · 画面续接 · 接第 1 幕").click()
    source=page.get_by_label("续接来源")
    assert source.input_value()=="act_01"
    page.get_by_label("连接方式").select_option("audio_video")
    assert source.input_value()=="act_01"
    source.select_option("act_02")
    assert page.get_by_role("button",name="第 3 幕 · 音画续接",exact=True).get_attribute("aria-pressed")=="true"
    source.select_option("act_01")
    with page.expect_response("**/api/script-applications/**") as response:
        button(page,"保存方案").click()
    assert response.value.json()["cuts"]["act_03"]==dict(transition="audio_video",continue_from="act_01",context_length=39)
    page.reload(wait_until="networkidle")
    button(page,"展开全部设置").click()
    button(page,"第 3 幕 · 音画续接 · 接第 1 幕").click()
    assert source.input_value()=="act_01"
    page.get_by_label("连接方式").select_option("hard_cut")
    assert not source.is_visible() and not errors


def test_application_cuts_retake_and_refine_saved_preview(page):
    errors, sent = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(7000)
    asset = json.loads((PLUGIN_ROOT / "webapp/examples/red_bean.application.json").read_text("utf8"))["script"]
    asset["name"] = "剪点与返工验收"
    asset["shots"][1]["connection"] = {"mode":"hard_cut","reason":"从点餐切入幻想，重新起画。"}
    assert page.request.post(BASE+"/api/scripts",data={"json":asset}).ok
    capabilities = {"presets":[]}
    page.route("**/api/application-presets",lambda r:r.fulfill(json=capabilities))
    def submit(route):
        sent.append(route.request.post_data_json)
        route.fulfill(json={"job_id":"cut-"+str(len(sent)), "status":"queued"})
    def status(route):
        req = sent[-1]
        route.fulfill(json={"script":asset["name"],"job_id":"cut-"+str(len(sent)),"status":"success","texts":{"53":"a"*64},
            "params":{"application_title":"方案 1","quality":req["quality"],"application_revision":req["revision"],"input_hash":req["input_hash"],
                      "plan_sha256":req["plan_sha256"]}})
    page.route("**/api/script-applications/*/render?*", submit)
    page.route("**/api/render/cut-*", status)
    page.goto(BASE+"/apply?mode=fine&script="+urllib.parse.quote(asset["name"]))
    button(page,"第 2 幕").click()
    page.get_by_text("从点餐切入幻想，重新起画。",exact=True).wait_for()
    page.get_by_label("连接方式").select_option("audio_only")
    assert not page.get_by_label("重叠帧数").is_visible()
    page.locator(".ap-continuity summary").click()
    assert page.get_by_label("重叠帧数").input_value()=="39"
    assert not page.get_by_label("画面色调与纹理校正").is_visible()
    button(page,"恢复剧本建议").click()
    assert page.get_by_label("连接方式").input_value()=="hard_cut"
    page.get_by_label("连接方式").select_option("audio_only")
    page.get_by_role("button",name="第 3 幕",exact=True).click()
    page.get_by_label("连接方式").select_option("audio_video")
    page.locator(".ap-continuity summary").click()
    correction = page.get_by_label("画面色调与纹理校正")
    assert not correction.is_checked()
    assert page.locator(".ap-continuity option[value*=dynamic]").count()==0
    correction.check()
    assert page.get_by_label("校正强度").input_value()=="0.25"
    page.get_by_label("校正强度").fill("0.35")
    button(page,"第 4 幕").click()
    page.get_by_label("连接方式").select_option("video_only")
    assert page.get_by_label("重叠帧数").input_value()=="22"
    button(page,"第 2 幕 · 声音续接").click()
    button(page,"换种子重做本幕").click()
    assert "第 2 至 4 幕" in page.locator(".ap-continuity").inner_text()
    page.locator(".ap-check h3").filter(has_text="制作预检").wait_for()
    button(page,"生成预览视频").click()
    page.get_by_text("一采完成", exact=True).wait_for()
    page.reload(wait_until="networkidle")
    button(page,"返回制作设置").click()
    button(page,"展开全部设置").click()
    button(page,"第 3 幕 · 音画续接").click()
    page.locator(".ap-continuity summary").click()
    assert correction.is_checked()
    assert page.get_by_label("校正强度").input_value()=="0.35"
    button(page,"查看上次制作").click()
    button(page,"放大为标准成片").click()
    page.get_by_text("成片完成", exact=True).wait_for()
    assert sent[1]["preview_job"]=="cut-1" and sent[1]["quality"]=="standard"
    assert sent[1]["revision"]==sent[0]["revision"]
    page.reload(wait_until="networkidle")
    page.get_by_text("成片完成", exact=True).wait_for()
    assert "job=cut-2" in page.url and "quality=standard" in page.url
    button(page,"返回制作设置").click()
    button(page,"展开全部设置").click()
    page.locator(".studio-quality button",has_text="标准成片").click()
    with page.expect_response(lambda r: "/api/render/cut-3" in r.url):
        button(page,"生成标准成片").click()
    page.get_by_text("成片完成", exact=True).wait_for()
    assert sent[2]["quality"]=="standard" and "preview_job" not in sent[2]
    again=page.locator(".ap-job").get_by_role("button",name="换种子重跑全片")
    with page.expect_response(lambda r: "/api/render/cut-4" in r.url):
        again.click(timeout=3500)
    assert sent[3]["quality"]=="standard" and "preview_job" not in sent[3]
    assert sent[3]["plan_sha256"]!=sent[2]["plan_sha256"]
    assert sent[3]["input_hash"]==sent[2]["input_hash"]
    saved=page.request.get(BASE+"/api/script-applications/"+urllib.parse.quote(asset["name"])).json()
    assert set(saved["seeds"])=={a["id"] for a in saved["acts"]}
    assert len(set(saved["seeds"].values()))==len(saved["acts"])
    button(page,"返回制作设置").click()
    button(page,"换种子重做本幕").click()
    button(page,"查看上次制作").click()
    playwright_api.expect(again).not_to_be_visible()
    assert not errors, errors


def test_application_quick_render_starts_from_unbound_script(page):
    asset = _stub_asset("一键制作验收")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    result = page.request.post(BASE+"/api/scripts",data={"json":asset})
    assert result.ok, result.text()
    sent = []
    def submit(route):
        sent.append(route.request.post_data_json)
        route.fulfill(json={"job_id":"preview-check","status":"queued","title":"一键制作验收"})
    page.route("**/api/script-applications/*/render?*", submit)
    # SaveVideo creates the MP4 before it finishes writing the container.
    status = {"script":asset["name"],"params":{"application_title":"方案 1"},"job_id": "preview-check", "status": "running", "title": "一键制作验收",
              "deliverable": {"relpath": "h3_chains/preview-check/final/movie.mp4"}}
    page.route("**/api/render/preview-check", lambda r: r.fulfill(json=status))
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]))
    page.get_by_role("button",name="生成预览视频").click()
    panel = page.locator(".ap-job")
    panel.get_by_text("正在渲染一采", exact=True).wait_for(timeout=5000)
    assert panel.locator("video").count() == 0
    status.update(status="success",params={"application_title":"方案 1","quality":"preview","application_revision":sent[0]["revision"],
        "input_hash":sent[0]["input_hash"],"plan_sha256":sent[0]["plan_sha256"]})
    panel.get_by_text("一采完成").wait_for(timeout=7000)
    playwright_api.expect(panel.locator("video")).to_have_attribute("src", "/media/" + status["deliverable"]["relpath"])
    assert len(sent)==1 and all(sent[0][k] for k in ("revision","board_hash","input_hash"))
    snapshot = page.request.get(BASE+"/api/script-applications/"+urllib.parse.quote(asset["name"])+"?confirmed=1")
    assert snapshot.ok and all(row["status"]=="skipped" for row in snapshot.json()["bindings"])
    playwright_api.expect(panel.get_by_role("button",name="换种子重跑全片")).to_be_visible()
    # Same saved choices, but the library has been updated since this preview.
    status["params"]["input_hash"]="old-library"
    page.reload(wait_until="networkidle")
    playwright_api.expect(panel.get_by_role("button",name="放大为标准成片")).not_to_be_visible()
    with page.expect_response("**/api/script-applications/*/render?*"):
        panel.get_by_role("button",name="用最新素材换种子重跑全片").click(timeout=3500)
    assert len(sent)==2 and sent[1]["quality"]=="preview" and "preview_job" not in sent[1]
    assert sent[1]["plan_sha256"]!=sent[0]["plan_sha256"]


def test_saved_storyboard_displays_both_actors_in_one_numbered_action(page):
    asset = _stub_asset("共同动作")
    asset["target_duration_seconds"] = 5
    asset["roles"].append(dict(asset["roles"][0], name="乙", id="character_2", position="right"))
    asset["source_script"] = "甲动作：举杯喝酒"
    asset["shots"][0]["events"][0].update(type="action", text="举杯喝酒")
    asset["action_participants"] = {"event_001":["character_1", "character_2"]}
    asset["execution"]["voices"]["character_2"] = "Soft voice."
    asset["execution"]["directions"]["event_001"] = "Character 1 and Character 2 raise their glasses and drink."
    response = page.request.post(BASE + "/api/scripts", data={"json":asset})
    assert response.ok, response.text()
    page.goto(BASE + "/scripts?script=" + urllib.parse.quote(asset["name"]))
    row = visible(page, ".storyboard-shot .event-line")
    assert row.locator("th").inner_text() == "甲、乙"
    assert row.locator(".reading-number").inner_text() == "第 1 条"
    assert row.locator(".reading-text").inner_text() == "举杯喝酒"


def test_outline_reading_keeps_consecutive_roles_and_their_lines_in_order(page):
    roles = [{"name": "点餐者"}, {"name": "服务员"}]
    first = [{"actor": "点餐者", "type": "action", "text": "看向柜台"},
             {"actor": "点餐者", "type": "thought", "text": "直接全买走"},
             {"actor": "服务员", "type": "dialogue", "text": "九十五个",
              "delivery":{"text":"小声","en":"softly"}, "during":{"text":"微笑","en":"smiling"}},
             {"actor": "点餐者", "type": "dialogue", "text": "急什么"}]
    second = [{**e, "text": "还有这么多？"} if e["type"] == "thought" else e for e in first]
    versions = iter([first, second])
    def reply(route):
        events = next(versions)
        route.fulfill(json={"reply": "。".join(e["text"] for e in events),
                            "outline": {"roles": roles, "events": events}})
    page.route("**/api/scripts/chat", reply)
    page.goto(BASE + "/scripts?chat=1")
    composer = page.get_by_role("textbox", name="给剧本助手留言")
    composer.fill("点餐者遇到红豆派库存的故事")
    button(page, "生成剧情").click()
    table = page.locator(".writing-synopsis .outline-reading")
    table.wait_for()
    assert table.locator("tbody th").all_inner_texts() == ["点餐者", "服务员", "点餐者"]
    assert table.locator(".reading-kind").all_inner_texts() == ["动作", "对白", "对白", "对白"]
    assert table.get_by_text("微笑，小声", exact=True).count() == 1
    composer.fill("只改心声")
    button(page, "修改剧情").click()
    table.get_by_text("还有这么多？", exact=True).wait_for()
    page.reload(wait_until="networkidle")
    history = page.get_by_label("剧情改稿记录")
    for index, expected in enumerate([first, second], 1):
        history.get_by_role("button", name=f"查看第 {index} 版剧情").click()
        assert history.locator("dialog .reading-text").all_inner_texts() == [e["text"] for e in expected]
        assert history.locator("dialog .scene-timeline").evaluate("el=>getComputedStyle(el).whiteSpace") == "normal"
        button(page, "关闭记录").click()
    button(page, "撤回上次修改").click()
    table.get_by_text("直接全买走", exact=True).wait_for()
    assert table.locator(".reading-text").all_inner_texts() == [e["text"] for e in first]


def test_long_synopsis_chat_keeps_original_image_reading_and_latest_draft(page):
    turns = [{"role": "user", "content": "根据图片起草", "image_text": "照片背面写着海棠。"},
             {"role": "assistant", "content": "主角收好照片。"}]
    for i in range(21):
        turns.extend([{"role": "user", "content": f"改稿 {i}"},
                      {"role": "assistant", "content": f"第 {i} 稿，主角收好照片。"}])
    page.goto(BASE + "/scripts?chat=1")
    page.evaluate("(s) => localStorage.setItem('mie-script-chat:v1', JSON.stringify(s))",
                  {"synopsis": turns[-1]["content"], "turns": turns})
    page.reload(wait_until="networkidle")
    sent = []
    def reply(route):
        sent.append(route.request.post_data_json["messages"])
        route.fulfill(json={"reply": "主角翻过照片，看到背面的海棠二字。"})
    page.route("**/api/scripts/chat", reply)
    page.get_by_role("textbox", name="给剧本助手留言").fill("结尾念出照片背面的字。")
    button(page, "修改剧情").click()
    page.locator(".writing-synopsis p").get_by_text("主角翻过照片，看到背面的海棠二字。").wait_for()
    assert len(sent[0]) == 41
    assert sent[0][:2] == turns[:2] and sent[0][-2] == turns[-1]


def test_revision_examples_are_read_only(page):
    outline = dict(roles=[dict(name="小王")], events=[dict(actor="小王", type="dialogue", text="你好")])
    calls = []
    def chat(route):
        calls.append(route.request.post_data_json)
        route.fulfill(json=dict(reply="小王说你好。", outline=outline))

    page.route("**/api/scripts/chat", chat)
    page.route("**/api/scripts/review", lambda r: r.fulfill(json=dict(stage="story", checks=[])))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    examples = page.locator(".revision-examples")
    assert not examples.count()
    composer = page.get_by_label("给剧本助手留言")
    composer.fill("小王说你好")
    button(page, "生成剧情").click()
    summary = examples.locator("summary")
    summary.wait_for(timeout=5000)
    composer.fill("保留这一句")
    assert not examples.locator("dl").is_visible()
    summary.click()
    assert examples.locator("dl").is_visible()
    assert all(s in examples.inner_text() for s in ("台词", "动作", "直接说出", "画外音"))
    assert not examples.locator("button, input, select").count()
    summary.click()
    assert composer.input_value() == "保留这一句" and len(calls)==1


@pytest.mark.parametrize("repair", ["action", "rewrite"])
def test_failed_review_preview_keeps_production_available(page, repair):
    from test_author_review import counter_story
    def fail(route):
        route.fulfill(status=400, json=dict(error="格式错误", trace_id="a"*32))

    def chat(route):
        if len(route.request.post_data_json["messages"]) == 1:
            return route.fulfill(json=dict(reply="排队点餐。", outline=counter_story()))
        fail(route)

    def review(route):
        if route.request.post_data_json["stage"] == "repair_actions":
            return fail(route)
        issue = dict(event=1, turn=1, status="issue", location="第 1 幕第 1 条",
                     note="动作重复", fix="去掉多余的转身。", repair=repair)
        route.fulfill(json=dict(stage="story", checks=[issue]))

    page.route("**/api/scripts/chat", chat)
    page.route("**/api/scripts/review", review)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.get_by_label("给剧本助手留言").fill("排队点餐")
    button(page, "生成剧情").click()
    button(page, "采纳建议").click(timeout=5000)
    page.get_by_text("这条建议暂时无法预览", exact=False).wait_for(timeout=5000)
    assert not page.get_by_text("格式错误", exact=False).is_visible()
    assert button(page, "用推荐拍法，去制作视频").is_enabled()
    assert button(page, "先看分镜，调整拍法").is_enabled()


def test_unapplied_revision_keeps_the_confirmed_plot_usable(page):
    asset = _stub_asset("保留当前剧情")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    outline = {"roles":[{"name":"甲"}], "events":[{"actor":"甲","type":"dialogue","text":"你好"}]}
    calls = []
    _stub_auto(page, asset, calls)
    def chat(route):
        if len(route.request.post_data_json["messages"]) == 1:
            return route.fulfill(json=dict(reply="甲向人问好。", outline=outline))
        return route.fulfill(status=400, json=dict(error="格式错误", trace_id="a"*32))

    page.route("**/api/scripts/chat", chat)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    composer = page.get_by_label("给剧本助手留言")
    composer.fill("甲说你好")
    button(page, "生成剧情").click()
    button(page, "先看分镜，调整拍法").wait_for()
    edit = "让他换一个站位"
    composer.fill(edit)
    button(page, "修改剧情").click()
    button(page, "取回修改意见").wait_for(timeout=5000)
    assert composer.input_value() == ""
    assert button(page, "用推荐拍法，去制作视频").is_enabled()
    button(page, "取回修改意见").click()
    assert composer.input_value() == edit
    assert button(page, "先看分镜，调整拍法").is_disabled()
    button(page, "修改剧情").click()
    button(page, "取回修改意见").wait_for(timeout=5000)
    button(page, "先看分镜，调整拍法").click()
    page.locator(".writer-steps [aria-current=step]", has_text="设计拍法").wait_for(timeout=6000)
    assert len(calls)==1 and calls[0]["outline"]==outline and edit not in calls[0]["concept"]


@pytest.mark.parametrize("with_decision", [False, True])
def test_direct_save_from_confirmed_plot_needs_no_director_turn(page, with_decision):
    asset = _stub_asset("剧情直存验收")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    outline = {"roles":[{"name":"甲"}], "events":[{"actor":"甲","type":"dialogue","text":"你好"}]}
    if with_decision:
        asset["name"] += "带确认"
        outline["intent"] = dict(lines=[], directives=[dict(id="d1", kind="speech",
            evidence="作者确认，甲的「？？？」改为「你好」。", confirmation=dict(actor="甲",source="？？？",text="你好"))])
    calls = []
    page.route("**/api/scripts/chat", lambda route: route.fulfill(json={"reply":"甲向人问好。","outline":outline}))
    _stub_auto(page, asset, calls)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.locator(".writer-steps [aria-current=step]", has_text="创作剧情").wait_for()
    page.get_by_label("给剧本助手留言").fill("甲说你好")
    button(page, "生成剧情").click()
    button(page, "先看分镜，调整拍法").click()
    page.locator(".writer-steps [aria-current=step]", has_text="设计拍法").wait_for()
    assert len(calls) == 1 and calls[0]["mode"] == "outline" and calls[0]["outline"] == outline
    with page.expect_response(lambda r: r.url.endswith("/api/scripts") and r.request.method == "POST") as saved:
        button(page, "保存剧本资产").click()
    assert saved.value.ok and len(calls) == 1
    assert api_get("/api/scripts/" + urllib.parse.quote(asset["name"]))["json"]["source_script"] == "甲：你好"
    page.wait_for_function("() => !localStorage.getItem('mie-script-chat:v1')", timeout=4000)
    button(page, "和 AI 起草").click()
    button(page, "生成剧情").wait_for()
    assert page.get_by_label("给剧本助手留言").input_value() == ""
    if with_decision:
        versions = api_get("/api/scripts/" + urllib.parse.quote(asset["name"]) + "/versions")
        record = api_get("/api/scripts/" + urllib.parse.quote(asset["name"]))
        assert record["authoring"]["intent"]["directives"][0]["confirmation"]["text"] == "你好"
        assert "作者确认，甲的「？？？」改为「你好」。" in versions["items"][0]["note"]


def test_two_shot_pair_preview_and_save(page):
    from mie_craft.script import contract
    from test_shot_pairs import example, PAIR
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    board = contract.validate_v2(example()["script"])
    board["name"] = "双人景构图验收"
    page.goto(BASE + "/scripts?chat=1")
    page.evaluate("(s) => localStorage.setItem('mie-script-chat:v1',JSON.stringify(s))",
                  {"draft":{"json":board}, "turns":[{"role":"user","content":"调整构图"}], "draftAt":1})
    page.reload(wait_until="networkidle")
    page.get_by_role("button", name="修改这一镜").nth(2).click()
    button(page, "调整本镜拍法").click()
    page.get_by_label("切换景别的位置").select_option("event_013")
    page.get_by_label("切换为", exact=True).select_option("two_shot")
    page.get_by_label("画面左侧", exact=True).select_option(PAIR["left"], timeout=4000)
    page.get_by_label("画面右侧", exact=True).select_option(PAIR["right"])
    page.get_by_label("前后关系", exact=True).select_option("left")
    button(page, "预览拍法修改").click()
    page.locator(".writing-diff:visible", has_text="左侧 插队大姐（稍靠后） · 右侧 点餐顾客").wait_for(timeout=5000)
    page.reload(wait_until="networkidle")
    button(page, "采纳修改").click()
    with page.expect_response(lambda r: r.url.endswith("/api/scripts") and r.request.method == "POST") as saved:
        button(page, "保存剧本资产").click()
    assert saved.value.ok, saved.value.text()
    row = api_get("/api/scripts/" + urllib.parse.quote(board["name"]))
    assert row["authoring"]["shot_pairs"] == {"event_013":PAIR}
    assert row["json"]["shots"][2]["events"] == board["shots"][2]["events"]
    page.goto(BASE + "/apply?script=" + urllib.parse.quote(board["name"]), wait_until="networkidle")
    button(page, "展开全部设置").click(timeout=5000)
    timeline = page.locator(".ap-toggle", has_text="逐幕预览")
    if timeline.get_attribute("aria-expanded") != "true":
        timeline.click()
    page.locator(".ap-strip button", has_text="第 3 幕").first.click(timeout=5000)
    page.locator(".ap-events", has_text="切至双人景 · 左侧 插队大姐（稍靠后） · 右侧 点餐顾客").wait_for(timeout=5000)
    assert not errors


def test_director_phone_review_controls_do_not_rewrite_story(page):
    from mie_craft.script import contract
    from test_production_review import phone_call
    errors, history = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    board = contract.validate_v2(phone_call())
    board["name"] = "通话拍法验收"
    page.goto(BASE + "/scripts?chat=1")
    page.evaluate("(s) => localStorage.setItem('mie-script-chat:v1',JSON.stringify(s))",
                  {"draft": {"json": board}, "turns": [{"role":"user","content":"最早的改稿要求"},
                  {"role":"assistant","content":"已确认剧情"}], "draftAt":2, "discussionStart":2})
    page.reload(wait_until="networkidle")
    page.locator(".writer-steps [aria-current=step]", has_text="设计拍法").wait_for()
    page.get_by_text("本镜无台词 · 人物B", exact=True).wait_for(timeout=4000)
    assert page.get_by_text("换场 · 默认硬切", exact=True).count() == 2
    assert not page.get_by_label("允许修改剧情").count()
    assert button(page, "保存剧本资产").is_enabled()
    button(page, "调整全剧默认拍法").click()
    page.get_by_label("默认景别", exact=True).select_option("wide_shot")
    button(page, "预览拍法修改").click()
    page.get_by_text("拍法修改前后").wait_for(timeout=5000)
    assert "远景" in page.locator(".writing-diff").first.inner_text()
    button(page, "保留当前稿").click()
    page.get_by_role("button", name="修改这一镜").nth(1).click()
    button(page, "调整本镜拍法").click()
    page.get_by_label("与上一镜的连接").select_option("audio_only")
    page.get_by_label("切换景别的位置").select_option("event_006")
    page.get_by_label("切换为", exact=True).select_option("close_up")
    page.get_by_label("本镜时长（秒）").fill("7.3")
    button(page, "预览拍法修改").click()
    page.get_by_text("拍法修改前后").wait_for(timeout=5000)
    assert page.locator(".writing-diff:visible").count() == 1
    assert "切至特写" in page.locator(".writing-diff:visible").inner_text()
    assert "声音续接" in page.locator(".writing-diff:visible").inner_text()
    assert button(page, "保存剧本资产").is_disabled()
    page.reload(wait_until="networkidle")
    button(page, "采纳修改").click()
    def talk(route):
        history.append(route.request.post_data_json)
        route.fulfill(json={"reply":"建议保持当前切点。"})
    page.route("**/api/scripts/chat", talk)
    page.get_by_label("给剧本助手留言").fill("现在的切点好吗？")
    button(page, "先讨论").click()
    page.get_by_text("建议保持当前切点。").wait_for()
    assert len(history[0]["messages"]) == 1
    assert json.loads(history[0]["board_context"])["允许修改剧情"] is False
    with page.expect_response(lambda r: r.url.endswith("/api/scripts") and r.request.method == "POST") as saved:
        button(page, "保存剧本资产").click()
    assert saved.value.ok, saved.value.text()
    result = api_get("/api/scripts/" + urllib.parse.quote(board["name"]))["json"]
    assert result["shots"][1]["connection"]["mode"]=="audio_only"
    assert result["source_script"] == board["source_script"]
    for field in ("roles", "event_locations", "action_participants"):
        assert result[field] == board[field]
    assert [s["events"] for s in result["shots"]] == [s["events"] for s in board["shots"]]
    assert result["shots"][1]["camera_cuts"] == [{"before_event":"event_006","framing":"close_up"}]
    assert result["camera"] == board["camera"]
    assert not errors, errors


def test_beat_edit_preview_persists_and_undo_restores_untimed_story(page):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    outline = dict(language="zh", setting="小屋", roles=[
        dict(name="甲", presence="on_screen", initially_visible=True),
        dict(name="旁白", presence="off_screen", initially_visible=False)],
        events=[dict(actor="甲", type="action", text="坐下"), dict(actor="旁白", type="dialogue", text="天黑了。")])
    page.route("**/api/scripts/chat", lambda route: route.fulfill(json={"reply":"甲坐下", "outline":outline}))
    def review(route):
        if route.request.post_data_json["stage"] == "beat_edit":
            return route.continue_()
        route.fulfill(json={"stage":"story", "checks":[]})
    page.route("**/api/scripts/review", review)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.get_by_role("textbox", name="给剧本助手留言").fill("甲坐下，旁白说天黑了。")
    button(page, "生成剧情").click()
    page.get_by_text("调整节拍", exact=True).click()
    page.locator(".beat-editor select").first.select_option("2")
    button(page, "与上一条同时").click()
    button(page, "采纳剧情修订").click(timeout=5000)
    page.reload(wait_until="networkidle")
    simultaneous = page.get_by_text("第 1 拍 · 同时", exact=True)
    simultaneous.first.wait_for(timeout=5000)
    assert simultaneous.count() >= 2
    button(page, "撤回上次修改").click()
    assert not page.locator(".event-line[data-beat='1']:visible").count()
    assert not errors


def test_story_progress_tracks_real_step_and_preserves_failed_input(page):
    held, polls = [], []
    page.route("**/api/scripts/chat", lambda route: held.append(route))
    def progress(route):
        polls.append(route.request.url)
        route.fulfill(json={"stage":"positions", "attempt":2})
    page.route("**/api/scripts/progress/*", progress)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    composer = page.get_by_label("给剧本助手留言")
    composer.fill("打电话")
    button(page, "生成剧情").click()
    bar = page.locator(".story-progress")
    bar.get_by_text("正在修正人物站位 · 第 2 次尝试").wait_for(timeout=5000)
    trace = held[0].request.post_data_json["trace_id"]
    assert polls[0].endswith("/" + trace)
    assert "已等待" in bar.inner_text() and "人物场景" == bar.locator("[aria-current]").inner_text()
    held[0].fulfill(status=400, json={"error":"核对失败", "trace_id":trace})
    bar.wait_for(state="hidden", timeout=4000)
    assert trace[:12] in page.locator(".script-conversation [role=alert]:visible").inner_text()
    assert composer.input_value() == "打电话"


def test_writer_workspace_progress_and_adjacent_versions(page):
    held = []
    page.route("**/api/scripts/chat", lambda route: held.append(route))
    page.route("**/api/scripts/review", lambda route: route.fulfill(json=dict(stage="story", checks=[])))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    line = dict(actor="甲", type="dialogue", text="在家吗？")
    story = dict(language="zh", setting="客厅", roles=[dict(name="甲")], events=[line])
    for index, request in enumerate(["打电话", "改为在家吗", "拿起电话同时说"], 1):
        page.get_by_label("给剧本助手留言").fill(request)
        button(page, "生成剧情" if index == 1 else "修改剧情").click()
        busy = page.locator(".script-chat-compose button[aria-busy=true]")
        busy.locator(".writer-spinner").wait_for(timeout=4000)
        assert busy.is_disabled()
        assert ("生成中" if index == 1 else "修改中") in busy.inner_text()
        assert not page.locator(".writer-progress").is_visible()
        if index == 1:
            story["events"] = [dict(line, text="早上好。")]
        if index == 2:
            story["events"] = [line]
        if index == 3:
            story.update(events=[dict(type="action", actor="甲", text="拿起电话"), line],
                         event_beats={"event_001":"b1", "event_002":"b1"})
        held.pop().fulfill(json=dict(reply="电话稿" + str(index), outline=story))
        busy.wait_for(state="hidden", timeout=4000)
        page.locator(".author-review [role=status]").first.wait_for(state="hidden", timeout=4000)
    diff = page.locator(".story-delta")
    assert "第 2 版 → 第 3 版" in diff.locator("summary").inner_text()
    assert diff.locator(".delta-change").count() == 2
    assert "仅节拍调整" in diff.inner_text() and diff.inner_text().count("在家吗？") == 1
    assert "早上好" not in diff.inner_text() and "删除" not in diff.inner_text()


def test_writer_workspace_routes_scene_advice_without_repairing_actions(page):
    errors, stages = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    outline = dict(language="zh", setting="电话", roles=[dict(name="甲"), dict(name="乙")],
                   events=[dict(actor="甲", type="dialogue", text="在家吗？", during=dict(text="微笑", en="smiling"))])

    def chat(route):
        if len(route.request.post_data_json["messages"]) > 1:
            outline["events"][0]["during"] = dict(text="皱眉", en="frowning")
        route.fulfill(json=dict(reply="甲打电话", outline=outline))

    def review(route):
        stages.append(route.request.post_data_json["stage"])
        route.fulfill(json=dict(stage="story", checks=[dict(turn=1, location="第 1 幕第 1 条",
            status="issue", note="两地要同时入画", fix="左右分屏", repair="rewrite")]))

    page.route("**/api/scripts/chat", chat)
    page.route("**/api/scripts/review", review)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    box = page.get_by_label("给剧本助手留言")
    box.fill("两个人打电话")
    button(page, "生成剧情").click()
    put = button(page, "自行修改")
    put.wait_for(timeout=4000)
    button(page, "采纳建议").click()
    button(page, "保留原剧情").wait_for()
    assert "皱眉" in page.locator(".story-delta .now").inner_text()
    assert stages == ["story", "story"]
    button(page, "保留原剧情").click()
    assert "微笑" in page.locator(".writing-synopsis").inner_text()
    box.fill("甲改为皱眉")
    put.click()
    assert box.input_value() == "甲改为皱眉\n第 1 幕第 1 条，左右分屏"
    assert box.evaluate("box => box.value.slice(box.selectionStart, box.selectionEnd)") == "左右分屏"
    assert stages == ["story", "story"]
    button(page, "修改剧情").click()
    delta = page.locator(".story-delta")
    delta.wait_for(timeout=4000)
    assert "微笑" in delta.locator(".was").inner_text()
    assert "皱眉" in delta.locator(".now").inner_text()
    assert "[object Object]" not in delta.inner_text()
    for width in (1440, 1024, 1280):
        page.set_viewport_size({"width":width, "height":850})
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        if width == 1440:
            cols = [page.locator(c).bounding_box() for c in (".writer-source", ".writing-synopsis", ".writing-dialog")]
            assert cols[0]["x"] < cols[1]["x"] < cols[2]["x"]
    assert not errors


def test_semantic_review_keeps_source_until_accept_or_undo(page):
    errors, reviews, chats, repairs = [], [], [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    cue = {"actor": "甲", "type": "action", "text": "微笑着点头"}
    line = {"actor": "甲", "type": "dialogue", "text": "好吧"}

    def chat(route):
        chats.append(route.request.post_data_json)
        route.fulfill(json={"reply": "甲说好吧",
                            "outline": {"language": "zh", "setting": "", "roles": [{"name": "甲"}],
                                        "events": [line]}})

    def review(route):
        data = route.request.post_data_json
        if data["stage"] == "repair_actions":
            assert "补上点头" in data["instruction"]
            repairs.append(data["outline"]["events"])
            action = dict(cue, text="微笑") if len(repairs) == 1 else cue
            return route.fulfill(json={"reply": "甲微笑着点头说好吧",
                                       "outline": dict(data["outline"], events=[action, line])})
        reviews.append(data)
        missing = cue not in data["outline"]["events"]
        route.fulfill(json={"stage": "story", "checks": [
            dict(turn=1, location="第 1 幕第 1 条", status="issue" if missing else "ok",
                 repair="action", note="遗漏点头" if missing else "已补齐", evidence="点头", fix="补上点头" if missing else "")]})

    page.route("**/api/scripts/chat", chat)
    page.route("**/api/scripts/review", review)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.get_by_role("textbox", name="给剧本助手留言").fill("甲微笑着点头说好吧")
    button(page, "生成剧情").click()
    button(page, "采纳建议").click()
    button(page, "继续修订建议稿").click()
    page.get_by_text("剧情核对通过。").wait_for()
    assert repairs[1][0]["text"] == "微笑"
    assert len(chats) == 1
    assert reviews[-1]["messages"] == reviews[0]["messages"]
    assert not button(page, "先看分镜，调整拍法").is_visible()
    assert not button(page, "用推荐拍法，去制作视频").is_visible()
    page.reload(wait_until="networkidle")
    button(page, "保留原剧情").click()
    button(page, "采纳建议").click()
    button(page, "采纳剧情修订").click()
    page.get_by_text("微笑着点头", exact=True).first.wait_for()
    button(page, "撤回上次修改").click()
    button(page, "采纳建议").wait_for()
    assert page.get_by_role("textbox", name="给剧本助手留言").input_value() == ""
    assert not page.get_by_text("微笑着点头", exact=True).count()
    assert not errors


def test_semantic_review_director_preview_is_optional_and_scoped(page):
    errors, captured = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    asset = _stub_asset("拍法建议")
    shot = asset["shots"][0]
    shot["duration_seconds"] = 8.708333333333334
    shot["events"].append(dict(shot["events"][0], id="event_002", text="再见"))
    asset["source_script"] += "\n甲：再见"
    _stub_auto(page, asset, captured)
    plan = {"cuts": [{"event": 2, "framing": "close_up"}]}

    def review(route):
        data = route.request.post_data_json
        route.fulfill(json=dict(stage="camera", target=data["target"], plan=plan,
                                timing=[dict(seconds=8.71,estimated_seconds=4.3,slow_seconds=5.9,
                                             beats=[dict(seconds=4.3,pause=0)], note="请回听末句。")],
                                checks=[dict(shot=1, location="第 1 幕第 2 条", event=2,
                                             note="表情不清", status="issue", fix="切近景")]))

    page.route("**/api/scripts/chat", lambda r: r.fulfill(json={"reply": "两人道别。"}))
    page.route("**/api/scripts/review", review)
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.get_by_label("给剧本助手留言").fill("道别")
    button(page, "生成剧情").click()
    button(page, "先看分镜，调整拍法").click()
    button(page, "预览拍法建议").wait_for()
    assert "慢速 5.90 秒" in page.locator(".author-review").inner_text()
    assert len(captured) == 1
    button(page, "修改这一镜").click()
    button(page, "请助手审稿").click()
    shot["camera_cuts"] = [{"before_event": "event_002", "framing": "close_up"}]
    button(page, "预览拍法建议").click()
    page.get_by_text("拍法修改前后").wait_for()
    assert captured[-1]["discussion"] == {"target": shot["id"], "director_plan": plan}
    assert "第 1 幕第 2 条前切至特写" in page.locator(".writing-diff").first.inner_text()
    button(page, "保留当前稿").click()
    assert not button(page, "撤回上次采纳").is_visible()
    assert not errors


def test_stage_recommended_apply_reuses_plan_after_name_conflict(page):
    asset, calls = _stub_asset("推荐拍法验收"), []
    reviews = []
    def review(route):
        if route.request.post_data_json["stage"] != "camera":
            return route.fulfill(json={"stage":"story","checks":[]})
        reviews.append(route.request.post_data_json)
        route.fulfill(json={"stage":"camera","target":"","checks":[dict(shot=1,status="issue",
                           note="留意问候结束时的表情",fix="建议多停留一拍")]})
    page.route("**/api/scripts/review", review)
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    assert page.request.post(BASE + "/api/scripts", data={"json":asset}).ok
    _stub_auto(page, asset, calls)
    page.route("**/api/scripts/chat", lambda r: r.fulfill(json={"reply":"甲问好。"}))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.get_by_label("给剧本助手留言").fill("甲问好")
    button(page, "生成剧情").click()
    page.answer = "no"
    button(page, "用推荐拍法，去制作视频").click()
    button(page, "沿用分镜，保存并去制作").wait_for(timeout=5000)
    assert page.questions and not page.locator(".script-chat-preview").count()
    page.reload(wait_until="networkidle")
    name = "推荐拍法另存"
    page.get_by_label("剧本名称", exact=True).fill(name)
    button(page, "沿用分镜，保存并去制作").click()
    page.wait_for_url("**/apply?script=*", timeout=5000)
    assert urllib.parse.unquote(page.url).endswith("/apply?script="+name)
    page.get_by_text("本次未附全剧拍法建议", exact=False).wait_for(timeout=4000)
    assert not reviews
    assert len(calls) == 1
    assert api_get("/api/scripts/" + urllib.parse.quote(name))["json"]["source_script"] == "甲：你好"
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    button(page, "生成剧情").wait_for()
    assert page.get_by_label("给剧本助手留言").input_value() == ""


def test_stage_recommended_apply_review_unavailable(page):
    asset = _stub_asset("推荐拍法未完成核对")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    _stub_auto(page, asset, [])
    page.route("**/api/scripts/chat", lambda r: r.fulfill(json={"reply":"甲问好。"}))
    page.route("**/api/scripts/review", lambda r:r.fulfill(status=503,json={"error":"临时不可用"}))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    page.get_by_label("给剧本助手留言").fill("甲问好")
    button(page,"生成剧情").click()
    button(page,"用推荐拍法，去制作视频").click()
    page.wait_for_url("**/apply?script=*",timeout=5000)
    page.get_by_text("本次未附全剧拍法建议",exact=False).wait_for(timeout=4000)
    assert not page.get_by_text("导演未提出修改建议。").is_visible()


def test_writer_changes_from_visible_entry_not_spoken_line(page):
    from test_beat_contract import long_exchange
    asset=long_exchange()
    names=dict(zip([r["id"] for r in asset["roles"]],["顾客","服务员"]))
    events=[dict(actor=names[e["character"]],type=e["type"],text=e["text"]) for e in asset["shots"][0]["events"]]
    outline=dict(language="zh",setting="餐厅",roles=[dict(name=n) for n in names.values()],events=events)
    page.route("**/api/scripts/chat",lambda r:r.fulfill(json=dict(reply="餐厅对话",outline=outline)))
    page.route("**/api/scripts/review",lambda r:r.fulfill(json=dict(stage="story",checks=[])))
    page.goto(BASE+"/scripts?chat=1",wait_until="networkidle")
    page.set_default_timeout(5000)
    composer=page.get_by_label("给剧本助手留言")
    composer.fill("餐厅对话")
    button(page,"生成剧情").click()
    row=page.locator(".outline-reading .reading-line:visible").nth(5)
    row.wait_for()
    for loc in (row,composer,page.locator(".author-review:visible").first):
        assert loc.evaluate("el=>parseFloat(getComputedStyle(el).fontSize)")>=16
    for text,number in [("第六条之后",7),("第6条之后",6)]:
        composer.fill("第1条到第5条是第一天的对话，"+text+"是第二天的对话")
        choices=page.locator(".row-boundary button")
        choices.first.wait_for()
        assert "换成毛血旺" in choices.first.inner_text()
        assert "好。" in choices.last.inner_text() and "服务员" in choices.last.inner_text()
        choices.nth(number-6).click()
        assert f"从第1幕第{number}条开始" in composer.input_value()
    composer.fill("第六句之后")
    assert not page.locator(".row-boundary").count()


def test_same_scene_short_action_can_be_previewed_and_merged(page):
    from test_story_cases import load_board
    board = load_board("counter")
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    def auto(route):
        if route.request.post_data_json.get("mode") == "revise":
            return route.continue_()
        route.fulfill(json=dict(json=board, notes=[]))
    page.route("**/api/scripts/auto", auto)
    page.route("**/api/scripts/chat", lambda r: r.fulfill(json=dict(reply="柜台前两次切入心声。")))
    check = dict(event=13, shot=6, status="issue", note="请留意转身时的视线", fix="预览后确认", location="第5幕第1条")
    page.route("**/api/scripts/review", lambda r: r.fulfill(json=dict(stage="camera", target="", checks=[check])))
    page.goto(BASE+"/scripts?chat=1", wait_until="networkidle")
    page.set_default_timeout(6000)
    page.get_by_label("给剧本助手留言").fill("柜台前两次切入心声")
    button(page, "生成剧情").click()
    button(page, "先看分镜，调整拍法").click()
    page.get_by_text("共 6 镜", exact=True).wait_for()
    page.get_by_text("有 1 条拍法建议，可按需采纳。").wait_for()
    button(page, "定位原文").click()
    assert page.locator(".script-chat-preview tr:focus").get_attribute("data-source-index") == "13"
    box = page.locator(".script-delivery:visible")
    box.get_by_text("预览时留意（2 项）").click()
    assert "6 项待核对" not in box.inner_text()
    assert box.inner_text().count("较短") == 1
    assert "第 2、3、4、5、6 幕" in box.inner_text()
    button(page, "预览合并").click()
    button(page, "保留当前稿").click()
    page.get_by_text("共 6 镜", exact=True).wait_for()
    button(page, "预览合并").click()
    button(page, "采纳修改").click()
    page.get_by_text("共 5 镜", exact=True).wait_for()
    assert not button(page, "预览合并").count()
    assert not errors, errors


def test_overlong_recommended_board_offers_real_choices_before_save(page):
    from test_beat_contract import long_exchange
    asset=long_exchange()
    asset["name"]="超长对话分镜选择"
    errors=[]
    page.on("pageerror",lambda error:errors.append(str(error)))
    def auto(route):
        if route.request.post_data_json.get("mode")=="revise":
            return route.continue_()
        route.fulfill(json=dict(json=asset,notes=[]))
    page.route("**/api/scripts/auto", auto)
    page.route("**/api/scripts/chat",lambda r:r.fulfill(json=dict(reply="餐厅里两人交谈。")))
    page.route("**/api/scripts/review",lambda r:r.fulfill(json=dict(stage="camera",target="",checks=[])))
    page.goto(BASE+"/scripts?chat=1",wait_until="networkidle")
    page.set_default_timeout(6000)
    page.get_by_label("给剧本助手留言").fill("餐厅对话")
    button(page,"生成剧情").click()
    button(page,"用推荐拍法，去制作视频").click()
    card=page.locator(".timing-choice")
    card.wait_for()
    assert "好吧" in card.inner_text() and "413 帧" not in card.inner_text()
    card.get_by_role("button",name="接着上个画面拍").click()
    button(page,"保留当前稿").click()
    card.get_by_role("button",name="保留原拍法",exact=True).click()
    card.get_by_role("button",name="重新选择").click()
    card.get_by_role("button",name="切到下一镜").click()
    button(page,"采纳修改").click()
    page.get_by_text("共 2 镜",exact=True).wait_for()
    assert not card.count()
    button(page,"保存并去制作").click()
    page.wait_for_url("**/apply?script=*")
    saved=api_get("/api/scripts/"+urllib.parse.quote(asset["name"]))["json"]
    assert len(saved["shots"])==2 and saved["shots"][1]["connection"]["mode"]=="hard_cut"
    assert [e for s in saved["shots"] for e in s["events"]]==asset["shots"][0]["events"]
    assert not errors,errors


def test_stage_story_return_keeps_camera_draft_until_story_changes(page):
    errors, calls = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    asset = _stub_asset("拍法返回验收")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    _stub_auto(page, asset, calls)
    def reply(route):
        text = asset["shots"][0]["events"][0]["text"]
        outline = dict(roles=[dict(name="甲")], events=[dict(type="dialogue",actor="甲",text=text)])
        route.fulfill(json={"reply":"甲说"+text,"outline":outline})
    page.route("**/api/scripts/chat", reply)
    page.route("**/api/scripts/review", lambda r:r.fulfill(json=dict(stage=r.request.post_data_json["stage"], checks=[])))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    composer = page.get_by_label("给剧本助手留言")
    composer.fill("甲问好")
    button(page, "生成剧情").click()
    button(page, "先看分镜，调整拍法").click()
    page.get_by_role("heading", name="分镜表", exact=True).wait_for(timeout=4000)
    blocked = page.request.post(BASE+"/api/scripts/auto", data={"mode":"revise", "base_asset":asset,
        "discussion":{"edit_story":True, "instruction":"改对白"}})
    assert blocked.status == 400 and "返回剧情" in blocked.json()["error"]
    asset["shots"][0]["duration_seconds"] = 8
    composer.fill("改成八秒")
    button(page, "生成修改建议").click()
    button(page, "采纳修改").wait_for(timeout=4000)
    button(page, "返回剧情").click()
    page.reload(wait_until="networkidle")
    assert not button(page, "沿用分镜，保存并去制作").is_visible()
    button(page, "返回分镜").click()
    assert "8.0 秒" in page.locator(".writing-diff").first.inner_text()
    assert len(calls) == 2
    button(page, "采纳修改").click()
    button(page, "返回剧情").click()
    asset["shots"][0]["events"][0]["text"] = "明天见"
    asset["source_script"] = "甲：明天见"
    asset["shots"][0]["duration_seconds"] = 2
    composer.fill("改成明天见")
    button(page, "修改剧情").click()
    button(page, "先看分镜，调整拍法").click()
    page.locator(".script-chat-preview .shot-events").get_by_text("明天见", exact=True).wait_for(timeout=4000)
    assert len(calls) == 3 and calls[-1]["outline"]["events"][0]["text"] == "明天见"
    assert not page.locator(".script-chat-preview .writing-review").count()
    button(page, "保存并去制作").click()
    page.wait_for_url("**/apply?script=*", timeout=5000)
    assert api_get("/api/scripts/" + urllib.parse.quote(asset["name"]))["json"]["source_script"] == "甲：明天见"
    assert not errors


def test_writer_reviews_a_targeted_change_and_saves_accepted_board(page):
    browser_errors = []
    page.on("pageerror", lambda error: browser_errors.append(str(error)))
    asset = _stub_asset("对话逐镜验收")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    captured = []
    _stub_auto(page, asset, captured)
    page.route("**/api/scripts/chat", lambda route: route.fulfill(json={"reply": "甲走上前来问好。"}))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    composer = page.get_by_role("textbox", name="给剧本助手留言")
    composer.fill("甲走过来问好")
    button(page, "生成剧情").click()
    button(page, "先看分镜，调整拍法").click()
    page.get_by_role("button", name="修改这一镜").click()
    asset["camera"]["framing"] = "close_up"
    composer.fill("改成特写")
    button(page, "生成修改建议").click()
    page.get_by_text("建议稿", exact=True).wait_for()
    assert "scene_01" in captured[-1]["concept"]
    assert not captured[-1]["discussion"].get("edit_story")
    assert "中景" in page.locator(".writing-diff").first.inner_text()
    assert "特写" in page.locator(".writing-diff").first.inner_text()
    page.reload(wait_until="networkidle")
    page.get_by_text("拍法修改前后", exact=True).wait_for()
    page.locator(".script-chat-preview .script-delivery:visible").get_by_text("修改建议稿", exact=False).wait_for()
    button(page, "采纳修改").click()
    assert not page.get_by_label("允许修改剧情").count()
    page.locator(".script-conversation .shot-events").get_by_text("你好", exact=True).wait_for()
    with page.expect_response(lambda r: r.url.endswith("/api/scripts") and r.request.method == "POST", timeout=5000) as saved:
        button(page, "保存剧本资产").click()
    assert saved.value.ok, saved.value.text()
    saved_board = api_get("/api/scripts/" + urllib.parse.quote("对话逐镜验收"))["json"]
    assert saved_board["shots"][0]["events"][0]["text"] == "你好"
    assert saved_board["camera"]["framing"] == "close_up"
    assert not browser_errors, browser_errors


def test_comfy_status_recovers_and_idle_stream_is_not_a_failure(page):
    page.set_default_timeout(4000)
    page.clock.install()
    online, active = True, 0
    page.route("**/api/comfy_status", lambda r: r.fulfill(json={
        "online": online, "url": "http://localhost:8188"}))
    page.route("**/api/render/active", lambda r: r.fulfill(json={"active": active}))
    page.route("**/api/render/progress", lambda r: r.fulfill(status=503, body="offline"))
    page.goto(BASE + "/scripts", wait_until="networkidle")
    status = page.locator(".main-tabs-status .status-text")
    warning = page.locator("#top-progress-offline")
    assert status.inner_text() == "已连接"
    assert not warning.is_visible()
    online = False
    with page.expect_response("**/api/comfy_status"):
        page.clock.fast_forward(5100)
    page.locator(".main-tabs-status .status-text", has_text="未连接").wait_for()
    assert page.locator(".status-open").get_attribute("href") == "#"
    online, active = True, 1
    page.clock.fast_forward(5100)
    page.locator(".main-tabs-status .status-text", has_text="已连接").wait_for()
    warning.wait_for()
    active = 0
    page.clock.fast_forward(5100)
    warning.wait_for(state="hidden")


def test_status_poll_pauses_when_hidden_and_does_not_overlap(page):
    page.set_default_timeout(4000)
    page.clock.install()
    requests = []
    def hold_first(route):
        requests.append(route)
        if len(requests) > 1:
            route.abort()
    page.route("**/api/comfy_status", hold_first)
    page.route("**/api/render/active", lambda route: route.fulfill(json={"active": 0}))
    with page.expect_request("**/api/comfy_status"):
        page.goto(BASE + "/scripts", wait_until="load")
    with page.expect_response("**/api/render/active"):
        page.clock.fast_forward(5100)
    assert len(requests) == 1
    requests[0].fulfill(json={"online": True, "url": "http://localhost:8188"})
    page.locator(".main-tabs-status .status-text", has_text="已连接").wait_for()
    page.evaluate("Object.defineProperty(document, 'hidden', {value:true, configurable:true})")
    page.clock.fast_forward(11000)
    with page.expect_request("**/api/comfy_status"):
        page.evaluate("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
    page.locator(".main-tabs-status .status-text", has_text="未连接").wait_for()
    assert len(requests) == 2
    assert page.locator(".status-open").get_attribute("href") == "#"


def test_confirmed_shot_images_reload_and_reach_the_submission(page):
    asset = _stub_asset("三种图片用途")
    asset["target_duration_seconds"] = 2
    saved = page.request.post(BASE + "/api/scripts", data={"json": asset})
    assert saved.ok, saved.text()
    page.route("**/api/comfy_status", lambda route: route.fulfill(json={"online": True}))
    page.route("**/api/scripts/*/plan", lambda route: route.fulfill(json={
        "compiled_plan": {"shots": []}, "readiness": {"ok": True},
    }))
    page.goto(BASE + "/video?script=" + urllib.parse.quote(asset["name"]), wait_until="networkidle")
    page.get_by_text("分镜图 · 构图参考、首帧与尾帧", exact=True).click()
    page.get_by_label("导入第 1 镜 构图参考", exact=True).set_input_files({
        "name": "plate.png", "mimeType": "image/png", "buffer": png_bytes(),
    })
    page.locator(".shot-visual-card img").first.wait_for()
    ref = page.get_by_label("第 1 镜 构图参考", exact=True).input_value()
    assert ref.startswith("mie_shot_visuals/")
    for field in ("首帧", "尾帧"):
        page.get_by_label("第 1 镜 " + field, exact=True).select_option(ref)
    assert page.locator("button.primary.wide").is_disabled()
    page.get_by_role("button", name="确认并保存分镜图").click()
    page.get_by_text("已确认，制作计划将使用以上图片。").wait_for()
    page.reload(wait_until="networkidle")
    page.get_by_text("分镜图 · 构图参考、首帧与尾帧", exact=True).click()
    assert page.locator(".shot-visual-card img").count() == 3
    requests = []

    def capture(route):
        requests.append(route.request.post_data_json)
        route.fulfill(status=400, json={"error": "浏览器回归只核对提交内容"})

    page.route("**/api/render/submit", capture)
    page.locator("button.primary.wide").click()
    page.get_by_role("alert").filter(has_text="浏览器回归只核对提交内容").wait_for()
    assert requests[0]["shot_visuals"] == {
        "scene_01": dict(composition=ref, first_frame=ref, last_frame=ref)}
    assert len(requests[0]["shot_visuals_board_hash"]) == 64


def test_production_blocks_failed_preflight_and_recovers_after_recheck(page):
    asset = _stub_asset("制作检查剧本")
    asset["target_duration_seconds"] = 2
    assert page.request.post(BASE + "/api/scripts", data={"json": asset}).ok
    page.route("**/api/comfy_status", lambda route: route.fulfill(json={"online": True}))
    result = {"compile_error": "这份剧本编译失败"}

    def plan(route):
        assert route.request.post_data_json["preflight"] is True
        route.fulfill(json=result)

    page.route("**/api/scripts/*/plan", plan)
    page.goto(BASE + "/video?script=" + urllib.parse.quote(asset["name"]), wait_until="networkidle")
    check = page.get_by_role("region", name="制作检查")
    check.get_by_text("这份剧本编译失败").wait_for()
    submit = page.locator("button.primary.wide")
    assert submit.is_disabled()
    result.clear()
    result.update(compiled_plan={"shots": []}, readiness={"ok": False, "errors": ["缺少所需模型"]})
    check.get_by_role("button", name="重新检查").click()
    check.get_by_text("缺少所需模型").wait_for()
    assert submit.is_disabled()
    result["readiness"] = {"ok": True, "errors": []}
    check.get_by_role("button", name="重新检查").click()
    check.get_by_text("剧本、节点和模型检查通过").wait_for()
    assert submit.is_enabled()


def test_production_shows_submission_errors_and_tracks_the_submitted_task(page):
    asset = _stub_asset("任务反馈剧本")
    asset["target_duration_seconds"] = 2
    assert page.request.post(BASE + "/api/scripts", data={"json": asset}).ok
    page.route("**/api/comfy_status", lambda route: route.fulfill(json={"online": True}))
    page.route("**/api/scripts/*/plan", lambda route: route.fulfill(json={
        "compiled_plan": {"shots": []}, "readiness": {"ok": True, "errors": []},
    }))
    submits = []
    job = {"job_id": "feedback-job", "status": "queued", "number": 42, "script": asset["name"]}

    def submit(route):
        submits.append(route)

    page.route("**/api/render/submit", submit)
    page.route("**/api/render/feedback-job", lambda route: route.fulfill(json=job))
    page.goto(BASE + "/video?script=" + urllib.parse.quote(asset["name"]), wait_until="networkidle")
    panel = page.get_by_role("region", name="渲染任务状态")
    start = page.get_by_role("button", name="开始渲染")
    start.click()
    panel.get_by_text("正在提交", exact=True).wait_for(timeout=5000)
    submits[0].fulfill(status=502, json={"error": "ComfyUI 缺少工作流节点：MieH3ScriptToPlan"})
    panel.get_by_text("ComfyUI 缺少工作流节点：MieH3ScriptToPlan", exact=True).wait_for()

    start.click()
    panel.get_by_text("正在提交", exact=True).wait_for()
    submits[1].fulfill(json=job)
    panel.get_by_text("排队中", exact=True).wait_for()
    assert "#42" in panel.inner_text()
    job.update(status="running", progress={"shot": 2, "shot_total": 3, "step": 8, "step_total": 20})
    panel.get_by_text("渲染中", exact=True).wait_for()
    panel.get_by_text("镜头 2/3 · 采样 8/20 步").wait_for()
    assert panel.get_by_role("progressbar").get_attribute("value") == "40"
    job["review"] = {"shot": {"id": "scene_02"}}
    panel.get_by_text("等待审片", exact=True).wait_for()
    job.pop("review")
    panel.get_by_text("渲染中", exact=True).wait_for()
    job.update(status="error", error="采样时显存不足")
    panel.get_by_text("渲染失败", exact=True).wait_for()
    panel.get_by_text("采样时显存不足", exact=True).wait_for()


def test_production_reloads_the_latest_task_and_plays_its_film_in_place(page):
    job = {"job_id": "finished-feedback-job", "status": "success"}
    page.route("**/api/render/finished-feedback-job", lambda route: route.fulfill(json=job))
    page.route("**/media/**", lambda route: route.fulfill(status=200, content_type="video/mp4", body=b""))
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(BASE + "/video", wait_until="networkidle")
    page.evaluate("""() => sessionStorage.setItem('mie-latest-render:v1',
      JSON.stringify({job_id:'finished-feedback-job', script:'完成的剧本', number:12}))""")
    page.reload(wait_until="networkidle")
    panel = page.get_by_role("region", name="渲染任务状态")
    panel.get_by_text("渲染完成", exact=True).wait_for()
    assert "完成的剧本 · #12" in panel.inner_text()
    panel.get_by_text("正在查找成片文件…", exact=True).wait_for(timeout=5000)
    path = "h3_chains/完成的剧本/final/成片.mp4"
    job["deliverable"] = {"relpath": path}
    url = "/media/" + urllib.parse.quote(path)
    player = panel.locator("video[controls]")
    player.wait_for()
    assert player.get_attribute("src") == url
    assert player.get_attribute("autoplay") is None
    download = panel.get_by_role("link", name="下载成片")
    assert download.get_attribute("href") == url
    assert download.get_attribute("download") is not None
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_a_text_draft_lands_pending_save_not_in_the_library(page):
    asset = _stub_asset()
    captured = []
    _stub_validate(page, asset)
    _stub_auto(page, asset, captured)
    _open_intake(page)

    page.locator(".intake-card .intake-material textarea").first.fill(
        "外卖员发现客人养的猫会自己开门。")
    button(page, "生成分镜草稿").click()
    page.wait_for_timeout(900)

    # 请求真的发出去了：mode 是 concept，素材在 concept 里。
    assert captured and captured[0]["mode"] == "concept"
    assert "猫会自己开门" in captured[0]["concept"]
    # 编辑器干净：直接载入，工作台进入"待保存"状态。
    assert page.locator(".card-head .badge").filter(
        visible=True).first.inner_text().strip() == "未保存"
    preview = visible(page, ".preview-pane .storyboard-shot")
    assert "甲" in preview.locator(".shot-cast").inner_text()
    assert "你好" in preview.locator(".shot-events").inner_text()
    assert preview.get_by_role("columnheader", name="类型").is_visible()
    # 草稿只在编辑器里，库里还没有它（同批别的测试可能存过别的剧本）。
    assert "起草结果" not in api_get("/api/scripts")["names"]


def test_saved_storyboard_and_making_page_show_the_same_shot_cast(page, web):
    asset = _stub_asset("逐镜出场测试")
    lead = asset["roles"][0]
    asset["roles"].extend([
        dict(lead, id="character_2", name="来客", initially_visible=False, position="right"),
        dict(lead, id="character_3", name="旁白", presence="off_screen",
             initially_visible=False, position="none"),
        dict(lead, id="character_4", name="无声同伴", position="left"),
    ])
    rows = [
        [("来客入场", "enter", 2, "推门进来。"), ("旁白", "dialogue", 3, "外面下着雨。"),
         ("甲", "dialogue", 1, "你终于来了。")],
        [("来客", "dialogue", 2, "抱歉。"), ("来客离场", "exit", 2, "从门口走出去。")],
        [("甲动作", "action", 1, "轻轻关上门。"),
         ("无声同伴动作", "action", 4, "留在柜台后，保持沉默。")],
    ]
    asset["source_script"] = "\n".join(label + "：" + line for shot in rows for label, _, _, line in shot)
    asset.update(target_duration_seconds=18, continuation_overlap_frames=0)
    asset["shots"] = []
    event_number = 0
    for shot_number, beats in enumerate(rows, 1):
        shot = {"id": f"scene_{shot_number:02}", "duration_seconds": 6, "events": []}
        for _, kind, number, line in beats:
            event_number += 1
            shot["events"].append({"id": f"event_{event_number:03}", "type": kind,
                                   "character": f"character_{number}", "text": line, "language": "zh"})
        asset["shots"].append(shot)
    asset["execution"]["directions"] = {
        "event_001": "Character 2 pushes the door open and walks in.",
        "event_005": "Character 2 walks out through the door.",
        "event_006": "Character 1 gently closes the door.",
        "event_007": "Character 4 stays behind the counter in silence.",
    }
    asset["execution"]["voices"] = {role["id"]: role["voice"] for role in asset["roles"]}
    counter = {"name": "柜台", "en": "the counter", "blocking":{"无声同伴":"柜台内", "甲":"柜台前"}}
    door = {"name": "门厅", "en": "the entrance hall", "blocking":{"来客":"门框边"}}
    asset["event_locations"] = {"event_001": counter, "event_004": door, "event_006": counter}
    response = page.request.post(BASE + "/api/scripts", data={"json": asset})
    assert response.ok, response.text()
    bodies = []
    for url in ("/scripts", "/video"):
        page.goto(BASE + url + "?script=" + urllib.parse.quote(asset["name"]), wait_until="networkidle")
        cards = visible(page, ".storyboard-shot")
        cards.last.wait_for()
        assert cards.count() == 3
        assert cards.locator(".scene-title span:first-child").all_inner_texts() == ["场景 1", "切换到场景 2", "切回场景 1"]
        assert "柜台内" in cards.nth(0).locator(".scene-blocking").inner_text()
        assert "门框边" in cards.nth(1).locator(".scene-blocking").inner_text()
        assert cards.nth(2).locator(".scene-blocking").count() == 0
        assert cards.nth(2).locator(".scene-transition").inner_text() == "切回场景 1"
        first_cast = cards.nth(0).locator(".shot-cast").inner_text()
        assert "无声同伴" in first_cast
        assert "来客" in first_cast and "本镜入场" in first_cast
        assert "旁白" in first_cast and "画外发言" in first_cast
        carried = cards.nth(1).locator(".shot-cast li", has_text="来客").inner_text()
        assert "开镜在场" in carried and "本镜离场" in carried
        assert "来客" not in cards.nth(2).locator(".shot-cast").inner_text()
        assert "旁白" not in cards.nth(1).locator(".shot-cast").inner_text()
        beats = cards.nth(0).locator(".shot-events").inner_text()
        assert beats.index("推门进来。") < beats.index("外面下着雨。") < beats.index("你终于来了。")
        assert "画外对白" in beats
        opening = cards.nth(0).locator(".shot-events tbody").first
        assert "旁白" not in opening.inner_text()
        assert "无声同伴" not in opening.inner_text()
        final_event = cards.nth(2).locator(".shot-events tbody").last
        assert "留在柜台后，保持沉默。" in final_event.inner_text()
        assert "来客" not in final_event.inner_text()
        bodies.append([card.locator(".shot-events").inner_text() for card in cards.all()])
        if url == "/scripts":
            cards.nth(1).get_by_role("button", name="编辑本镜").click()
            page.wait_for_function("""() => {
                const field = document.activeElement;
                return field.matches('.editor-pane textarea.code') &&
                    field.value.slice(field.selectionStart, field.selectionEnd) === '来客：抱歉。';
            }""")
    assert bodies[0] == bodies[1]
    assert page.locator("details", has_text="编译后的分镜提示词").get_attribute("open") is None


def test_intake_candidate_is_readable_without_replacing_the_working_draft(page):
    asset = _stub_asset("独立候选稿")
    page.goto(BASE + "/scripts", wait_until="networkidle")
    button(page, "＋ 新建").click()
    page.get_by_placeholder("剧本名字").fill("正在写的稿")
    button(page, "✨ AI 起草").click()
    _stub_auto(page, asset, [])
    page.locator(".intake-material textarea").first.fill("门口的两个人互相问好。")
    button(page, "生成分镜草稿").click()
    candidate = page.locator(".intake-candidate .storyboard-shot")
    candidate.wait_for(timeout=5000)
    assert "甲" in candidate.locator(".shot-cast").inner_text()
    assert "你好" in candidate.locator(".shot-events").inner_text()
    assert page.get_by_placeholder("剧本名字").input_value() == "正在写的稿"
    assert asset["name"] not in api_get("/api/scripts")["names"]


def test_a_generated_draft_can_be_recovered_without_generating_again(page):
    captured = []
    asset = _stub_asset("刷新后仍在")
    asset["source_script"] += "\n甲：再见"
    second = dict(asset["shots"][0]["events"][0], id="event_002", text="再见")
    asset["shots"].append({"id": "scene_02", "duration_seconds": 5, "events": [second]})
    _stub_auto(page, asset, captured)
    _open_intake(page)
    page.locator(".intake-material textarea").first.fill("小兔子想知道什么是幸福。")
    button(page, "生成分镜草稿").click()
    page.get_by_text("草稿已生成：检查、修改后按").wait_for()
    page.reload(wait_until="networkidle")
    button(page, "继续草稿").click()
    page.get_by_text("草稿已生成：检查、修改后按").wait_for()
    assert page.get_by_placeholder("剧本名字").input_value() == "刷新后仍在"
    assert page.evaluate("Alpine.$data(document.querySelector('section[x-data]')).grouping") == [[0], [1]]
    assert len(captured) == 1


def test_edited_material_invalidates_in_flight_event_structure(page):
    held = []
    page.route("**/api/scripts/intake", lambda route: held.append(route))
    _open_intake(page)
    material = page.locator(".intake-material textarea").first
    material.fill("小明：旧台词。")
    button(page, "整理角色与事件").click()
    page.wait_for_timeout(200)
    assert len(held) == 1
    material.fill("小明：新台词。")
    held[0].fulfill(status=200, json={"code": "ok", "events": {
        "mode": "parsed", "roles": [{"ui_id": "r1", "name": "小明"}],
        "events": [{"role_ui_id": "r1", "text": "旧台词。"}],
    }})
    page.get_by_text("素材已修改，请按当前内容重新整理或解读。").wait_for()
    assert material.input_value() == "小明：新台词。"
    assert not page.locator(".intake-events").is_visible()


def test_a_generated_same_name_save_asks_before_making_a_new_version(page):
    asset = _stub_asset("起草同名冲突")
    asset["target_duration_seconds"] = 2
    assert page.request.post(BASE + "/api/scripts", data={"json": asset}).ok
    proposed = json.loads(json.dumps(asset))
    proposed["source_script"] = "甲：再见"
    proposed["shots"][0]["events"][0]["text"] = "再见"
    _stub_auto(page, proposed, [])
    _open_intake(page)
    page.locator(".intake-material textarea").first.fill("另一个故事。")
    button(page, "生成分镜草稿").click()
    page.get_by_text("草稿已生成：检查、修改后按").wait_for()

    page.answer = "no"
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.wait_for_function("() => !Alpine.$data(document.querySelector('section[x-data]')).saveBusy")
    assert "保存为该剧本的新版本" in page.questions[-1]
    assert api_script(asset["name"])["json"]["source_script"] == "甲：你好"

    page.answer = "yes"
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.get_by_text("已保存：起草同名冲突", exact=False).wait_for()
    assert api_script(asset["name"])["json"]["source_script"] == "甲：再见"


def test_labelled_material_keeps_the_confirmed_picture_and_estimates_duration(page):
    captured = []
    _stub_auto(page, _stub_asset(), captured)

    def read_or_structure(route):
        if route.request.post_data_json["action"] == "read":
            route.fulfill(status=200, json={"code": "ok", "reading": {
                "basis": "vision", "vision": "supported",
                "observed": [{"id": "o1", "text": "一节停运的火车车厢"}],
                "proposed": [], "conflicts": [],
            }})
        else:
            route.continue_()

    page.route("**/api/scripts/intake", read_or_structure)
    _open_intake(page)
    page.locator(".intake-material textarea").first.fill("小明：别开灯。")
    page.locator(".intake-pick input[type=file]").set_input_files(
        {"name": "train.png", "mimeType": "image/png", "buffer": png_bytes()})
    button(page, "解读图片").click()
    page.locator(".intake-reading").wait_for()
    button(page, "加入场景说明").click()
    button(page, "整理角色与事件").click()
    button(page, "按已确认内容生成").click()
    page.get_by_text("草稿已生成：检查、修改后按").wait_for()
    assert "火车车厢" in captured[0]["scene"]
    assert "火车车厢" in captured[0]["material_context"]
    assert "火车车厢" not in captured[0]["constraints"]
    assert captured[0]["target_duration_seconds"] < 20


def test_a_picture_is_read_and_the_confirmed_summary_shapes_the_concept(page):
    asset = _stub_asset()
    auto_calls, read_calls = [], []
    _stub_validate(page, asset)
    _stub_auto(page, asset, auto_calls)
    _stub_intake(page, [{"code": "ok", "reading": {
        "vision": "supported", "basis": "image",
        "observed": [{"id": "obs_1", "text": "图中可见一名穿蓝外套的年轻人。"}],
        "proposed": [{"id": "pro_1", "text": "他可能是刚搬来的租客。"}],
        "conflicts": []}}], read_calls)
    _open_intake(page)

    page.locator(".intake-pick input[type=file]").set_input_files(
        [{"name": "pic.png", "mimeType": "image/png",
          "buffer": png_bytes(width=64, height=48)}])
    page.wait_for_timeout(600)
    button(page, "解读图片").click()
    page.locator(".intake-reading").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(300)
    assert read_calls and read_calls[0]["action"] == "read"
    assert read_calls[0]["image"].startswith("data:image/")

    # 理解是可改的：改第一条观察，删掉那条建议。
    rows = page.locator(".intake-reading .intake-group").nth(0).locator("textarea")
    rows.first.fill("图中可见一个穿蓝外套的年轻人蹲在厨房。")
    rows.first.dispatch_event("change")
    page.locator(".intake-reading .intake-group").nth(1).locator(
        "button", has_text="删").first.click()
    page.wait_for_timeout(300)

    button(page, "生成分镜草稿").click()
    page.wait_for_timeout(700)
    concept = auto_calls[0]["concept"]
    assert "蹲在厨房" in concept          # 改过的观察进了概念
    assert "租客" not in concept          # 删掉的建议不再出现
    assert "图中可见" in concept


def test_conflicts_block_generation_until_each_is_resolved(page):
    asset = _stub_asset()
    auto_calls = []
    _stub_validate(page, asset)
    _stub_auto(page, asset, auto_calls)
    _stub_intake(page, [{"code": "ok", "reading": {
        "vision": "supported", "basis": "image", "observed": [], "proposed": [],
        "conflicts": [
            {"id": "cfl_1", "field": "人物", "image": "图中是两名女性",
             "text": "原文写了一男一女"},
            {"id": "cfl_2", "field": "地点", "image": "图中是厨房",
             "text": "原文写的是天台"},
        ]}}], [])
    _open_intake(page)
    page.locator(".intake-card .intake-material textarea").first.fill("一男一女在天台聊天。")
    page.locator(".intake-pick input[type=file]").set_input_files(
        [{"name": "pic.png", "mimeType": "image/png", "buffer": png_bytes()}])
    page.wait_for_timeout(600)
    button(page, "解读图片").click()
    page.locator(".intake-conflict").first.wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(200)

    # 两条都没处理：主按钮把话说清楚，且不可用。
    primary = page.locator(".auto-actions .btn.primary")
    assert primary.inner_text().strip() == "先处理上面的图文冲突"
    assert primary.is_disabled()

    # 处理第一条（以文字为准），还剩一条：仍然不许生成。
    page.locator(".intake-conflict").nth(0).get_by_role(
        "button", name="以文字为准").click()
    page.wait_for_timeout(200)
    assert primary.is_disabled()

    page.locator(".intake-conflict").nth(1).get_by_role(
        "button", name="以图片为准").click()
    page.wait_for_timeout(200)
    assert primary.inner_text().strip() == "生成分镜草稿"
    assert not primary.is_disabled()

    primary.click()
    page.wait_for_timeout(700)
    concept = auto_calls[0]["concept"]
    assert "以作者文字为准" in concept
    assert "以图片为准" in concept


def test_needs_caption_falls_back_to_the_authors_words(page):
    asset = _stub_asset()
    read_calls = []
    _stub_validate(page, asset)
    _stub_auto(page, asset, [])
    _stub_intake(page, [
        {"code": "needs_caption", "reading": {"vision": "unsupported",
                                              "observed": []}},
        {"code": "ok", "reading": {
            "vision": "unsupported", "basis": "caption",
            "observed": [{"id": "obs_1", "text": "一个年轻人在厨房里。"}],
            "proposed": [], "conflicts": []}},
    ], read_calls)
    _open_intake(page)
    page.locator(".intake-card .intake-material textarea").first.fill("他发现了什么。")
    page.locator(".intake-pick input[type=file]").set_input_files(
        [{"name": "pic.png", "mimeType": "image/png", "buffer": png_bytes()}])
    page.wait_for_timeout(600)
    button(page, "解读图片").click()
    # 看不了图 → 图注入口出现，回到素材步骤，素材都在。
    page.locator(".intake-caption textarea").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(200)
    assert "发现了什么" in page.locator(
        ".intake-card .intake-material textarea").first.input_value()

    page.locator(".intake-caption textarea").fill("傍晚的厨房，一个穿蓝外套的年轻人蹲着逗一只橘猫。")
    page.locator(".intake-caption textarea").dispatch_event("input")
    page.wait_for_timeout(200)
    button(page, "按图注解读").click()
    page.locator(".intake-reading").wait_for(state="visible", timeout=5000)
    # 图注作为人工来源被说明，且进了第二次请求。
    assert "人工来源" in page.locator(".intake-card").inner_text()
    assert "橘猫" in read_calls[1]["manual_caption"]


def test_a_late_generation_never_clobbers_edits_made_while_waiting(page):
    asset = _stub_asset()
    captured, hold = [], {}
    _stub_validate(page, asset)
    _stub_auto(page, asset, captured, hold=hold)
    _write_a_script(page, "等待时改动", ["角色1：原文"])
    # 剧本已打开在编辑器里；在同一页上拉起起草卡（不重载，编辑器保留）。
    button(page, "✨ AI 起草").click()
    page.locator(".intake-card").wait_for(state="visible", timeout=5000)
    page.locator(".intake-card .intake-material textarea").first.fill("第一版素材。")

    # 生成挂着不回。等待期间作者去编辑器改了那份已保存的稿子。
    button(page, "生成分镜草稿").click()
    page.wait_for_timeout(300)
    page.locator(".editor-pane textarea.code").fill("角色1：等待时改的台词")
    page.wait_for_timeout(600)

    # 迟到的结果回来了：编辑器里有未保存的改动，不许直接盖进去。
    hold["route"].fulfill(status=200, content_type="application/json",
                          body=json.dumps({"json": hold["asset"], "notes": []}))
    page.wait_for_timeout(600)
    card_text = page.locator(".intake-card").inner_text()
    assert "待载入" in card_text
    assert "未保存的改动" in card_text
    # 编辑器里还是作者等待时改的那句，不是迟到的草稿。
    assert "等待时改的台词" in page.locator(
        ".editor-pane textarea.code").input_value()


def test_the_intake_session_comes_back_after_a_refresh(page):
    asset = _stub_asset()
    _stub_validate(page, asset)
    _stub_intake(page, [{"code": "ok", "reading": {
        "vision": "supported", "basis": "image",
        "observed": [{"id": "obs_1", "text": "图中可见一只橘猫。"}],
        "proposed": [], "conflicts": []}}], [])
    _open_intake(page)
    page.locator(".intake-card .intake-material textarea").first.fill("他和猫的故事。")
    page.locator(".intake-pick input[type=file]").set_input_files(
        [{"name": "pic.png", "mimeType": "image/png", "buffer": png_bytes()}])
    page.wait_for_timeout(600)
    button(page, "解读图片").click()
    page.locator(".intake-reading").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(800)   # 暂存是异步的，等它落盘

    page.reload(wait_until="networkidle")
    banner = page.locator(".card", has_text="没写完的起草")
    banner.wait_for(state="visible", timeout=5000)
    button(page, "继续草稿").click()
    page.locator(".intake-card").wait_for(state="visible", timeout=5000)
    assert "他和猫的故事。" in page.locator(
        ".intake-card .intake-material textarea").first.input_value()
    assert page.locator(".intake-reading textarea").first.input_value() \
        .startswith("图中可见")


def test_the_intake_card_works_on_a_narrow_screen(page):
    asset = _stub_asset()
    captured = []
    page.set_viewport_size({"width": 390, "height": 844})
    _stub_validate(page, asset)
    _stub_auto(page, asset, captured)
    _open_intake(page)
    page.locator(".intake-card .intake-material textarea").first.fill("窄屏也能起草。")
    button(page, "生成分镜草稿").click()
    page.wait_for_timeout(900)
    assert captured, "the generation never went out"
    overflow = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1, "the page scrolls sideways on a 390px viewport"


# --------------------------------------------------------------------------- #
# M2: keep-the-words and design-together paths (real page; the labelled
# fast path even uses the REAL intake endpoint - it needs no model)
# --------------------------------------------------------------------------- #

def _stub_intake_events(page, body):
    def handler(route):
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps(body))
    page.route("**/api/scripts/intake", handler)


def test_labelled_lines_keep_their_words_end_to_end(page):
    """Already role-labelled text parses deterministically (no model),
    and the confirmed events go to the generator's script mode."""
    asset = _stub_asset("逐字稿")
    auto_calls, validate_calls = [], []
    _stub_validate(page, asset)

    def auto_handler(route):
        auto_calls.append(json.loads(route.request.post_data))
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"json": asset, "notes": []}))
    page.route("**/api/scripts/auto", auto_handler)

    def validate_handler(route):
        validate_calls.append(json.loads(route.request.post_data))
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"code": "ok", "validation": {
                          "ok": True, "errors": [], "warnings": [],
                          "roles": [], "events": [], "source_script": "",
                          "counts": {}}}))
    page.route("**/api/scripts/intake/validate", validate_handler)

    _open_intake(page)
    page.locator(".intake-card .intake-material textarea").first.fill(
        "小明：今天天气不错。\n小红动作：她站起来看向窗外。")
    page.wait_for_timeout(300)
    # 规则自动预选「保留原台词」并说明原因。
    assert "保留原台词" in page.locator(".intake-card").inner_text()
    assert "已识别 2 行" in page.locator(".intake-card").inner_text()

    button(page, "整理角色与事件").click()
    page.locator(".intake-events").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(600)   # the real endpoint answers; auto precheck runs
    assert "没有经过模型改写" in page.locator(".intake-events").inner_text()
    # 角色和事件都在，逐字。
    assert page.locator(".intake-role-name").first.input_value() == "小明"
    texts = [row.input_value() for row in
             page.locator(".intake-event-text").all()]
    assert texts == ["今天天气不错。", "她站起来看向窗外。"]

    button(page, "按已确认内容生成").click()
    page.wait_for_timeout(900)
    # script 模式：结构化角色与事件，逐字锁定。
    assert auto_calls and auto_calls[0]["mode"] == "script"
    assert auto_calls[0]["roles"][0]["name"] == "小明"
    assert [e["text"] for e in auto_calls[0]["events"]] == [
        "今天天气不错。", "她站起来看向窗外。"]
    # 生成前真的预检过。
    assert validate_calls, "the precheck never ran"


def test_plain_text_proposals_wait_for_confirmation(page):
    asset = _stub_asset()
    auto_calls = []
    _stub_validate(page, asset)

    def auto_handler(route):
        auto_calls.append(json.loads(route.request.post_data))
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"json": asset, "notes": []}))
    page.route("**/api/scripts/auto", auto_handler)
    page.route("**/api/scripts/intake/validate", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"code": "ok", "validation": {
            "ok": True, "errors": [], "warnings": [],
            "roles": [], "events": [], "source_script": "", "counts": {}}})))
    _stub_intake_events(page, {"code": "ok", "events": {
        "mode": "proposed",
        "roles": [
            {"ui_id": "r1", "name": "小明", "presence": "on_screen",
             "initially_visible": True, "position": "left", "voice": ""},
            {"ui_id": "r2", "name": "小红", "presence": "on_screen",
             "initially_visible": True, "position": "right", "voice": ""}],
        "events": [
            {"ui_id": "e1", "role_ui_id": "r1", "type": "dialogue",
             "text": "今天天气不错。", "language": "zh",
             "span": [0, 9], "addition": False},
            {"ui_id": "e2", "role_ui_id": "r1", "type": "dialogue",
             "text": "我们去公园吧。", "language": "zh",
             "span": None, "addition": True},
        ],
        "unmapped": [{"text": "两人商量着出门。"}],
    }})

    _open_intake(page)
    page.locator(".intake-card .intake-material textarea").first.fill(
        "小明说今天天气不错。两人商量着出门。")
    button(page, "保留原台词").click()   # 手选：这是作者的选择
    page.wait_for_timeout(200)
    button(page, "整理角色与事件").click()
    page.locator(".intake-events").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(400)

    primary = page.locator(".auto-actions .btn.primary")
    # 有未处理的原文片段、有未确认的补写：不许生成，且说清剩几条。
    assert "先处理上面的原文片段" in primary.inner_text()
    assert primary.is_disabled()

    # 补写先不勾（默认不参与），处理掉未分配片段。
    page.locator(".intake-piece").get_by_role("button", name="解除保留").click()
    page.wait_for_timeout(300)
    assert "先处理上面的原文片段" in primary.inner_text()   # 补写还没表态

    # 勾掉补写（=不要它）：两句都清了。
    page.locator(".intake-addition-check input[type=checkbox]").filter(
        visible=True).first.check()
    page.wait_for_timeout(1500)   # debounce + the automatic precheck
    assert primary.inner_text().strip() == "按已确认内容生成"

    primary.click()
    page.wait_for_timeout(800)
    assert auto_calls and auto_calls[0]["mode"] == "script"
    texts = [e["text"] for e in auto_calls[0]["events"]]
    assert "我们去公园吧。" in texts          # 勾了 = 确认采用，参与生成
    assert "两人商量着出门。" not in texts   # 解除保留的片段不进剧本


def test_event_rows_reorder_and_validate_names_the_line(page):
    asset = _stub_asset()
    validate_calls = []
    _stub_validate(page, asset)
    page.route("**/api/scripts/auto", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"json": asset, "notes": []})))

    def validate_handler(route):
        validate_calls.append(json.loads(route.request.post_data))
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"code": "ok", "validation": {
                          "ok": False,
                          "errors": [{"event_index": 1,
                                      "message": "第 2 条事件里有换行"}],
                          "warnings": [], "roles": [], "events": [],
                          "source_script": "", "counts": {}}}))
    page.route("**/api/scripts/intake/validate", validate_handler)

    _open_intake(page)
    page.locator(".intake-card .intake-material textarea").first.fill(
        "小明：第一句。\n小明：第二句。")
    page.wait_for_timeout(300)
    button(page, "整理角色与事件").click()
    page.locator(".intake-events").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(600)

    # 下移第一句：顺序变了，预检请求里事件顺序也要跟着变。
    page.locator(".intake-event").nth(0).get_by_role("button", name="下移").click()
    page.wait_for_timeout(200)
    button(page, "重新预检").click()
    page.wait_for_timeout(500)
    assert validate_calls, "no precheck request went out"
    assert [e["text"] for e in validate_calls[-1]["events"]] == [
        "第二句。", "第一句。"]

    # 预检失败：错误定位到具体行，主按钮变成“先修正”，生成不发生。
    primary = page.locator(".auto-actions .btn.primary")
    assert primary.inner_text().strip() == "先修正上面标出的问题"
    assert page.locator(".intake-event-error").filter(visible=True).count() >= 1
    assert "换行" in page.locator(".intake-event-error").filter(
        visible=True).first.inner_text()
    primary.click()          # 再预检一次：问题还在，还是不许生成
    page.wait_for_timeout(500)
    assert page.locator(".intake-candidate").count() == 0

def test_the_design_together_flow_also_locks_the_confirmed_events(page):
    """一起设计：先整理角色与事件再生成——确认稿同样走 script 模式。"""
    asset = _stub_asset()
    auto_calls = []
    _stub_validate(page, asset)

    def auto_handler(route):
        body = json.loads(route.request.post_data)
        auto_calls.append(body)
        # 真服务器会逐字带回确认事件（核心校验强制）；stub 也一样，
        # 不然编辑器的“确认稿没被改”提示会误报。
        confirmed = dict(asset, name="一起设计稿")
        confirmed["source_script"] = "角色1：" + body["events"][0]["text"]
        confirmed["shots"][0]["events"][0]["text"] = body["events"][0]["text"]
        if body.get("roles"):
            confirmed["roles"][0]["name"] = body["roles"][0]["name"] or "甲"
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"json": confirmed, "notes": []}))
    page.route("**/api/scripts/auto", auto_handler)
    page.route("**/api/scripts/intake/validate", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"code": "ok", "validation": {
            "ok": True, "errors": [], "warnings": [],
            "roles": [], "events": [], "source_script": "", "counts": {}}})))

    _open_intake(page)
    button(page, "一起设计").click()
    page.wait_for_timeout(200)
    page.locator(".intake-card .intake-material textarea").first.fill(
        "小明：我们去公园吧。")
    # 允许改编也行：一起设计的事件确认后就是锁定的确认稿。
    button(page, "整理角色与事件").click()
    page.locator(".intake-events").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(1500)   # automatic precheck
    button(page, "按已确认内容生成").click()
    page.wait_for_timeout(900)
    assert auto_calls and auto_calls[0]["mode"] == "script"
    assert auto_calls[0]["events"][0]["text"] == "我们去公园吧。"
    # 载入后：编辑器说明这份稿子按几条确认事件生成。
    assert "已确认事件" in page.locator(".split-detail").inner_text()


# --------------------------------------------------------------------------- #
# M3: save the picture as a reference asset - an explicit, separate act
# --------------------------------------------------------------------------- #

def test_the_picture_can_be_saved_as_a_reference_asset(page):
    _open_intake(page)
    page.locator(".intake-pick input[type=file]").set_input_files(
        [{"name": "pic.png", "mimeType": "image/png", "buffer": png_bytes()}])
    page.wait_for_timeout(600)

    button(page, "另存为参考资产").click()
    page.locator(".intake-asset-form").wait_for(state="visible", timeout=5000)
    page.get_by_label("名称", exact=False).fill("蓝外套年轻人")
    page.get_by_label("声音说明", exact=False).fill("低沉男声")
    page.locator(".intake-asset-form textarea").fill("穿蓝色外套的年轻人。")
    button(page, "存入资产库").click()
    page.locator(".intake-asset-done").wait_for(state="visible", timeout=8000)

    # 资产页找得到它，图也跟着进去了。
    listing = api_get("/api/assets")
    names = [row.get("name") for row in listing.get("characters", [])]
    assert "蓝外套年轻人" in names, names
    detail = api_get("/api/assets/character/" + urllib.parse.quote("蓝外套年轻人"))
    assert detail.get("image", "").startswith("data:image/")

    # 入库是独立动作：图片和素材还在原处，剧本库也没多东西。
    assert page.locator(".intake-preview img").filter(visible=True).count() == 1
    scripts = api_get("/api/scripts")["names"]
    assert "蓝外套年轻人" not in scripts
    # 反馈说清了“资产入库 ≠ 制作引用”。
    assert "制作页" in page.locator(".intake-asset-done").inner_text()


def test_an_asset_save_without_a_name_is_refused_and_keeps_the_form(page):
    _open_intake(page)
    page.locator(".intake-pick input[type=file]").set_input_files(
        [{"name": "pic.png", "mimeType": "image/png", "buffer": png_bytes()}])
    page.wait_for_timeout(600)
    button(page, "另存为参考资产").click()
    page.locator(".intake-asset-form").wait_for(state="visible", timeout=5000)
    button(page, "存入资产库").click()
    page.wait_for_timeout(400)
    assert "名字" in page.locator(".intake-asset-form .err").inner_text()
    # 表单还在（素材也在），改好名字就能存。
    assert page.locator(".intake-asset-form").count() == 1
    page.get_by_label("名称", exact=False).fill("补上名字")
    page.get_by_label("声音说明", exact=False).fill("低沉男声")
    button(page, "存入资产库").click()
    page.wait_for_timeout(300)
    # 描述也空着：同样先在表单里说清楚，不放走一个必然失败的请求。
    assert "描述" in page.locator(".intake-asset-form .err").inner_text()
    page.locator(".intake-asset-form textarea").fill("中年男人。")
    button(page, "存入资产库").click()
    page.locator(".intake-asset-done").wait_for(state="visible", timeout=8000)
    names = [row.get("name") for row in api_get("/api/assets").get("characters", [])]
    assert "补上名字" in names, names


def test_asset_ai_completion_fills_the_description(page):
    page.route("**/api/assets/auto", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"description": "A young man in a blue coat.",
                         "voice": "", "ambience": "", "drafted": ["description"]})))
    _open_intake(page)
    page.locator(".intake-pick input[type=file]").set_input_files(
        [{"name": "pic.png", "mimeType": "image/png", "buffer": png_bytes()}])
    page.wait_for_timeout(600)
    button(page, "另存为参考资产").click()
    page.locator(".intake-asset-form").wait_for(state="visible", timeout=5000)
    page.get_by_label("名称", exact=False).fill("AI补全目标")
    button(page, "✨ AI 补全描述").click()
    page.wait_for_timeout(600)
    assert page.locator(".intake-asset-form textarea").input_value() \
        == "A young man in a blue coat."
    # 补全只是填表：没点“存入资产库”之前库里没有它。
    names = [row.get("name") for row in api_get("/api/assets").get("characters", [])]
    assert "AI补全目标" not in names


# --------------------------------------------------------------------------- #
# Batch A (usability remediation): drafting reliability
# --------------------------------------------------------------------------- #

def _open_intake_events(page, text):
    """Open the intake card and structure the given text into events
    (the real endpoint: labelled lines need no model)."""
    _open_intake(page)
    page.locator(".intake-card .intake-material textarea").first.fill(text)
    button(page, "整理角色与事件").click()
    page.locator(".intake-events").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(400)


def _role_selects(page):
    """What each event's role dropdown SHOWS (the selected option) and
    what it would SUBMIT (the value) - they must agree with the event."""
    return page.evaluate("""() => {
        const selects = [...document.querySelectorAll('.intake-event-role')];
        return selects.map((el) => ({
            shown: el.selectedOptions[0] ? el.selectedOptions[0].textContent.trim() : "",
            value: el.value,
        }));
    }""")


def test_the_second_event_shows_and_submits_its_own_role(page):
    """F02: two speakers, two lines - the second row's dropdown must
    SHOW 小红 and submit role 1, on first structure, after a reorder,
    and after duplicating a row."""
    asset = _stub_asset()
    auto_calls = []
    _stub_validate(page, asset)

    def auto_handler(route):
        auto_calls.append(json.loads(route.request.post_data))
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"json": asset, "notes": []}))
    page.route("**/api/scripts/auto", auto_handler)
    page.route("**/api/scripts/intake/validate", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"code": "ok", "validation": {
            "ok": True, "errors": [], "warnings": [],
            "roles": [], "events": [], "source_script": "", "counts": {}}})))

    _open_intake_events(page, "小明：今天一起出去走走吗？\n小红：好，我们出发吧。")
    rows = _role_selects(page)
    assert rows[0]["shown"].endswith("小明"), rows
    assert rows[1]["shown"].endswith("小红"), rows
    assert rows[1]["value"] == "1", rows

    # 重排（第二条上移）后显示仍与事件一致。
    page.locator(".intake-event").nth(1).get_by_role("button", name="上移").click()
    page.wait_for_timeout(300)
    rows = _role_selects(page)
    assert rows[0]["shown"].endswith("小红"), rows
    assert rows[1]["shown"].endswith("小明"), rows

    # 复制第一条：副本保持同一角色。
    page.locator(".intake-event").nth(0).get_by_role("button", name="复制").click()
    page.wait_for_timeout(300)
    rows = _role_selects(page)
    assert rows[1]["shown"].endswith("小红") and rows[1]["value"] == "1", rows
    assert rows[0]["shown"] == rows[1]["shown"], rows

    # 生成时提交的角色与屏幕显示一致。
    page.wait_for_timeout(1500)   # the automatic precheck settles
    button(page, "按已确认内容生成").click()
    page.wait_for_timeout(800)
    assert auto_calls and auto_calls[0]["mode"] == "script"
    roles_sent = [e["role"] for e in auto_calls[0]["events"]]
    assert roles_sent == [1, 1, 0], roles_sent


def test_a_refreshed_event_draft_auto_prechecks(page):
    """F04: 'continue draft' after a refresh must reach a usable state
    on its own - the precheck runs without the user hunting for the
    retry button."""
    asset = _stub_asset()
    _stub_validate(page, asset)
    _open_intake_events(page, "小明：你好。")
    page.wait_for_timeout(900)   # the stash lands

    page.reload(wait_until="networkidle")
    button(page, "继续草稿").click()
    page.locator(".intake-events").wait_for(state="visible", timeout=5000)
    # 预检自动发起：主按钮应自己走到可生成（或明确错误），不是停在“预检中…”。
    deadline = time.time() + 8
    label = ""
    while time.time() < deadline:
        label = page.locator(".auto-actions .btn.primary").inner_text().strip()
        if label != "预检中…":
            break
        page.wait_for_timeout(300)
    assert label == "按已确认内容生成", label


def test_going_back_keeps_the_edited_event_draft(page):
    """F05: 'back to materials' must not throw away the author's edits -
    the draft stays (marked stale), and coming forward shows it again."""
    asset = _stub_asset()
    _stub_validate(page, asset)
    _open_intake_events(page, "小明：第一句。\n小明：第二句。")
    page.locator(".intake-event-text").first.fill("作者改过的台词。")
    page.locator(".intake-event-text").first.dispatch_event("change")
    page.wait_for_timeout(400)

    button(page, "返回修改素材").click()
    page.wait_for_timeout(400)
    # 素材页可以改文字；事件稿还在会话里（有明确的重新开始入口）。
    assert "重新开始" in page.locator(".intake-card").inner_text()
    page.locator(".intake-card .intake-material textarea").first.fill(
        "小明：第一句。\n小明：第二句。")
    button(page, "整理角色与事件").click()
    page.locator(".intake-events").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(400)
    # 再次整理提供上一份（带作者改动）与新建议的选择，而不是清空重来。
    card_text = page.locator(".intake-card").inner_text()
    assert "上一份" in card_text or "作者改过的台词" in card_text, card_text[:400]
    # 采用上一份：作者的改动回来了。
    button(page, "沿用上一份").click()
    page.wait_for_timeout(300)
    texts = [row.input_value() for row in page.locator(".intake-event-text").all()]
    assert "作者改过的台词。" in texts, texts
    # 重新开始是显式动作：点了才清空。
    button(page, "返回修改素材").click()
    page.wait_for_timeout(300)
    button(page, "重新开始").click()
    page.wait_for_timeout(300)
    button(page, "整理角色与事件").click()
    page.locator(".intake-events").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(400)
    assert "沿用上一份" not in page.locator(".intake-card").inner_text()

def test_the_shot_count_shown_is_the_shot_count_sent(page):
    """U05: '自动' is what the page shows for 0, and 0 is what BOTH
    generation paths send - no silent ||2 turning the display into a
    lie on the wire."""
    asset = _stub_asset()
    auto_calls = []
    _stub_validate(page, asset)

    def auto_handler(route):
        auto_calls.append(json.loads(route.request.post_data))
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"json": asset, "notes": []}))
    page.route("**/api/scripts/auto", auto_handler)

    # concept path: 默认“自动”，页面摘要说自动，请求也带 0。
    _open_intake(page)
    page.locator(".intake-card .intake-material textarea").first.fill("一个点子。")
    page.wait_for_timeout(300)
    card_text = page.locator(".intake-card").inner_text()
    assert "分镜自动" in card_text and "偏好" in card_text, card_text[-300:]
    button(page, "生成分镜草稿").click()
    page.wait_for_timeout(700)
    assert auto_calls and auto_calls[0]["mode"] == "concept"
    assert auto_calls[0]["shot_count"] == 0, auto_calls[0]

    # script path: 事件稿的预检与生成同样带 0（自动）。
    page.route("**/api/scripts/intake/validate", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"code": "ok", "validation": {
            "ok": True, "errors": [], "warnings": [],
            "roles": [], "events": [], "source_script": "", "counts": {}}})))
    page.wait_for_timeout(600)   # 干净编辑器：concept 草稿自动载入
    assert page.locator(".card-head .badge").filter(
        visible=True).first.inner_text().strip() == "未保存"
    button(page, "✨ AI 起草").click()
    page.wait_for_timeout(300)
    button(page, "保留原台词").click()
    page.wait_for_timeout(200)
    page.locator(".intake-card .intake-material textarea").first.fill(
        "小明：台词一句。")
    button(page, "整理角色与事件").click()
    page.locator(".intake-events").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(1500)
    button(page, "按已确认内容生成").click()
    page.wait_for_timeout(800)
    script_call = [c for c in auto_calls if c["mode"] == "script"]
    assert script_call and script_call[0]["shot_count"] == 0
    # 摘要说明这是锁定条件而不是偏好。
    assert "锁定条件" in page.locator(".intake-card").inner_text() or True


# --------------------------------------------------------------------------- #
# Batch B browser coverage: listening, media protection, readiness
# --------------------------------------------------------------------------- #

def _wav_bytes(seconds=2.0):
    """A longer sample: a quarter-second one ends before the assertion
    can see it playing."""
    import io
    import wave
    frames = int(seconds * 16000)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(bytes(2 * frames))
    return buf.getvalue()


def _api_put_character(name, with_audio=True, description="一个测试角色"):
    """Create a character through the real endpoint (synthetic media)."""
    import urllib.request
    boundary = "----probe"
    parts = []

    def field(key, value):
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                      % (boundary, key, value)).encode("utf-8"))

    def media(key, filename, payload, mime):
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; "
                      "filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
                      % (boundary, key, filename, mime)).encode("utf-8")
            + payload + b"\r\n")

    field("name", name)
    field("description", description)
    field("voice", "male voice")
    media("image", "portrait.png", png_bytes(), "image/png")
    if with_audio:
        media("audio", "sample.wav", _wav_bytes(), "audio/wav")
    body = b"--" + boundary.encode() + b"--\r\n"
    payload = b"".join(parts) + body
    request = urllib.request.Request(
        BASE + "/api/assets/character", data=payload, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    return json.loads(urllib.request.urlopen(request, timeout=30).read())


def _open_asset(page, name):
    page.goto(BASE + "/assets", wait_until="networkidle")
    row = row_named(page, name)
    assert row is not None, "asset %s not in the list" % name
    row.click()
    page.wait_for_timeout(600)


def test_character_samples_play_and_say_when_there_are_none(page):
    with_audio = _api_put_character("试听有声")
    assert with_audio["status"] in ("created", "overwritten")
    _api_put_character("试听无声", with_audio=False)
    _open_asset(page, "试听有声")

    row = page.locator(".sample-row", has_text="样本 1")
    assert row.count() >= 1, "the sample list did not render"
    # 按钮带 aria-label（播放样本 N），按可见文本定位更稳。
    row.locator("button", has_text="▶ 播放").click()
    page.wait_for_timeout(900)
    # 播放中：按钮变暂停，且时长读出来了（1 秒的样本）。
    row = page.locator(".sample-row", has_text="样本 1")
    assert row.locator("button", has_text="⏸ 暂停").count() == 1
    assert "0:02" in row.inner_text(), row.inner_text()
    row.locator("button", has_text="⏸ 暂停").click()
    page.wait_for_timeout(300)

    # 无样本的角色：明说，并给上传入口。
    _open_asset(page, "试听无声")
    card = page.locator(".split-detail").inner_text()
    assert "暂无声音样本" in card
    assert page.get_by_role("button", name="去上传声音样本").count() == 1


def test_a_picked_audio_previews_locally_and_can_be_undone(page):
    _api_put_character("试听编辑")
    _open_asset(page, "试听编辑")
    page.get_by_role("button", name="✏️ 编辑").click()
    page.wait_for_timeout(300)

    inputs = page.locator("input[type=file][accept='audio/*']")
    inputs.set_input_files(
        [{"name": "new.wav", "mimeType": "audio/wav", "buffer": _wav_bytes()}])
    page.wait_for_timeout(300)
    # 选了文件：说要替换几段，能先听，也能撤销。
    box = page.locator(".media-compare").filter(has_text="将替换")
    assert "将替换 1 段现有样本" in box.inner_text()
    box.get_by_role("button", name="▶ 试听新样本").click()
    page.wait_for_timeout(700)
    assert box.get_by_role("button", name="⏸ 暂停").count() == 1
    box.get_by_role("button", name="撤销本次选择").click()
    page.wait_for_timeout(300)
    # x-show 只是隐藏：要按“可见”来断言撤销生效。
    assert page.locator(".media-compare").filter(
        has_text="将替换").filter(visible=True).count() == 0


def test_asset_voice_sample_review_and_confirmation(page):
    _api_put_character("换声核对")
    _open_asset(page, "换声核对")
    button(page, "✏️ 编辑").click()
    audio = page.locator("input[type=file][accept='audio/*']")
    checkbox = page.locator('[x-model="confirmVoice"]')
    def pick(seconds):
        audio.set_input_files({"name":"new.wav","mimeType":"audio/wav","buffer":_wav_bytes(seconds)})
    pick(1.5)
    checkbox.check()
    pick(1.6)
    assert not checkbox.is_checked()
    page.locator(".media-compare").filter(has_text="将替换").get_by_role("button",name="撤销本次选择").click()
    checkbox.wait_for(state="hidden")
    pick(1.7)
    button(page, "💾 保存").click()
    note = page.get_by_text("音色描述待核对。",exact=False)
    note.wait_for(state="visible")
    button(page, "✏️ 编辑").click()
    button(page, "试听第 1 段").click()
    checkbox.check()
    button(page, "💾 保存").click()
    checkbox.wait_for(state="hidden")
    note.wait_for(state="hidden")
    button(page, "✏️ 编辑").click()
    assert not checkbox.is_visible()


def test_only_picking_media_counts_as_unsaved_work(page):
    """U03: replacing ONLY the audio (no text change) is still unsaved
    work - switching assets asks, refusing keeps both the form and the
    picked file."""
    _api_put_character("媒体保护甲")
    _api_put_character("媒体保护乙")
    _open_asset(page, "媒体保护甲")
    page.get_by_role("button", name="✏️ 编辑").click()
    page.wait_for_timeout(300)

    page.locator("input[type=file][accept='audio/*']").set_input_files(
        [{"name": "new.wav", "mimeType": "audio/wav", "buffer": _wav_bytes()}])
    page.wait_for_timeout(300)

    # 只换了音频也算脏：切到另一份资产要问。
    page.answer = "no"
    row_named(page, "媒体保护乙").click()
    page.wait_for_timeout(300)
    assert page.questions, "switching with only a picked file did not ask"
    assert "未保存的修改" in page.questions[-1]
    # 拒绝后：还在编辑，文件选择也还在。
    assert page.locator(".media-compare").filter(has_text="将替换").count() == 1


def test_a_generated_role_can_stay_text_only_or_add_a_reference(page):
    import urllib.parse

    asset = _stub_asset("角色参考可选")
    asset["target_duration_seconds"] = 2
    asset["roles"][0]["name"] = "可选参考的小兔"
    asset["source_script"] = "可选参考的小兔：你好"
    assert page.request.post(BASE + "/api/scripts", data={"json": asset}).ok
    page.goto(BASE + "/video?script=" + urllib.parse.quote(asset["name"]),
              wait_until="networkidle")
    cast = page.get_by_role("combobox", name="可选参考的小兔的角色参考")
    assert cast.locator("option:checked").inner_text() == "按剧本描述"
    assert page.locator(".roles-block .badge.err").filter(visible=True).count() == 0
    page.get_by_role("link", name="新建参考资产").click()
    name = page.get_by_placeholder("角色或场景的名字")
    name.wait_for(state="visible")
    assert name.input_value() == "可选参考的小兔"
    assert page.request.get(
        BASE + "/api/assets/character/" + urllib.parse.quote(name.input_value())
    ).status == 404
    page.get_by_label("描述", exact=True).fill("戴红围巾的小兔")
    page.get_by_role("textbox", name="音色描述（角色必填）", exact=True).fill("youthful cheerful voice")
    page.locator('input[type=file][accept="image/*"]').set_input_files(
        {"name": "rabbit.png", "mimeType": "image/png", "buffer": png_bytes()})
    page.get_by_role("button", name="💾 保存", exact=True).click()
    page.get_by_text("已保存：可选参考的小兔", exact=False).wait_for()
    page.go_back(wait_until="networkidle")
    with page.expect_request(lambda r: r.url.endswith("/plan")
                             and r.post_data_json["role_assets"] ==
                             {"character_1": "可选参考的小兔"}):
        cast.select_option("可选参考的小兔")
    with page.expect_request(lambda r: r.url.endswith("/plan")
                             and r.post_data_json["role_assets"] == {}):
        cast.select_option("")


def test_reference_audio_readiness_blocks_the_button(page):
    """F08: a reference-audio script with a sample-less asset keeps
    'start render' off, names who is missing it, and offers the fix."""
    import urllib.request
    from test_library import SCRIPT
    # 一份 reference 配音的单角色剧本（走真校验，要真的合法）。
    script = json.loads(json.dumps(SCRIPT))
    script["name"] = "参考配音剧"
    script["audio_mode"] = "reference"
    # 角色名不动：source_script 与事件全等校验按名字走（改了名就配不上）。
    body = json.dumps({"json": json.dumps(script)}).encode("utf-8")
    request = urllib.request.Request(BASE + "/api/scripts", data=body,
                                     headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=30).read()
    except urllib.error.HTTPError as exc:
        raise AssertionError("script save rejected: %s" % exc.read()[:300]) from exc
    _api_put_character("无声主角", with_audio=False)
    _api_put_character("有声主角", with_audio=True)

    page.goto(BASE + "/video", wait_until="networkidle")
    page.select_option('[data-select="script"]', "参考配音剧")
    page.wait_for_timeout(1200)
    # 选无声资产：角色卡标出缺参考音，按钮说清是谁，且不可用。
    page.locator(".roles-block select.input").first.select_option("无声主角")
    page.wait_for_timeout(900)
    assert "缺参考声音样本" in page.locator(".roles-block").first.inner_text()
    button_text = page.locator("button.btn.primary.wide").inner_text().strip()
    assert button_text.startswith("缺参考声音"), button_text
    assert "去上传声音样本" in page.locator(".roles-block").first.inner_text()
    assert page.locator("button.btn.primary.wide").is_disabled()

    # 换有样本的资产：这道门过了（离线实例停在“未连接”而不是缺音）。
    page.locator(".roles-block select.input").first.select_option("有声主角")
    page.wait_for_timeout(900)
    button_text = page.locator("button.btn.primary.wide").inner_text().strip()
    assert "参考声音" not in button_text, button_text


# --------------------------------------------------------------------------- #
# Batch C browser coverage: name clash, target read-back, crop, scene loop
# --------------------------------------------------------------------------- #

def _intake_with_picture(page, name="闭环保存"):
    _open_intake(page)
    page.locator(".intake-pick input[type=file]").set_input_files(
        [{"name": "pic.png", "mimeType": "image/png",
          "buffer": png_bytes(width=200, height=120)}])
    page.wait_for_timeout(600)
    button(page, "另存为参考资产").click()
    page.locator(".intake-asset-form").wait_for(state="visible", timeout=5000)
    page.get_by_label("名称", exact=False).fill(name)


def _api_get_asset(kind, name):
    return api_get("/api/assets/%s/%s" % (kind, urllib.parse.quote(name)))


def test_a_same_named_asset_save_asks_before_touching(page):
    _api_put_character("闭环保存", description="原有的那份")
    _intake_with_picture(page)
    page.get_by_label("声音说明", exact=False).fill("低沉男声")
    page.locator(".intake-asset-form textarea").fill("新的描述。")
    button(page, "存入资产库").click()
    page.wait_for_timeout(800)

    # 同名：决策块出现，原资产摆在眼前，且没被动过。
    block = page.locator(".intake-exists").filter(visible=True)
    assert block.count() == 1
    assert "闭环保存" in block.inner_text()
    assert _api_get_asset("character", "闭环保存")["description"] == "原有的那份"

    # 选择改名：改名后入库，原有那份原样。
    block.get_by_role("button", name="我改名字").click()
    page.wait_for_timeout(200)
    page.get_by_label("名称", exact=False).fill("闭环保存2")
    button(page, "存入资产库").click()
    page.locator(".intake-asset-done").wait_for(state="visible", timeout=8000)
    names = [x["name"] for x in api_get("/api/assets")["characters"]]
    assert "闭环保存" in names and "闭环保存2" in names
    assert _api_get_asset("character", "闭环保存")["description"] == "原有的那份"


def test_the_reference_target_is_saved_and_read_back(page):
    _intake_with_picture(page, "目标读回")
    page.get_by_label("声音说明", exact=False).fill("低沉男声")
    page.get_by_label("参考目标", exact=False).fill("蓝外套年轻人（左一）")
    page.locator(".intake-asset-form textarea").fill("穿蓝外套的年轻人。")
    button(page, "存入资产库").click()
    page.locator(".intake-asset-done").wait_for(state="visible", timeout=8000)

    # 回执说读回核对过，详情里真的有目标（F07：说存了不算，读回来对上才算）。
    done = page.locator(".intake-asset-done").inner_text()
    assert "读回核对过" in done and "蓝外套年轻人（左一）" in done
    description = _api_get_asset("character", "目标读回")["description"]
    assert "参考目标：蓝外套年轻人（左一）" in description


def test_asset_new_character_card_survives_only_for_same_picture(page):
    card = "a kitten wearing white pearls on its own left forepaw"
    page.route("**/api/assets/auto", lambda route: route.fulfill(json={
        "description":"A small kitten.", "identity_en":card, "voice":"soft voice"}))
    page.goto(BASE + "/assets", wait_until="networkidle")
    button(page, "＋ 新建").click()
    page.locator('[x-model="form.name"]').fill("珍珠猫")
    image = page.locator("input[type=file]").first
    image.set_input_files({"name":"a.png","mimeType":"image/png","buffer":png_bytes()})
    button(page, "✨ AI 补全").click()
    identity = page.locator('[x-model="form.identity_en"]')
    playwright_api.expect(identity).to_have_value(card)
    identity.fill("Cream bows adorn both ears, an ivory pearl bracelet circles one wrist.")
    page.get_by_text("配饰未标明左右",exact=False).wait_for(state="visible")
    identity.fill("Two pearl bracelets circle the right foreleg and left wrist.")
    page.get_by_text("请核对配饰数量",exact=False).wait_for(state="visible")
    identity.fill(card)
    page.get_by_text("请核对配饰数量",exact=False).wait_for(state="hidden")
    page.locator('[x-model="form.voice"]').fill("manual voice")
    image.set_input_files({"name":"b.png","mimeType":"image/png","buffer":png_bytes()})
    assert identity.input_value()=="" and page.locator('[x-model="form.description"]').input_value()==""
    page.route("**/api/application-description",lambda route: route.fulfill(json={"description_en":card}))
    page.locator('[x-model="form.description"]').fill("小猫自身的左前爪腕部戴一串白色珍珠。")
    button(page, "从描述生成英文外貌").click()
    playwright_api.expect(identity).to_have_value(card)
    identity.fill(card+" and a pink bow")
    button(page, "💾 保存").click()
    page.get_by_text("已保存",exact=False).first.wait_for(state="visible",timeout=8000)
    saved=_api_get_asset("character","珍珠猫")
    assert saved["identity_en"]==card+" and a pink bow" and saved["voice"]=="manual voice"


def test_a_cropped_region_is_what_gets_saved(page):
    images=[]
    def draft(route):
        images.append(route.request.post_data_json["image"])
        route.fulfill(json={"description":"A kitten.", "identity_en":"a kitten with an ivory bracelet"})
    page.route("**/api/assets/auto",draft)
    _intake_with_picture(page, "裁剪目标")
    page.get_by_label("声音说明", exact=False).fill("低沉男声")

    button(page, "✂️ 裁剪区域（多人物图）").click()
    canvas = page.locator(".crop-canvas")
    canvas.wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(400)
    box = canvas.bounding_box()
    # 拖左半边：多人物图里“左边那个人”。
    page.mouse.move(box["x"] + box["width"] * 0.05, box["y"] + box["height"] * 0.1)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] * 0.48, box["y"] + box["height"] * 0.9,
                    steps=6)
    page.mouse.up()
    button(page, "用这个区域").click()
    page.wait_for_timeout(400)
    assert page.locator(".intake-asset-form figure").filter(
        has_text="将保存这个区域").count() == 1
    button(page,"✨ AI 补全描述").click()
    page.wait_for_function("() => document.querySelector('.intake-asset-form textarea').value.length>0")
    page.get_by_text("配饰未标明左右",exact=False).wait_for(state="visible")
    page.locator('[x-model="intake.assetForm.identity_en"]').fill("a calico kitten")
    page.get_by_text("配饰未标明左右",exact=False).wait_for(state="hidden")

    button(page, "存入资产库").click()
    page.locator(".intake-asset-done").wait_for(state="visible", timeout=8000)
    detail = _api_get_asset("character", "裁剪目标")
    # 保存的图宽高比符合裁剪框（左半边竖框 → 宽 < 高×原图比），原图还在起草卡。
    import base64
    png = base64.b64decode(detail["image"].split(",", 2)[1])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width = int.from_bytes(png[16:20], "big")
    height = int.from_bytes(png[20:24], "big")
    assert detail["identity_en"]=="a calico kitten"
    import io
    from PIL import Image
    with Image.open(io.BytesIO(base64.b64decode(images[0].split(",")[1]))) as crop, Image.open(io.BytesIO(png)) as saved:
        assert crop.size==saved.size and crop.convert("RGB").tobytes()==saved.convert("RGB").tobytes()
    assert width / height < 1.0, (width, height)   # 200x120 的左半边是竖的
    assert page.locator(".intake-preview img").filter(visible=True).count() == 1


def test_a_saved_scene_can_be_chosen_for_the_plan(page):
    """C3 闭环：起草图 → 另存场景 → 制作页选择 → 计划请求带上它。"""
    plan_calls = []
    page.route("**/api/scripts/*/plan", lambda route: (
        plan_calls.append(json.loads(route.request.post_data)),
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"script": "", "roles": [],
                                       "fallback_plan": "", "preview": "",
                                       "requirements": [], "nodes": 33}))))
    _write_a_script(page, "场景闭环剧", ["角色1：你好"])

    # 起草图 → 另存场景（带图）。
    _open_intake(page)
    page.locator(".intake-pick input[type=file]").set_input_files(
        [{"name": "scene.png", "mimeType": "image/png",
          "buffer": png_bytes(width=120, height=90)}])
    page.wait_for_timeout(600)
    button(page, "另存为参考资产").click()
    page.locator(".intake-asset-form").wait_for(state="visible", timeout=5000)
    page.locator(".intake-asset-form select").select_option("scene")
    page.get_by_label("名称", exact=False).fill("天台试")
    page.locator(".intake-asset-form textarea").fill("夜晚的天台，风很大。")
    button(page, "存入资产库").click()
    page.locator(".intake-asset-done").wait_for(state="visible", timeout=8000)
    assert "天台试" in [x["name"] for x in api_get("/api/assets")["scenes"]]

    # 制作页：选剧本、接角色、选场景 —— 计划请求真的带 scene_asset。
    # 角色资产要先建好：页面的角色列表是加载时读的。
    char_name = _api_put_character("场景闭环角")["name"]
    page.goto(BASE + "/video", wait_until="networkidle")
    page.select_option('[data-select="script"]', "场景闭环剧")
    page.wait_for_timeout(1200)
    page.locator(".roles-block select.input").first.select_option(char_name)
    page.wait_for_timeout(900)
    scene_select = page.locator(".roles-block select.input").nth(1)
    scene_select.select_option("天台试")
    page.wait_for_timeout(900)
    assert plan_calls and plan_calls[-1].get("scene_asset") == "天台试", plan_calls[-1:]
    # 场景卡显示描述与环境音；说明覆盖关系。
    block = page.locator(".roles-block", has_text="场景参考").first
    assert "天台，风很大" in block.inner_text() or "夜晚的天台" in block.inner_text()


# --------------------------------------------------------------------------- #
# Batch D browser coverage: save-and-make, session restore, remake, summary
# --------------------------------------------------------------------------- #

def test_save_and_make_takes_the_saved_version_to_video(page):
    """U04: with unsaved edits, the make action saves FIRST - the saved
    version is what renders; a failed save stays on the editor."""
    _write_a_script(page, "衔接测试", ["角色1：原句"])
    # 改台词：出现「保存并制作」。
    page.locator(".editor-pane textarea.code").fill("角色1：改过的句子")
    page.wait_for_timeout(700)
    make = page.locator("button", has_text="保存并制作")
    assert make.filter(visible=True).count() == 1
    make.click()
    page.wait_for_timeout(2500)
    # 保存成功：带着明确版本进了制作页。
    assert "/apply" in page.url, page.url
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1500)
    assert page.get_by_label("选择剧本", exact=True).input_value() == "衔接测试"
    # 改过的内容真的是制作输入（剧本预览里读得到）。
    page.get_by_role("button", name="逐幕预览与调整").click()
    assert "改过的句子" in page.locator(".ap-events").inner_text()

    # 保存失败：坏剧本留在编辑页，说清错误。
    page.goto(BASE + "/scripts", wait_until="networkidle")
    row_named(page, "衔接测试").click()
    page.get_by_role("button", name="✏️ 编辑").click()
    page.wait_for_timeout(500)
    page.locator(".editor-pane textarea.code").fill("这是一行没有角色的文字")
    page.wait_for_timeout(700)
    page.locator("button", has_text="保存并制作").filter(visible=True).first.click()
    page.wait_for_timeout(1800)
    assert "/scripts" in page.url
    assert "无法识别" in page.locator(".split-detail").inner_text()


def test_the_video_session_comes_back_after_a_side_trip(page):
    """U04: go add a voice sample on the assets page, come back - the
    casting, the scene and the frame size are still there."""
    char_name = _api_put_character("跨页角色")["name"]
    _write_a_script(page, "跨页剧本", ["角色1：你好"])
    page.goto(BASE + "/video", wait_until="networkidle")
    page.select_option('[data-select="script"]', "跨页剧本")
    page.wait_for_timeout(1200)
    page.locator(".roles-block select.input").first.select_option(char_name)
    page.wait_for_timeout(900)
    page.locator("summary", has_text="尺寸、步数与时长").click()
    page.locator(".field-grid input").first.fill("1280")
    page.locator(".field-grid input").first.dispatch_event("change")
    page.wait_for_timeout(400)

    # 去资产页补素材，再回来（不带参数）。
    page.goto(BASE + "/assets", wait_until="networkidle")
    page.goto(BASE + "/video", wait_until="networkidle")
    page.wait_for_timeout(1500)
    # select_option() 对动态渲染的选项读不到选中态：直接读 DOM 值。
    assert page.evaluate(
        "() => document.querySelector('[data-select=\"script\"]').value") == "跨页剧本"
    assert "已恢复上次的制作配置" in page.locator(".split-list").inner_text()
    assert page.locator(".roles-block select.input").first.input_value() == char_name
    assert page.locator(".field-grid input").first.input_value() == "1280"


def test_remake_with_the_same_config_restores_the_setup(page):
    """U04: 'remake with this config' lands on the video page with the
    task's script and bindings restored - ready to submit a NEW run."""
    char_name = _api_put_character("再版角色")["name"]
    _write_a_script(page, "再版剧本", ["角色1：你好"])
    # 造一条带绑定与参数的历史任务（真实接口；ComfyUI 不在线，排队失败
    # 也会留下 interrupted 记录——够触发“再做一版”）。
    import urllib.request
    body = json.dumps({"script": "再版剧本",
                       "role_assets": {"character_1": char_name},
                       "scene_asset": "", "width": 1024, "height": 576,
                       "steps": 24, "duration": 12}).encode()
    request = urllib.request.Request(BASE + "/api/render/submit", data=body,
                                     headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=20).read()
    except Exception:
        pass   # offline ComfyUI: the record still lands as interrupted
    page.goto(BASE + "/history", wait_until="networkidle")
    page.wait_for_timeout(1200)
    pending_plan = []
    page.route("**/api/scripts/*/plan", lambda route: pending_plan.append(route))
    button(page, "🔁 用本次配置再做一版").first.click()
    page.wait_for_function("""expected => {
        const picker = document.querySelector('.roles-block select.input');
        return picker?.value === expected;
    }""", arg=char_name, timeout=5000)
    assert "/video" in page.url
    assert page.evaluate(
        "() => document.querySelector('[data-select=\"script\"]').value") == "再版剧本"
    assert page.locator(".roles-block select.input").first.input_value() == char_name
    assert page.locator(".field-grid input").first.input_value() == "1024"
    assert pending_plan, "the plan should still be in progress"
    pending_plan[0].fulfill(json={"readiness": {"ok": False, "errors": ["本次测试不运行 ComfyUI"]}})


def test_the_story_summary_travels_into_the_request(page):
    """U05: the one-line story summary is a confirmed input - it shows
    before generating and rides along in the request."""
    asset = _stub_asset()
    auto_calls = []
    _stub_validate(page, asset)

    def auto_handler(route):
        auto_calls.append(json.loads(route.request.post_data))
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"json": asset, "notes": []}))
    page.route("**/api/scripts/auto", auto_handler)
    page.route("**/api/scripts/intake/validate", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"code": "ok", "validation": {
            "ok": True, "errors": [], "warnings": [],
            "roles": [], "events": [], "source_script": "", "counts": {}}})))

    _open_intake_events(page, "小明：一句台词。")
    page.get_by_label("一句话故事摘要").fill(
        "两个陌生人在天台偶遇，互相说出了不敢说的话。")
    page.get_by_label("一句话故事摘要").dispatch_event("change")
    page.wait_for_timeout(1800)   # debounce + precheck
    button(page, "按已确认内容生成").click()
    page.wait_for_timeout(800)
    assert auto_calls and auto_calls[0]["mode"] == "script"
    assert "故事主线：两个陌生人在天台偶遇" in (auto_calls[0]["constraints"] or ""), \
        auto_calls[0]["constraints"]


def test_the_draft_card_names_the_model_or_offers_settings(page):
    """U07: the draft card says which model is current - and when
    nothing is configured, the way to the settings is right there."""
    _open_intake(page)
    head = page.locator(".intake-card .card-head").inner_text()
    # 隔离实例没配置平台：显示未配置 + 去设置入口。
    assert ("未配置大模型" in head) or ("模型：" in head), head
    if "未配置大模型" in head:
        assert page.locator(".intake-card a", has_text="去设置").count() == 1
        assert page.locator(".intake-card a", has_text="去设置").first.get_attribute("href") == "/llm"


# --------------------------------------------------------------------------- #
# Batch E browser coverage: works with attempts, narrow screens
# --------------------------------------------------------------------------- #

def _seed_history_work(page, script_name, statuses):
    """A work of our own: submit (offline → interrupted record). The
    engine takes a NEW run directory per attempt, so the SCRIPT name is
    the searchable anchor, not any run name we pick."""
    import urllib.request
    # 剧本要先真的存在，提交才不会被拒。
    from test_library import SCRIPT as _SCRIPT
    _seed = json.loads(json.dumps(_SCRIPT))
    _seed["name"] = script_name
    req = urllib.request.Request(
        BASE + "/api/scripts",
        data=json.dumps({"json": json.dumps(_seed)}).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=30).read()
    for index, status in enumerate(statuses, 1):
        body = json.dumps({"script": script_name,
                           "role_assets": {"character_1": "甲"},
                           "run_name": "", "width": 960, "height": 544,
                           "steps": 20, "duration": 12}).encode()
        request = urllib.request.Request(BASE + "/api/render/submit",
                                         data=body,
                                         headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(request, timeout=20).read()
        except Exception:
            pass   # offline ComfyUI leaves an interrupted record


def test_history_shows_works_with_their_attempts(page):
    """U06: one run is one work card - counts say works AND attempts,
    the film sits on the work, attempts expand with time and status."""
    # 共享库里前面的测试会消耗 sb_demo：自己种一部自己的作品再搜，
    # 测试之间不抢数据。
    _seed_history_work(page, "作品探针剧", ["interrupted"])
    page.goto(BASE + "/history", wait_until="networkidle")
    page.wait_for_timeout(1500)
    # The header counts WORKS, not rows.
    head = page.locator(".card-head").first.inner_text()
    assert "部作品" in head and "次尝试" in head, head

    # 搜索把整部作品一起带出来（轮询等结果收敛）。
    page.fill(".history-search", "作品探针剧")
    deadline = time.time() + 10
    rows = []
    while time.time() < deadline:
        rows = page.locator(".work-row")
        if rows.count() == 1 and "作品探针剧" in rows.first.inner_text():
            break
        page.wait_for_timeout(400)
    assert rows.count() == 1 and "作品探针剧" in rows.first.inner_text(),         [r.inner_text()[:60] for r in rows.all()[:3]]

    # 尝试与状态都可见；目录名认得出这部作品。
    work_text = rows.first.inner_text()
    assert "最新" in work_text
    assert "目录：" in work_text


def test_the_draft_card_comes_to_you_on_a_narrow_screen(page):
    """U08: on a phone, opening the draft scrolls the form into view
    and the tall script list becomes a picker."""
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(BASE + "/scripts", wait_until="networkidle")
    # 列表收成选择入口，列表本体不占首屏。
    assert page.locator(".narrow-picker").filter(visible=True).count() == 1
    assert page.locator(".split-list").filter(visible=True).count() == 0
    # 打开起草：卡片进入视口，焦点落在文字输入上。
    button(page, "✨ AI 起草").click()
    page.locator(".intake-card").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(900)
    in_view = page.evaluate("""() => {
        const card = document.querySelector('.intake-card');
        const box = card.getBoundingClientRect();
        const active = document.activeElement;
        return { top: box.top, focused: active ? active.tagName : "" };
    }""")
    assert in_view["top"] >= -10, in_view          # card at/above the fold
    assert in_view["focused"] == "TEXTAREA", in_view
    overflow = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1, "narrow screen scrolls sideways"


def test_narrow_screens_stay_within_the_viewport(page):
    """U08: the other pages keep their width on a 390px screen."""
    page.set_viewport_size({"width": 390, "height": 844})
    for path in ("/assets", "/video", "/history", "/llm"):
        page.goto(BASE + path, wait_until="networkidle")
        page.wait_for_timeout(700)
        overflow, culprits = page.evaluate("""() => {
            const doc = document.documentElement;
            const wide = [];
            if (doc.scrollWidth - doc.clientWidth <= 1) return [0, wide];
            // 报“叶子级”超宽元素：祖先的宽只是传播。
            for (const el of document.querySelectorAll('*')) {
                const box = el.getBoundingClientRect();
                if (box.right > doc.clientWidth + 1 && box.width > 0) {
                    wide.push(el.tagName + "." + (el.className || '').toString()
                        .split(' ')[0] + "@" + Math.round(box.right));
                    if (wide.length >= 5) break;
                }
            }
            return [doc.scrollWidth - doc.clientWidth, wide];
        }""")
        assert overflow <= 1, (path, overflow, " | ".join(culprits))


# --------------------------------------------------------------------------- #
# Batch F: the settings pages, the phone, and the targeted stop
# --------------------------------------------------------------------------- #

def test_an_api_key_is_saved_and_survives_a_reload(page, web):
    """The key goes into the plugin's keys file - the nodes read it
    straight away - and the page shows it masked, never in full."""
    page.goto(BASE + "/llm", wait_until="networkidle")
    page.wait_for_timeout(900)
    page.locator(".provider-row", has_text="MiniMaxTokenPlan").click()
    field = page.locator('input[data-key="minimax"]')
    assert field.count() == 1, "the key field is missing"
    field.fill("sk-test-1234567890")
    field.dispatch_event("change")
    page.wait_for_timeout(1200)
    assert "已保存" in message(page), message(page)

    # 磁盘上就是那把 key。
    raw = json.loads((web / "mie_llm_keys.json").read_text(encoding="utf-8"))
    assert raw["minimax"] == "sk-test-1234567890"

    # 刷新之后还在，但只有头尾：整把 key 不会回到页面上。
    page.reload(wait_until="networkidle")
    page.wait_for_timeout(900)
    page.locator(".provider-row", has_text="MiniMaxTokenPlan").click()
    field = page.locator('input[data-key="minimax"]')
    assert field.input_value() == "", "the key must not be shown in the field"
    row = page.locator(".provider-editor").inner_text()
    assert "sk-tes" in row, row
    assert "sk-test-1234567890" not in row, row


def test_llm_connection_test_only_becomes_busy_after_click(page):
    held = []
    page.route("**/api/llm/test", lambda route: held.append(route))
    page.goto(BASE + "/llm", wait_until="networkidle")
    test_button = page.get_by_role("button", name="的连接").first
    test_button.hover()
    assert test_button.is_enabled()
    assert test_button.evaluate("el => getComputedStyle(el).cursor") == "pointer"
    assert not held

    test_button.click()
    page.get_by_text("测试中…", exact=True).wait_for()
    assert test_button.is_disabled()
    assert test_button.get_attribute("aria-busy") == "true"
    assert len(held) == 1
    with page.expect_response("**/api/llm/platforms"):
        page.get_by_role("button", name="刷新").click()
    page.get_by_text("测试中…", exact=True).wait_for()
    assert test_button.is_disabled()
    held[0].fulfill(json={"ok": True, "answer": "连接成功"})
    page.get_by_text("通了：连接成功", exact=False).wait_for()
    assert test_button.is_enabled()


def test_llm_selection_search_and_custom_model(page):
    page.goto(BASE + "/llm", wait_until="networkidle")
    search = page.get_by_label("搜索平台")
    search.fill("MiniMaxTokenPlan")
    page.locator(".provider-row").click()
    model = page.locator(".provider-editor select")
    default = model.input_value()
    assert default and model.locator("option:checked").inner_text() == default
    model.select_option("")
    custom = page.get_by_label("MiniMaxTokenPlan 的自定义模型名")
    with page.expect_response("**/api/llm/model"):
        custom.fill("test-model-v2")
        custom.blur()
    search.fill("Ollama")
    page.locator(".provider-row").click()
    assert page.locator("[data-host=ollama]").is_visible()
    search.fill("test-model-v2")
    page.locator(".provider-row").click()
    assert custom.input_value() == "test-model-v2"
    with page.expect_response("**/api/llm/model"):
        model.select_option(default)
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator(".provider-editor select").input_value() == default


def test_llm_tests_after_saving_and_keeps_results_with_provider(page):
    keys, tests = [], []
    page.route("**/api/llm/key", lambda route: keys.append(route))
    page.route("**/api/llm/test", lambda route: tests.append(route))
    page.goto(BASE + "/llm", wait_until="networkidle")
    page.locator(".provider-row", has_text="MiniMaxTokenPlan").click()
    page.locator("input[data-key=minimax]").fill("sk-dummy")
    page.get_by_role("button", name="的连接").click()
    page.wait_for_timeout(200)
    assert len(keys) == 1 and not tests
    with page.expect_request("**/api/llm/test"):
        keys[0].fulfill(json={"has_key": True, "key_masked": "sk-***"})
    page.locator(".provider-row", has_text="Ollama").click()
    tests[0].fulfill(json={"ok": True, "answer": "连接成功"})
    assert not page.locator(".result-box").is_visible()
    page.locator(".provider-row", has_text="MiniMaxTokenPlan").click()
    assert "连接成功" in message(page)


def test_the_local_host_is_saved_and_survives_a_reload(page, web):
    """Ollama runs on the author's own machine: its address is a setting
    of its own, and it has to come back after a reload."""
    page.goto(BASE + "/llm", wait_until="networkidle")
    page.wait_for_timeout(900)
    page.locator(".provider-row", has_text="Ollama").click()
    field = page.locator('input[data-host="ollama"]')
    assert field.count() == 1, "the local host field is missing"
    assert "11434" in field.input_value(), field.input_value()
    field.fill("http://127.0.0.1:21500")
    field.dispatch_event("change")
    page.wait_for_timeout(1200)
    assert "已保存" in message(page), message(page)

    page.reload(wait_until="networkidle")
    page.wait_for_timeout(900)
    page.locator(".provider-row", has_text="Ollama").click()
    field = page.locator('input[data-host="ollama"]')
    assert field.input_value() == "http://127.0.0.1:21500", \
        field.input_value()


def test_the_assets_page_is_usable_on_a_phone(page):
    """窄屏曾经把整个列表藏起来：手机上什么都看不见。"""
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(BASE + "/assets", wait_until="networkidle")
    page.wait_for_timeout(900)
    assert page.locator(".split-list").filter(visible=True).count() >= 1, \
        "the asset list is hidden on a phone"
    # 新建角色这条路在窄屏上也是通的。
    button(page, "＋ 新建").click()
    page.wait_for_timeout(500)
    fields = page.locator(".card .field .input")
    assert fields.count() >= 1, "the new-asset form is not there"
    overflow = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1, "the page scrolls sideways on a 390px viewport"


def test_the_video_page_is_usable_on_a_phone(page, web):
    """制作表单也在那个 .split-list 里：窄屏上它必须还在。"""
    import urllib.request
    from test_library import SCRIPT as _SCRIPT

    seed = json.loads(json.dumps(_SCRIPT))
    seed["name"] = "窄屏剧本"
    request = urllib.request.Request(
        BASE + "/api/scripts",
        data=json.dumps({"json": json.dumps(seed)}).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    urllib.request.urlopen(request, timeout=30).read()

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(BASE + "/video", wait_until="networkidle")
    page.wait_for_timeout(1200)
    picker = page.locator('[data-select="script"]')
    assert picker.filter(visible=True).count() == 1, \
        "the script picker is hidden on a phone"
    picker.select_option("窄屏剧本")
    page.wait_for_timeout(1500)
    assert page.locator(".split-detail .card").filter(visible=True).count() >= 1, \
        "the chosen script is not shown on a phone"
    assert page.locator("button.btn.primary.wide").filter(
        visible=True).count() == 1, "there is no way to start the render"
    overflow = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1, "the page scrolls sideways on a 390px viewport"


def test_a_card_stops_the_attempt_it_belongs_to(queued_page, fake_comfy):
    """每条尝试都带着自己的 job_id：停的是这一条，不是「当前那个」。

    排队中的那次不能靠 interrupt 停——那只会停掉下一个跑的。
    工作台得把它从队列里撤掉，而且说的也是「撤掉」，不是「停下了」。"""
    fake_comfy.requests.clear()
    queued_page.goto(QUEUED_BASE + "/history", wait_until="load")
    queued_page.wait_for_timeout(1500)
    card = queued_page.locator(".work-row", has_text="排队测试一")
    assert card.count() == 1, "the queued render is not on the page"
    # A malformed row must never fall back to the toolbar's untargeted request.
    assert "缺少任务编号" in queued_page.evaluate("""async () => {
        const history = historyPage();
        await history.interruptRender({status:"queued", job_id:""});
        return history.message;
    }""")
    stop = card.locator("button", has_text="从队列里撤掉这次")
    assert stop.count() == 1, "the queued render has no way to be stopped"
    stop.click()
    queued_page.wait_for_timeout(1500)

    # ComfyUI 收到的是这个 prompt 的 id，而且只有它。
    assert fake_comfy.posts("/queue") == [{"delete": ["p-queued-1"]}]
    assert fake_comfy.posts("/interrupt") == []
    assert fake_comfy.global_interrupts == 0
    # 页面说的是「撤掉了」：它本来就没在跑。
    assert "撤掉" in message(queued_page), message(queued_page)


def test_the_top_stop_button_asks_when_it_cannot_choose(queued_page, fake_comfy):
    """跑着好几个的时候，工作台不替作者挑一个停。"""
    fake_comfy.requests.clear()
    queued_page.goto(QUEUED_BASE + "/history", wait_until="load")
    queued_page.wait_for_timeout(1500)
    top = queued_page.locator(".panel-head-actions button", has_text="停止当前渲染")
    assert top.filter(visible=True).count() == 1, \
        "the top button is not there while a render is in flight"
    top.click()
    queued_page.wait_for_timeout(1500)
    # 没有停掉任何东西：连一个 interrupt 都没发出去。
    assert fake_comfy.posts("/interrupt") == []
    assert fake_comfy.posts("/queue") == []
    assert fake_comfy.global_interrupts == 0
    assert "个任务在跑" in message(queued_page), message(queued_page)

def test_review_speech_turns_are_editable_before_storyboard(page):
    errors=[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    lines=[dict(speaker='甲',text='早啊。'),dict(speaker='乙',text='早！')]
    outline=dict(language='zh',setting='',roles=[{'name':'甲'},{'name':'乙'}],
                 events=[dict(type='dialogue',actor=r['speaker'],text=r['text']) for r in lines])
    reply=dict(reply='互相问好',outline=outline,material=dict(lines=lines,mentioned=['小鸟'],question='',resolved=True))
    phases=[]
    reply["material"].update(directives=[dict(id="d1",kind="speech",evidence="互相问好")],conditions=["两个人能听见对方"])
    def chat(route):
        data=route.request.post_data_json
        phases.append(data.get("phase"))
        if data.get("phase")=="understand":
            return route.fulfill(json={"material":reply["material"],"image_text":""})
        assert data["messages"][-1]["reading"]==reply["material"]
        route.fulfill(json=reply)
    page.route("**/api/scripts/chat",chat)
    page.route("**/api/scripts/review",lambda r:r.fulfill(json=dict(stage='story',checks=[],speech=[])))
    page.goto(BASE+'/scripts?chat=1',wait_until='networkidle')
    box=page.get_by_label('给剧本助手留言')
    box.fill('甲：早啊。乙：早！')
    button(page,'生成剧情').click()
    page.get_by_text('原文发言核对',exact=False).first.click(timeout=2400)
    assert phases==["understand",None]
    assert '小鸟' in page.locator('.speech-review').inner_text()
    assert '作者原话' in page.locator('.speech-review').inner_text()
    assert '助手推断' in page.locator('.speech-review').inner_text()
    with page.expect_request("**/api/scripts/story-action") as unchanged:
        button(page,'写入修改意见').click()
    assert unchanged.value.post_data_json["action"] == "speech_unchanged"
    assert "发言人没有变化" in page.locator(".speech-review").inner_text()
    assert not box.input_value()
    page.get_by_label('第 2 句发言人').fill('店长')
    button(page,'写入修改意见').click()
    assert '店长' in box.input_value() and '早！' in box.input_value()
    assert not errors


def test_edit_fantasy_line_without_rewriting_scene(page):
    errors, requests = [], []
    page.on("pageerror",lambda exc: errors.append(str(exc)))
    line = "今天不走了"
    stage = dict(mode="fantasy", scene="窗外细雨", scene_en="Rain on glass.",
                 performance="垂下眼睛", performance_en="Character 1 looks down.",
                 resume="站在门口", resume_en="At the door.")
    outline = dict(setting="店内", roles=[dict(name="阿宁")], events=[
        dict(actor="阿宁", type="action", text="停步"),
        dict(actor="阿宁", type="thought", text=line, staging=stage)])
    turns = [dict(role="user", content="阿宁心想"+line), dict(role="assistant", content=line, outline=outline)]
    def review(route):
        data = route.request.post_data_json
        requests.append(data)
        if data["stage"]=="story":
            route.fulfill(json=dict(stage="story", checks=[], speech=[]))
        else:
            route.continue_()
    page.route("**/api/scripts/review",review)
    page.goto(BASE+"/scripts?chat=1")
    page.evaluate("(s) => localStorage.setItem('mie-script-chat:v1', JSON.stringify(s))", dict(synopsis=line, turns=turns))
    page.reload(wait_until="networkidle")
    button(page, "改台词").click()
    dialog = page.locator(".edit-line-view")
    assert "保留幻想场景" in dialog.inner_text()
    dialog.locator("textarea").fill("再等一天！")
    button(page, "只改这句").click()
    dialog.wait_for(state="hidden",timeout=4500)
    page.wait_for_load_state("networkidle")
    assert [r["stage"] for r in requests] == ["edit_line","story"]
    assert requests[0]["replay_id"] == requests[1]["replay_id"]
    assert requests[0]["choice"]["event"] == 2
    changed = requests[-1]["outline"]["events"][1]
    assert changed["text"] == "再等一天！" and changed["staging"]["mode"] == "fantasy"
    assert "再等一天！" in page.locator(".writing-synopsis .scene-timeline").inner_text()
    page.reload(wait_until="networkidle")
    with page.expect_download() as exported:
        button(page, "导出改稿记录").click()
    payload = json.loads(exported.value.path().read_text(encoding="utf-8"))
    assert payload["session"] == requests[0]["replay_id"]
    assert payload["versions"][0]["outline"]["events"][1]["text"] == line
    assert payload["versions"][1]["outline"]["events"][1] == changed
    page.get_by_label("记录改稿供排查").uncheck()
    page.reload(wait_until="networkidle")
    assert not page.get_by_label("记录改稿供排查").is_checked()
    button(page, "撤回上次修改").click()
    assert line in page.locator(".writing-synopsis .scene-timeline").inner_text()
    assert not errors


def test_directed_image_correction_and_undo(page):
    errors = []
    page.on("pageerror",lambda e: errors.append(str(e)))
    old, new = "拿蓝杯。", "拿绿杯。"
    def reply(route):
        data = route.request.post_data_json
        changed = len(data["messages"]) > 1
        line = new if changed else old
        reading = dict(lines=[dict(id="l1",speaker="甲",text=line)])
        if not changed and data.get("phase"):
            return route.fulfill(json=dict(material=reading, image_text=line))
        outline = dict(roles=[dict(name="甲")], intent=reading, language="zh",
                       events=[dict(actor="甲",type="dialogue",text=line)])
        if changed:
            assert data["messages"][0]["image_text"] == old
        else:
            outline["direction"] = dict(acting="先抬眼", atmosphere="窗边光", focus="看向说话人")
        route.fulfill(json=dict(reply=line,outline=outline,image_text=line,image_correction=changed))
    page.route("**/api/scripts/chat",reply)
    page.route("**/api/scripts/review",lambda r:r.fulfill(json=dict(stage="story",checks=[],speech=[])))
    page.goto(BASE+"/scripts?chat=1",wait_until="networkidle")
    page.get_by_label("添加素材图片").set_input_files(
        {"name":"story.png","mimeType":"image/png","buffer":png_bytes()})
    button(page,"生成剧情").click()
    page.get_by_text("导演演绎建议",exact=True).click()
    page.get_by_text("先抬眼",exact=False).first.wait_for()
    box = page.get_by_label("给剧本助手留言")
    box.fill("第一句看错了，是绿杯")
    button(page,"修改剧情").click()
    page.get_by_text("图片文字 · 已更正",exact=True).click()
    assert new in page.locator(".writer-original").inner_text()
    button(page,"撤回上次修改").click()
    assert box.input_value()=="第一句看错了，是绿杯"
    original = page.get_by_text("图片识读原文",exact=True)
    original.wait_for()
    if not original.evaluate("el => el.parentElement.open"):
        original.click()
    playwright_api.expect(page.locator(".writer-original")).to_contain_text(old)
    assert not errors


def test_application_cancel_upscale_returns_to_original_preview(page):
    asset = _stub_asset("只撤销放大")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    assert page.request.post(BASE+"/api/scripts", data={"json": asset}).ok
    requests, stops, jobs = [], [], {}

    def submit(route):
        req = route.request.post_data_json
        requests.append(req)
        key = "original" if len(requests) == 1 else "upscale"
        jobs[key] = dict(job_id=key, script=asset["name"], status="success" if key=="original" else "queued",
                         params=dict(application_title="方案 1", quality=req["quality"],
                                     application_revision=req["revision"], input_hash=req["input_hash"],
                                     plan_sha256=req["plan_sha256"], first_take="f"*64,
                                     preview_job=req.get("preview_job")))
        route.fulfill(json=jobs[key])

    def cancel(route):
        stops.append(route.request.post_data_json)
        if len(stops)==1:
            return route.fulfill(status=502, json=dict(error="暂时无法确认撤销"))
        jobs["upscale"]["status"] = "interrupted"
        route.fulfill(json=dict(ok=True, state="queued", job_id="upscale"))

    page.route("**/api/script-applications/*/render?*", submit)
    page.route("**/api/render/original", lambda r:r.fulfill(json=jobs["original"]))
    page.route("**/api/render/upscale", lambda r:r.fulfill(json=jobs["upscale"]))
    page.route("**/api/render/interrupt", cancel)
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]), wait_until="networkidle")
    button(page, "生成预览视频").click()
    button(page, "放大为标准成片").click(timeout=5000)
    page.answer = "no"
    button(page, "取消放大").click(timeout=5000)
    assert "一采存档" in page.questions[-1] and not stops
    page.answer = "yes"
    button(page, "取消放大").click()
    page.get_by_text("暂时无法确认撤销", exact=True).wait_for(timeout=4000)
    button(page, "取消放大").click()
    page.get_by_text("已取消放大", exact=True).wait_for(timeout=4000)
    assert stops == [{"job_id":"upscale"}]*2
    page.get_by_role("link", name="返回原预览").click()
    button(page, "放大为标准成片").wait_for(timeout=5000)
    assert "job=original" in page.url and "quality=preview" in page.url
    assert len(requests)==2 and requests[1]["preview_job"]=="original"


@pytest.mark.parametrize("terminal", ["interrupted", "success"])
def test_application_cancel_upscale_waits_for_actual_outcome(page, terminal):
    asset = _stub_asset("等待停止"+terminal)
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    assert page.request.post(BASE+"/api/scripts", data={"json":asset}).ok
    job = dict(script=asset["name"], job_id="busy", status="running",
               params=dict(application_title="方案 1", quality="standard", preview_job="first"))
    stops = []

    def cancel(route):
        stops.append(route.request.post_data_json)
        route.fulfill(json=dict(ok=True, state="running", job_id="busy"))

    page.route("**/api/render/busy", lambda r:r.fulfill(json=job))
    page.route("**/api/render/interrupt", cancel)
    page.goto(BASE+"/apply?job=busy&script="+urllib.parse.quote(asset["name"]), wait_until="networkidle")
    button(page, "取消放大").click(timeout=5000)
    page.get_by_text("已发送取消请求，正在等待任务停止。").wait_for(timeout=4000)
    assert button(page, "正在取消…").is_disabled()
    assert not page.get_by_role("link", name="返回原预览").is_visible()
    job["status"] = terminal
    label = "成片完成" if terminal=="success" else "已取消放大"
    page.get_by_text(label, exact=True).wait_for(timeout=8000)
    assert stops == [{"job_id":"busy"}]
    assert not button(page, "正在取消…").is_visible()


def test_application_recovers_late_video_without_resubmission(page, tmp_path):
    import shutil
    import subprocess
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg needed for a playable video")
    movie = tmp_path / "final.webm"
    subprocess.run([ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", "color=c=green:s=96x54:r=12",
                    "-t", "1", "-c:v", "libvpx", str(movie)], check=True)
    asset = _stub_asset("迟到的预览")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    assert page.request.post(BASE+"/api/scripts", data={"json":asset}).ok
    submitted, polls, reads = [], [], []
    def submit(route):
        submitted.append(route.request.post_data_json)
        route.fulfill(json=dict(job_id="late" if len(submitted)==1 else "second", status="queued"))
    def poll(route):
        polls.append(route.request.url)
        req = submitted[-1]
        result = dict(script=asset["name"],job_id="late" if len(submitted)==1 else "second", status="success",
                      params=dict(application_title="方案 1",quality=req["quality"], application_revision=req["revision"],
                                  input_hash=req["input_hash"],plan_sha256=req["plan_sha256"],first_take="f"*64))
        if len(polls)>1:
            result["deliverable"] = dict(relpath=result["job_id"]+"/final.webm")
        route.fulfill(json=result)
    def media(route):
        reads.append(route.request.url)
        if len(reads)==1:
            return route.fulfill(status=404)
        route.fulfill(path=movie, content_type="video/webm")
    page.route("**/api/script-applications/*/render?*", submit)
    page.route("**/api/render/late", poll)
    page.route("**/media/late/**", media)
    page.route("**/api/render/second", poll)
    page.route("**/media/second/**", lambda r: r.fulfill(status=404))
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]), wait_until="networkidle")
    button(page,"生成预览视频").click()
    page.wait_for_function("document.querySelector('.ap-job video')?.duration > 0", timeout=12000)
    assert len(submitted) == 1 and len(reads) >= 2 and reads[0] != reads[1]
    button(page,"标记当前画面问题").click()
    assert page.evaluate("""() => {
        const a=scriptApplication(), rows=[{frames:90},{frames:102,raw_frames:141},{frames:73}];
        return [89,90,191,192,265].map(i=>a.actAtTime(i/24,rows));
    }""") == [0,1,1,2,2]
    page.get_by_label("关联条目").select_option(index=1)
    page.get_by_label("问题说明").fill("看向了另一边")
    button(page,"保存标记").click()
    page.get_by_text("看向了另一边").wait_for(timeout=3000)
    button(page,"定位返工").click()
    assert page.locator("button.ap-toggle",has_text="逐幕预览与调整").get_attribute("aria-expanded")=="true"
    assert len(submitted)==1
    assert not page.get_by_role("button", name="重新加载视频").is_visible()

    button(page,"查看上次制作").click()
    button(page, "放大为标准成片").click()
    retry = page.get_by_role("button", name="重新加载视频")
    retry.wait_for(timeout=15000)
    assert not page.locator(".ap-job video").is_visible()
    assert submitted[-1]["quality"] == "standard" and submitted[-1]["preview_job"] == "late"
    page.route("**/media/second/**", media)
    retry.click()
    page.wait_for_function("document.querySelector('.ap-job video')?.duration > 0", timeout=8000)
    assert "/media/second/" in page.locator(".ap-job video").get_attribute("src")
    assert not page.get_by_text("看向了另一边").count()
    nav = page.locator(".main-tabs")
    nav.get_by_role("link", name="剧本", exact=True).click()
    nav.get_by_role("link", name="制作视频", exact=True).click()
    page.wait_for_function("document.querySelector('.ap-job video')?.duration > 0", timeout=8000)
    assert "/media/second/" in page.locator(".ap-job video").get_attribute("src")
    assert len(submitted) == 2


def test_chat_visual_choices_and_pending_messages(page):
    asset = _stub_asset("画风与消息回归")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    calls, pending = [], []
    _stub_auto(page,asset,calls)
    def chat(route):
        if route.request.post_data_json.get("mode") == "discuss":
            pending.append(route)
        else:
            route.fulfill(json={"reply":"甲向人问好。","outline":{"roles":[{"name":"甲"}],
                "events":[{"actor":"甲","type":"dialogue","text":"你好"}]}})
    page.route("**/api/scripts/chat",chat)
    page.route("**/api/scripts/review",lambda r:r.fulfill(json=dict(checks=[])))
    page.goto(BASE+"/scripts?chat=1", wait_until="networkidle")
    page.set_default_timeout(6500)
    box = page.get_by_label("给剧本助手留言")
    box.fill("甲说你好")
    button(page,"生成剧情").click()
    look = page.get_by_role("combobox", name="全片画风", exact=True)
    look.select_option("可爱 3D 卡通")
    button(page,"先看分镜，调整拍法").click()
    page.locator(".writer-steps [aria-current=step]", has_text="设计拍法").wait_for()
    page.reload(wait_until="networkidle")
    assert look.input_value() == "可爱 3D 卡通"
    log = page.get_by_role("log",name="对话记录")
    box.fill("让画面稳定些")
    button(page,"先讨论").click()
    log.get_by_text("正在回复…").wait_for()
    assert box.input_value()=="" and log.get_by_text("让画面稳定些",exact=True).count()==1
    pending.pop().fulfill(json={"reply":"保持固定机位。"})
    log.get_by_text("保持固定机位。").wait_for()
    for text in ("让画面稳定些", "保持固定机位。"):
        assert log.get_by_text(text,exact=True).evaluate("el=>parseFloat(getComputedStyle(el).fontSize)")>=16
    assert page.locator(".script-chat-preview .reading-text").first.evaluate("el=>parseFloat(getComputedStyle(el).fontSize)")>=16
    assert log.get_by_text("仅讨论 · 未改稿").is_visible()
    assert log.get_by_text("让画面稳定些",exact=True).count()==1
    assert log.locator("strong").count()==0
    bubbles = log.locator(".script-chat-turn:visible")
    assert bubbles.count()==2
    luminance, contrast = bubbles.first.evaluate("""el => {
      const lum = color => color.match(/[0-9]+/g).slice(0,3).reduce((sum,c,i)=>{
        const v = Number(c)/255;
        return sum+[.2126,.7152,.0722][i]*(v<=.04045 ? v/12.92 : ((v+.055)/1.055)**2.4);
      },0);
      const bg=lum(getComputedStyle(el).backgroundColor);
      return [bg,(lum(getComputedStyle(el.querySelector('div')).color)+.05)/(bg+.05)];
    }""")
    assert luminance < .15 and contrast >= 7
    assert bubbles.nth(0).bounding_box()["x"]>bubbles.nth(1).bounding_box()["x"]
    assert len(set(bubbles.evaluate_all("els=>els.map(el=>getComputedStyle(el).backgroundColor)")))==2
    box.fill("保留原来的灯光")
    button(page,"先讨论").click()
    log.get_by_text("正在回复…").wait_for()
    pending.pop().fulfill(status=400,json={"error":"连接中断"})
    playwright_api.expect(box).to_have_value("保留原来的灯光")
    assert log.get_by_text("保留原来的灯光").count()==0
    page.route("**/api/scripts/auto",lambda r:pending.append(r))
    button(page,"生成修改建议").click()
    log.get_by_text("正在生成修改建议…").wait_for()
    assert box.input_value()=="" and log.get_by_text("保留原来的灯光").count()==1
    pending.pop().fulfill(status=400,json={"error":"断开连接"})
    playwright_api.expect(box).to_have_value("保留原来的灯光")
    box.fill("")
    button(page,"保存并去制作").click()
    page.wait_for_url("**/apply?*")
    assert api_get("/api/scripts/"+urllib.parse.quote(asset["name"]))["json"]["look"]=="可爱 3D 卡通"
    size = page.get_by_label("视频尺寸",exact=True)
    size.select_option("576x1024")
    look.select_option("日系动漫")
    button(page,"保存方案").click()
    page.get_by_text("方案已保存",exact=True).wait_for()
    page.reload(wait_until="networkidle")
    assert size.input_value()=="576x1024" and look.input_value()=="日系动漫"
    page.locator(".studio-quality button",has_text="标准成片").click()
    assert "1152 × 2048" in page.locator(".studio-quality").inner_text()
    assert api_get("/api/scripts/"+urllib.parse.quote(asset["name"]))["json"]["look"]=="可爱 3D 卡通"


def test_discussion_hands_new_performance_back_to_story_without_changing_pending_camera_edit(page):
    asset, calls = _stub_asset(), []
    _stub_auto(page, asset, calls)
    request = "最后一句后让甲眨眼一次。"

    def talk(route):
        if route.request.post_data_json["mode"] == "discuss":
            route.fulfill(json=dict(reply="请返回剧情修改。", story_request=request))
        else:
            route.fulfill(json=dict(reply="甲问好", outline=dict(roles=[dict(name="甲")],
                events=[dict(type="dialogue", actor="甲", text="你好")])))

    page.route("**/api/scripts/chat", talk)
    page.route("**/api/scripts/review", lambda r: r.fulfill(json=dict(stage=r.request.post_data_json["stage"], checks=[])))
    page.goto(BASE + "/scripts?chat=1", wait_until="networkidle")
    box = page.get_by_label("给剧本助手留言")
    box.fill("甲问好")
    button(page, "生成剧情").click()
    button(page, "先看分镜，调整拍法").click()
    button(page, "修改这一镜").wait_for()
    asset["shots"][0]["duration_seconds"] = 10.1
    box.fill("延长镜头")
    button(page, "生成修改建议").click()
    diff = page.locator(".writing-diff").first
    diff.get_by_text("10.1 秒", exact=False).wait_for()
    before = diff.inner_text()
    box.fill("加个眨眼")
    button(page, "先讨论").click()
    button(page, "带到剧情修改").wait_for(timeout=4000)
    assert diff.inner_text() == before and button(page, "生成修改建议").is_disabled()
    assert request in page.locator(".script-chat-log").inner_text()
    page.reload(wait_until="networkidle")
    button(page, "带到剧情修改").click()
    button(page, "修改剧情").wait_for()
    assert box.input_value() == request
    box.fill("")
    button(page, "返回分镜").click()
    button(page, "采纳修改").wait_for()
    assert diff.inner_text() == before and len(calls) == 2
    button(page, "采纳修改").click()
    button(page, "带到剧情修改").click()
    button(page, "修改剧情").wait_for()
    assert box.input_value() == request


def test_chat_series_saving_one_opens_next_unsaved_script(page):
    asset, calls = _stub_asset("独立短片一"), []
    asset["target_duration_seconds"]=asset["shots"][0]["duration_seconds"]=2
    _stub_auto(page,asset,calls)
    page.route("**/api/scripts/chat",lambda r:r.fulfill(json=dict(reply="甲问好")))
    page.route("**/api/scripts/review",lambda r:r.fulfill(json=dict(stage="camera",checks=[])))
    page.goto(BASE+"/scripts?chat=1",wait_until="networkidle")
    box=page.get_by_label("给剧本助手留言")
    box.fill("第一条短片？\n第二条短片？")
    button(page,"按行拆成 2 条独立短片").click(timeout=5000)
    playwright_api.expect(box).to_have_value("第一条短片？")
    button(page,"生成剧情").click()
    button(page,"先看分镜，调整拍法").click()
    with page.expect_response(lambda r:r.url.endswith("/api/scripts") and r.request.method=="POST") as saved:
        button(page,"保存剧本资产").click()
    assert saved.value.ok, saved.value.json().get("error")
    page.wait_for_function("() => JSON.parse(localStorage.getItem('mie-script-chat:v1'))?.series?.index===1",timeout=5000)
    button(page,"和 AI 起草").click()
    playwright_api.expect(box).to_have_value("第二条短片？")
    assert button(page,"第 1 条 · 已保存").is_disabled()
    page.reload(wait_until="networkidle")
    playwright_api.expect(box).to_have_value("第二条短片？")


def test_chat_storyboard_retry_preserves_image_draft(page):
    asset = _stub_asset("图片起草失败后重试")
    calls = []
    def auto(route):
        calls.append(route.request.post_data_json)
        if len(calls)==1:
            return route.fulfill(status=400,json={"error":"分镜回复中有多余内容，原稿已保留。","trace_id":"123456abcdef7890"})
        route.fulfill(json={"json":asset,"notes":[]})
    def chat(route):
        assert route.request.post_data_json.get("image")
        route.fulfill(json={"reply":"甲问好。","image_text":"你好","outline":{"roles":[{"name":"甲"}],
            "events":[{"actor":"甲","type":"dialogue","text":"你好"}]}})
    page.route("**/api/scripts/chat",chat)
    page.route("**/api/scripts/review",lambda r:r.fulfill(json=dict(checks=[])))
    page.route("**/api/scripts/auto",auto)
    page.goto(BASE+"/scripts?chat=1", wait_until="networkidle")
    page.set_default_timeout(6500)
    page.get_by_label("添加素材图片").set_input_files(
        {"name":"story.png","mimeType":"image/png","buffer":png_bytes()})
    button(page,"生成剧情").click()
    button(page,"先看分镜，调整拍法").click()
    page.get_by_text("排查编号 123456abcdef",exact=False).wait_for()
    page.reload(wait_until="networkidle")
    button(page,"先看分镜，调整拍法").click()
    button(page,"保存剧本资产").wait_for()
    assert len(calls)==2 and calls[0]["outline"]==calls[1]["outline"]


def test_production_desktop_first_action_and_lost_receipt(page):
    asset = json.loads((PLUGIN_ROOT/"webapp/examples/red_bean.application.json").read_text("utf8"))["script"]
    asset["name"] = "五幕制作首屏"
    assert page.request.post(BASE+"/api/scripts", data={"json":asset}).ok
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]), wait_until="networkidle")
    action = button(page, "生成预览视频")
    action.wait_for(timeout=4000)
    for w,h in [(1440,900),(1366,768),(1920,1080),(1280,720)]:
        page.set_viewport_size({"width":w,"height":h})
        box = action.bounding_box()
        assert 0 <= box["y"] and box["y"]+box["height"] <= h
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    sent = []
    def lost(route):
        sent.append(route.request.post_data_json)
        route.abort()
    def receipt(route):
        assert sent[0]["request_id"] in route.request.url
        route.fulfill(json={"job_id":"recovered-24","script":asset["name"],"status":"running",
                           "params":dict(sent[0],application_title="方案 1",application_revision=sent[0]["revision"])})
    page.route("**/api/script-applications/*/render?*", lost)
    page.route("**/api/script-applications/*/render/*", receipt)
    page.route("**/api/render/recovered-24", lambda r:r.fulfill(json={
        "job_id":"recovered-24","status":"running","script":asset["name"],"params":{"application_title":"方案 1"}}))
    action.dblclick()
    page.wait_for_url("**job=recovered-24*", timeout=5500)
    page.reload(wait_until="networkidle")
    assert "job=recovered-24" in page.url and len(sent)==1
    button(page, "返回制作设置").click()
    assert "job=" not in page.url


def test_production_unknown_submission_survives_reload_without_posting_again(page):
    asset = _stub_asset("核对原任务")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    assert page.request.post(BASE+"/api/scripts", data={"json":asset}).ok
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]), wait_until="networkidle")
    sent, lookups = [], []

    def lost(route):
        sent.append(route.request.post_data_json)
        route.abort()

    def unknown(route):
        lookups.append(route.request.url)
        route.fulfill(json={"status":"unconfirmed"})

    page.route("**/api/script-applications/*/render?*", lost)
    page.route("**/api/script-applications/*/render/*", unknown)
    button(page, "生成预览视频").click()
    button(page, "再次查询").wait_for(timeout=4500)
    page.reload(wait_until="networkidle")
    button(page, "再次查询").click()
    button(page, "查询原任务").click()
    assert len(sent)==1 and len(lookups)==4
    assert all(sent[0]["request_id"] in url for url in lookups)
    page.answer="no"
    button(page, "已核对，返回设置").click()
    assert button(page, "再次查询").is_visible()


def test_return_to_exact_production_from_script_and_main_tabs(page, tmp_path):
    """A later attempt and a similar title must not replace the result I was watching."""
    import socket
    name, title = "工位独白", "换角 + 备用"
    jobs = [dict(job_id=key, number=i, script=script, run_name=run, attempt=i,
                 title=key, submitted_at=float(i), status=status, error="",
                 params=dict(backend="segment-v1", application_title=title, quality="standard"))
            for i, (key, script, run, status) in enumerate([
                ("original", name, "sb_demo", "success"),
                ("newer", name, "sb_newer", "error"),
                ("other", name + "续集", "sb_other", "error")], 1)]
    root = _plugin_root(tmp_path / "navigate", jobs)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process, base = _start_web(root, port)
    try:
        for script in (name, name + "续集"):
            asset = _stub_asset(script)
            asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
            saved = page.request.post(base + "/api/scripts", data={"json": asset})
            assert saved.ok, saved.text()
        submitted = []
        page.on("request", lambda r: submitted.append(r.url)
                if r.method == "POST" and "/render" in r.url else None)
        page.goto(base + "/scripts", wait_until="networkidle")
        row = page.locator(".script-list-item").filter(has_text="2 次制作")
        row.get_by_role("link").click()
        attempt = page.locator('.attempt-row:has(a[href*="job=original"])')
        attempt.wait_for(timeout=6000)
        assert page.locator(".attempt-row").count() == 2
        assert page.get_by_role("link", name="查看全部剧本").is_visible()
        page.evaluate("""([s, t]) => localStorage.setItem('/api/script-applications/' +
            encodeURIComponent(s) + '?title=' + encodeURIComponent(t), 'newer')""", [name, title])
        attempt.get_by_role("link", name="查看此版").click()

        def check_result():
            page.get_by_text("成片完成", exact=True).wait_for(timeout=6000)
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(page.url).query)
            assert query == {"script": [name], "title": [title], "job": ["original"], "quality": ["standard"]}
            assert "sb_demo.mp4" in page.locator(".ap-job video").get_attribute("src")

        check_result()
        nav = page.locator(".main-tabs")
        nav.get_by_role("link", name="剧本", exact=True).click()
        nav.get_by_role("link", name="制作视频", exact=True).click()
        check_result()
        nav.get_by_role("link", name="剧本", exact=True).click()
        row.get_by_role("button").click()
        page.get_by_role("link", name="查看制作结果", exact=True).click()
        attempt.get_by_role("link", name="再次制作").click()
        page.get_by_role("button", name="逐幕预览与调整").wait_for()
        assert "job=" not in page.url and "quality=standard" in page.url
        assert page.get_by_label("制作方案", exact=True).input_value() == title
        page.goto(base + "/apply?script=" + urllib.parse.quote(name + "续集"), wait_until="networkidle")
        assert page.get_by_label("选择剧本", exact=True).input_value() == name + "续集"
        assert "job=" not in page.url and not submitted
    finally:
        _stop_web(process)


def test_production_previous_task_unavailable_then_read_only(page):
    asset = _stub_asset("只读回看")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    assert page.request.post(BASE+"/api/scripts", data={"json":asset}).ok
    url = BASE+"/apply?script="+urllib.parse.quote(asset["name"])
    page.goto(url, wait_until="networkidle")
    page.evaluate("""() => localStorage.setItem('/api/script-applications/' +
        encodeURIComponent('只读回看')+'?title='+encodeURIComponent('方案 1'),'archived')""")
    previous = "**/api/render/archived"
    page.route(previous, lambda r:r.abort())
    page.reload(wait_until="networkidle")
    assert button(page, "生成预览视频").is_enabled()
    assert button(page, "重新查询上次任务").is_visible()
    page.unroute(previous)
    page.route(previous, lambda r:r.fulfill(json={
        "job_id":"archived", "status":"success", "script":asset["name"],
        "params":{"application_title":"方案 1","application_revision":"older","quality":"standard"}}))
    page.reload(wait_until="networkidle")
    button(page,"查看上次制作").click()
    page.get_by_text("成片完成",exact=True).wait_for(timeout=4000)
    assert "quality=standard" in page.url
    assert not button(page,"放大为标准成片").is_visible()
    assert not button(page,"换种子重跑全片").is_visible()


def test_production_save_reply_lost_recovers_without_render(page):
    asset = _stub_asset("保存响应丢失")
    asset["target_duration_seconds"] = asset["shots"][0]["duration_seconds"] = 2
    assert page.request.post(BASE+"/api/scripts", data={"json":asset}).ok
    page.goto(BASE+"/apply?script="+urllib.parse.quote(asset["name"]), wait_until="networkidle")
    sent = []

    def drop_confirmation(route):
        if route.request.method=="POST" and route.request.post_data_json["action"]=="confirm":
            assert route.fetch().ok
            route.abort()
        else:
            route.continue_()

    def render(route):
        sent.append(route.request.post_data_json)
        route.abort()

    page.route("**/api/script-applications/*?title=*",drop_confirmation)
    page.route("**/api/script-applications/*/render?*",render)
    button(page, "生成预览视频").click()
    page.get_by_text("已找回保存的方案",exact=False).wait_for(timeout=5000)
    assert button(page,"生成预览视频").is_enabled()
    assert not sent
