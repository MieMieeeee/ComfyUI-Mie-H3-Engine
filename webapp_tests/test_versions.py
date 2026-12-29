"""The versions of a script.

Every save makes a new version and keeps the one it replaced. The
point of these tests is that the old version is still there, readable,
and that the engine is not disturbed by the history.
"""

from __future__ import annotations

import json

import pytest

from webapp.services import library, versions

from test_library import SCRIPT


NAME = "测试剧本"


def _script(text: str = "你好") -> dict:
    """The fixture script, saying something else."""
    script = json.loads(json.dumps(SCRIPT))
    script["source_script"] = "甲：" + text
    script["shots"][0]["events"][0]["text"] = text
    return script


# --------------------------------------------------------------------------- #
# the store
# --------------------------------------------------------------------------- #

def test_saving_twice_keeps_the_first_version(plugin_root):
    """The copy that was replaced is still there, exactly as it was."""
    library.save_storyboard(_script("你好"), note="手工修改")
    library.save_storyboard(_script("改过的台词"), note="AI 修订")

    listing = versions.list_versions(NAME)
    assert listing["current"] == 2, listing
    assert [item["number"] for item in listing["items"]] == [2, 1], listing

    old = versions.read_version(NAME, 1)
    assert old["source_script"] == "甲：你好", old["source_script"]
    assert versions.read_version(NAME, 2)["source_script"] == "甲：改过的台词"

    # 现在的当前版就是引擎读的那份。
    assert library.get_storyboard(NAME)["json"]["source_script"] == "甲：改过的台词"


def test_authoring_is_bound_to_saved_version_and_restore(client):
    script = _script()
    speech = script["shots"][0]["events"][0]["id"]
    intent = dict(lines=[dict(id="l1", speaker="甲", text="？？？")],
                  directives=[dict(id="d1", kind="speech", evidence="按你好演",
                                   confirmation=dict(actor="甲", source="？？？", text="你好"))])
    intent["kept_reviews"] = [dict(event=1, location="第 1 幕第 1 条", note="确认原稿", key="abc", scope="def")]
    record = dict(intent=intent, slow_events=[speech],
                  camera=dict(checks=[dict(shot=1,note="轻声",fix="拉近")]))
    r = client.post("/api/scripts", json=dict(json=script,authoring=record))
    assert r.status_code == 200, r.get_json()
    first = r.get_json()["authoring"]
    assert first["intent"]["directives"] == intent["directives"]
    assert first["intent"]["kept_reviews"] == intent["kept_reviews"]
    assert first["slow_events"] == [speech] and first["camera"]["checks"][0]["fix"] == "拉近"
    assert "authoring" not in versions.read_version(NAME, 1)
    # Changing only the author's confirmation must still create a recoverable revision.
    record["intent"]["directives"][0]["evidence"] = "明确说你好"
    assert library.save_storyboard(script, authoring=record)["content_version"] == 2
    library.save_storyboard(_script("再见"))
    assert not library.get_storyboard(NAME)["authoring"]
    versions.restore_version(NAME,1)
    assert library.get_storyboard(NAME)["authoring"] == first
    with pytest.raises(ValueError, match="慢速"):
        library.save_storyboard(script, authoring={"slow_events":["missing"]})
    assert library.get_storyboard(NAME)["authoring"] == first


def test_the_note_says_how_the_version_came_about(plugin_root):
    library.save_storyboard(_script("你好"), note="手工修改")
    library.save_storyboard(_script("改过的台词"), note="AI 修订")
    notes = {item["number"]: item["note"]
             for item in versions.list_versions(NAME)["items"]}
    assert notes[2] == "AI 修订", notes


def test_saving_the_same_content_makes_no_version(plugin_root):
    """Saving the same thing again is not a new version."""
    library.save_storyboard(_script("你好"), note="手工修改")
    result = library.save_storyboard(_script("你好"), note="又存了一次")
    assert result["status"] == "unchanged", result
    assert result["content_version"] == 1, result
    assert len(versions.list_versions(NAME)["items"]) == 1


def test_restoring_an_old_version_makes_a_new_one(plugin_root):
    """Restoring does not move a pointer back: the old content is
    saved as a new version, so the history only grows."""
    library.save_storyboard(_script("你好"), note="手工修改")
    library.save_storyboard(_script("改过的台词"), note="AI 修订")

    result = versions.restore_version(NAME, 1)
    assert result["content_version"] == 3, result

    listing = versions.list_versions(NAME)
    assert listing["current"] == 3, listing
    assert [item["number"] for item in listing["items"]] == [3, 2, 1], listing
    assert library.get_storyboard(NAME)["json"]["source_script"] == "甲：你好"
    # 恢复出来的那一版，来历要写清楚。
    notes = {item["number"]: item["note"] for item in listing["items"]}
    assert notes[3] == "恢复自版本 1", notes


def test_an_archived_version_can_be_deleted(plugin_root):
    library.save_storyboard(_script("你好"), note="手工修改")
    library.save_storyboard(_script("改过的台词"), note="AI 修订")

    versions.delete_version(NAME, 1)
    listing = versions.list_versions(NAME)
    assert [item["number"] for item in listing["items"]] == [2], listing
    with pytest.raises(FileNotFoundError):
        versions.read_version(NAME, 1)


def test_the_current_version_cannot_be_deleted_that_way(plugin_root):
    """Deleting the current version would mean deleting the script."""
    library.save_storyboard(_script("你好"), note="手工修改")
    with pytest.raises(ValueError):
        versions.delete_version(NAME, 1)
    assert library.get_storyboard(NAME)["json"]["source_script"] == "甲：你好"


def test_a_script_that_was_never_edited_has_one_version(plugin_root):
    """An old script has no history: it is still one version - the one
    on disk."""
    library.save_storyboard(_script("你好"), note="手工修改")
    listing = versions.list_versions(NAME)
    assert listing["current"] == 1, listing
    assert len(listing["items"]) == 1, listing

    # 第一次保存（改了内容）之后，旧的那份成了版本 1，新的成了版本 2。
    library.save_storyboard(_script("改过的台词"), note="手工修改")
    listing = versions.list_versions(NAME)
    assert listing["current"] == 2, listing
    assert versions.read_version(NAME, 1)["source_script"] == "甲：你好"


def test_the_engine_is_not_disturbed_by_the_history(plugin_root):
    """The engine only ever reads storyboard.json. The versions live
    beside it, and it must not notice them - or trip over them."""
    from mie_craft.assets import script_asset

    library.save_storyboard(_script("你好"), note="手工修改")
    library.save_storyboard(_script("改过的台词"), note="AI 修订")

    listed = script_asset.list_storyboards(library.library_dir())
    assert NAME in listed["names"], listed
    assert listed["status"] == "ok", listed["status"]
    assert library.list_storyboards() == [NAME]
    assert library.get_storyboard(NAME)["json"]["source_script"] == "甲：改过的台词"


def test_a_board_the_contract_refuses_writes_no_version(plugin_root):
    """A rejected board must not leave a version behind."""
    broken = _script("你好")
    broken["shots"][0]["events"][0]["text"] = "别的"
    with pytest.raises(ValueError):
        library.save_storyboard(broken, note="手工修改")
    assert library.list_storyboards() == []
    assert not versions.versions_dir(NAME).exists()


def test_the_list_says_which_version_a_script_is_at(plugin_root):
    library.save_storyboard(_script("你好"), note="手工修改")
    library.save_storyboard(_script("改过的台词"), note="AI 修订")
    row = next(item for item in library.list_storyboards_meta()
               if item["name"] == NAME)
    assert row["content_version"] == 2, row


# --------------------------------------------------------------------------- #
# the routes
# --------------------------------------------------------------------------- #

def test_the_page_can_ask_for_the_versions(client):
    library.save_storyboard(_script("你好"), note="手工修改")
    library.save_storyboard(_script("改过的台词"), note="AI 修订")

    listing = client.get("/api/scripts/%s/versions" % NAME).get_json()
    assert listing["current"] == 2, listing
    assert [item["number"] for item in listing["items"]] == [2, 1], listing


def test_the_page_can_read_one_version(client):
    library.save_storyboard(_script("你好"), note="手工修改")
    library.save_storyboard(_script("改过的台词"), note="AI 修订")

    one = client.get("/api/scripts/%s/versions/1" % NAME).get_json()
    assert one["number"] == 1, one
    assert one["json"]["source_script"] == "甲：你好", one


def test_the_page_can_restore_and_delete_a_version(client):
    library.save_storyboard(_script("你好"), note="手工修改")
    library.save_storyboard(_script("改过的台词"), note="AI 修订")

    restored = client.post("/api/scripts/%s/versions/1/restore" % NAME).get_json()
    assert restored["content_version"] == 3, restored
    assert library.get_storyboard(NAME)["json"]["source_script"] == "甲：你好"

    deleted = client.delete("/api/scripts/%s/versions/2" % NAME).get_json()
    assert deleted["ok"] is True, deleted
    listing = client.get("/api/scripts/%s/versions" % NAME).get_json()
    assert [item["number"] for item in listing["items"]] == [3, 1], listing


def test_the_page_refuses_to_delete_the_current_version(client):
    library.save_storyboard(_script("你好"), note="手工修改")
    response = client.delete("/api/scripts/%s/versions/1" % NAME)
    assert response.status_code == 404, response.get_json()
    assert "等于删掉这份剧本" in response.get_json()["error"]


BASE = "/api/scripts/" + NAME


def _guards():
    board = library.get_storyboard(NAME)
    return dict(expected_revision=board["revision"], expected_current=board["content_version"])


def test_switch_and_remove_without_recycling_content_numbers(client):
    first = library.save_storyboard(_script(), authoring={"slow_events": ["event_001"]})
    library.save_storyboard(_script("再见"))
    library.save_storyboard(_script("错误版"))
    result = client.post(BASE + "/versions/1/activate", json=_guards())
    assert result.status_code == 200
    assert result.get_json() == dict(ok=True, current=1, content_version=1, next=4,
                                     revision=first["revision"])
    assert library.get_storyboard(NAME)["authoring"] == first["authoring"]
    assert versions.count_versions(NAME) == 3
    # Deleting the highest archived number must reserve it permanently.
    assert client.delete(BASE + "/versions/3", query_string=_guards()).get_json()["next"] == 4
    assert client.get(BASE + "/versions").get_json()["next"] == 4
    assert not versions.version_path(NAME, 3).exists()
    assert library.save_storyboard(_script("新稿"))["content_version"] == 4
    result = client.delete(BASE + "/versions/4", json=_guards()).get_json()
    assert result["current"] == 2 and result["next"] == 5
    assert library.get_storyboard(NAME)["json"]["source_script"] == "甲：再见"
    assert library.save_storyboard(_script("又改"))["content_version"] == 5


def test_revision_and_current_protect_identical_scripts_with_distinct_authoring(client):
    library.save_storyboard(_script())
    stale = _guards()
    library.save_storyboard(_script(), authoring={"slow_events": ["event_001"]})
    assert stale["expected_revision"] == _guards()["expected_revision"]
    for bad in (stale, dict(_guards(), expected_revision="old")):
        assert client.delete(BASE + "/versions/1", query_string=bad).status_code == 409
        assert client.delete(BASE + "/versions/2", json=bad).status_code == 409
        assert client.post(BASE + "/versions/1/activate", json=bad).status_code == 409
        assert client.post(BASE + "/delete", json=bad).status_code == 409
        assert client.post("/api/scripts", json=dict(bad, json=_script("误保存"))).status_code == 409
    assert client.delete(BASE + "/versions/2").status_code != 200
    assert client.post(BASE + "/versions/1/activate", json={}).status_code == 400
    assert versions.count_versions(NAME) == 2
    assert client.delete(BASE + "/versions/2", json=_guards()).get_json()["current"] == 1
    assert library.get_storyboard(NAME)["authoring"] == {}
    assert client.delete(BASE + "/versions/1", json=_guards()).status_code == 400
    assert versions.content_version(NAME) == 1


def test_corrupt_alternatives_are_skipped_but_never_delete_last_valid_copy(client):
    for text in ("原稿", "改稿", "错误版"):
        library.save_storyboard(_script(text))
    data = _guards()
    versions.version_path(NAME, 2).write_text("{}", encoding="utf8")
    assert client.post(BASE + "/versions/2/activate", json=data).status_code == 400
    assert client.delete(BASE + "/versions/3", json=data).get_json()["current"] == 1
    assert client.delete(BASE + "/versions/1", json=_guards()).status_code == 400
    assert versions.read_version(NAME, 1)["source_script"] == "甲：原稿"
    assert versions.content_version(NAME) == 1


def test_bad_index_does_not_hide_other_scripts_or_get_replaced(client):
    library.save_storyboard(_script())
    library.save_storyboard(dict(_script(), name="正常剧本"))
    versions.index_path(NAME).write_text("{", encoding="utf8")
    rows = {row["name"]: row for row in client.get("/api/scripts").get_json()["items"]}
    assert rows[NAME]["error"] and rows["正常剧本"]["content_version"] == 1
    with pytest.raises(ValueError, match="版本记录"):
        library.save_storyboard(_script("误覆盖"))
    assert versions.index_path(NAME).read_text(encoding="utf8") == "{"


@pytest.mark.parametrize("delete", [False, True])
def test_interrupted_switch_recovers_exact_target_and_retains_legacy_snapshot(client, monkeypatch, delete):
    # An imported V2 script with a redundant empty scene is normalized by Craft.
    raw = dict(_script(), scene="")
    versions._write_json(versions.live_path(NAME), raw)
    library.save_storyboard(_script("改稿"))
    library.save_storyboard(_script("定稿"))
    if delete:
        versions.activate_version(NAME, 2, **_guards())
        versions.delete_version(NAME, 3, **_guards())
    write = versions._write_json

    def fail_index(path, payload):
        if path == versions.index_path(NAME):
            raise OSError("index interrupted")
        write(path, payload)

    with monkeypatch.context() as m:
        m.setattr(versions, "_write_json", fail_index)
        with pytest.raises(OSError, match="interrupted"):
            if delete:
                versions.delete_version(NAME, 2, **_guards())
            else:
                versions.activate_version(NAME, 1, **_guards())
    assert versions.version_path(NAME, 2).exists()
    assert versions.list_versions(NAME)["current"] == 1
    assert versions.version_path(NAME, 2).exists() is not delete
    assert versions.read_version(NAME, 1) == raw
    assert library.get_storyboard(NAME)["json"]["source_script"] == "甲：你好"
    assert "live_hash" not in versions.read_index(NAME)
    assert "delete_snapshot" not in versions.read_index(NAME)
    assert library.save_storyboard(_script("新稿"))["content_version"] == 4
    assert versions.restore_version(NAME, 1)["content_version"] == 5


def test_saving_through_the_page_records_the_version(client):
    first = client.post("/api/scripts",
                        json={"json": json.dumps(_script("你好")),
                              "note": "手工修改"}).get_json()
    assert first["content_version"] == 1, first
    second = client.post("/api/scripts",
                         json={"json": json.dumps(_script("改过的台词")),
                               "note": "AI 修订"}).get_json()
    assert second["content_version"] == 2, second
    assert second["status"] == "overwritten", second
