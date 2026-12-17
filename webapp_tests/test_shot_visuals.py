import io

from PIL import Image
import pytest

from webapp import config
from webapp.services import library, shot_visuals


@pytest.fixture
def board_api(client, monkeypatch, tmp_path):
    board = {"name": "test", "shots": [{"id": "first"}, {"id": "second"}]}
    monkeypatch.setattr(config, "COMFYUI_ROOT", tmp_path / "comfy")
    monkeypatch.setattr(library, "get_storyboard", lambda _: {"json": board})
    return client, board


def upload(client, color="blue"):
    content = io.BytesIO()
    Image.new("RGB", (24, 32), color).save(content, "JPEG")
    content.seek(0)
    response = client.post("/api/shot-visuals/images",
                           data={"image": (content, "user supplied name.jpg")})
    assert response.status_code == 200
    return response.get_json()["ref"]


def test_choices_survive_reload_and_can_be_cleared(board_api):
    client, _ = board_api
    url = "/api/scripts/test/shot-visuals"
    original = client.get(url).get_json()
    picture, ending = upload(client), upload(client, "red")
    assert upload(client) == picture
    assert shot_visuals.image_path(picture).is_file()
    response = client.get("/api/shot-visuals/images/" + picture.split("/")[-1])
    assert response.mimetype == "image/png"
    assert Image.open(io.BytesIO(response.data)).size == (24, 32)
    bindings = {"first": {"composition": picture, "first_frame": picture, "last_frame": ending},
                "second": {"last_frame": ending}}
    assert client.post(url, json=dict(original, shot_visuals=bindings)).status_code == 200
    saved = client.get("/api/scripts/test?production=1").get_json()["visual_sheet"]
    assert saved["shot_visuals"] == bindings
    # Identical JSON may be reused by a second production under another name.
    assert client.get("/api/scripts/another/shot-visuals").get_json()["shot_visuals"] == {}
    assert client.post(url, json=dict(original, shot_visuals={})).status_code == 409
    assert client.post(url, json=dict(saved, shot_visuals={})).get_json()["shot_visuals"] == {}


def test_other_script_version_does_not_pick_up_approved_images(board_api):
    client, board = board_api
    url = "/api/scripts/test/shot-visuals"
    data = client.get(url).get_json()
    data["shot_visuals"] = {"first": {"first_frame": upload(client)}}
    assert client.post(url, json=data).status_code == 200
    board["setting"] = "new location"
    assert client.get(url).get_json()["shot_visuals"] == {}
    assert client.post(url, json=data).status_code == 409


def test_rejects_invalid_images_purposes_and_ids(board_api):
    client, _ = board_api
    url = "/api/scripts/test/shot-visuals"
    data = client.get(url).get_json()
    ref = upload(client)
    assert client.post("/api/shot-visuals/images",
                       data={"image": (io.BytesIO(b"invalid"), "bad.png")}).status_code == 400
    for bad in ({"gone": {"composition": ref}}, {"first": {"wrong": ref}},
                {"first": {"last_frame": "../file.png"}},
                {"first": {"first_frame": "mie_shot_visuals/" + "0" * 64 + ".png"}}):
        assert client.post(url, json=dict(data, shot_visuals=bad)).status_code == 400
    assert client.get(url).get_json()["shot_visuals"] == {}
