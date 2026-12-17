"""Workbench routes for importing and confirming per-shot image inputs."""
from flask import Blueprint, jsonify, request, send_file

from webapp.services import library, shot_visuals

blueprint = Blueprint("shot_visuals", __name__)


@blueprint.post("/api/shot-visuals/images")
def import_image():
    uploaded = request.files.get("image")
    if uploaded is None:
        return jsonify(error="请选择分镜图片"), 400
    try:
        return jsonify(ref=shot_visuals.import_image(uploaded.stream))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except OSError:
        return jsonify(error="无法保存分镜图，请检查 ComfyUI 输入目录"), 500


@blueprint.get("/api/shot-visuals/images/<filename>")
def preview_image(filename):
    try:
        path = shot_visuals.image_path(f"{shot_visuals.IMAGE_FOLDER}/{filename}")
    except ValueError:
        return jsonify(error="无效图片"), 404
    if not path.is_file():
        return jsonify(error="分镜图已丢失"), 404
    return send_file(path, mimetype="image/png", conditional=True)


@blueprint.route("/api/scripts/<name>/shot-visuals", methods=["GET", "POST"])
def shot_sheet(name):
    try:
        board = library.get_storyboard(name)["json"]
    except (FileNotFoundError, ValueError) as exc:
        return jsonify(error=str(exc)), 404
    if request.method == "GET":
        return jsonify(shot_visuals.sheet(board, script_name=name))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="需要 JSON 对象"), 400
    try:
        return jsonify(shot_visuals.confirm(board, data, script_name=name))
    except shot_visuals.SheetConflict as exc:
        return jsonify(error=str(exc)), 409
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
