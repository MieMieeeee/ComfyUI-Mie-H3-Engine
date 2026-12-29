"""The ComfyUI-Mie web front end.

Four pages, one per thing the short-drama pipeline needs:

  /llm      the LLM platforms and models
  /assets   the character and scene assets
  /scripts  the script assets
  /video    the render

Everything the pages show comes from the same packages the ComfyUI nodes
use (``mie_craft`` for the assets and the script contract, ``mie_llm``
for the platforms), so the web app and the plugin cannot disagree about
what an asset is or what a valid script is.
"""

from __future__ import annotations

import json
import os
import pathlib
import queue
import subprocess

from flask import (Flask, Response, abort, jsonify, render_template, request,
                   send_from_directory)

from webapp import config
from webapp.services import (autodraft, comfy, history, intake, library, llm,
                             models, progress, review, riskfix, runname,
                             runner, story_replay, story_trace, theme, versions)


def _app_version() -> str:
    """The commit this code was started from.

    A long-lived workbench process can outlive the files it serves: the
    operator swaps the checkout, the browser fetches the NEW static
    files, but the OLD process still answers with OLD routes and OLD
    templates (F01). The version is computed once at startup and shown
    by the health check, stamped on every static URL and printed by the
    startup self-check, so a mixed instance can be TOLD apart instead
    of guessed at.
    """
    try:
        out = subprocess.run(
            ["git", "-C", str(config.REPO_ROOT),
             "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    return "dev"


#: This process's version - fixed at import, like the routes it serves.
APP_VERSION = _app_version()


def script_dependency_error():
    try:
        from mie_craft.script import contract, beats
        required = {"character_refs_v1", "scene_shift_v1", "net_v1"}
        missing = required.difference(getattr(contract, "SCRIPT_CAPABILITIES", ()))
        for module, names in ((contract, ("speech_cues", "visual_cue", "tag_cast", "character_refs")),
                              (beats, ("groups", "validate"))):
            missing.update(n for n in names if not callable(getattr(module, n, None)))
        if not missing:
            return ""
        detail = ", ".join(sorted(missing))
    except ImportError as exc:
        detail = str(exc)
    return f"当前 Python 环境的 Mie-Craft 与 H3 Engine 不兼容，缺少 {detail}。请同步更新两个组件，并重启 ComfyUI 和工作台。"


def create_app() -> Flask:
    from webapp.shot_visual_routes import blueprint as shot_visual_routes
    from webapp.application_routes import blueprint as application_routes

    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.register_blueprint(shot_visual_routes)
    app.register_blueprint(application_routes)
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024  # 64 MB uploads
    from webapp.services.visual_options import LOOKS, SIZES
    app.jinja_env.globals.update(visual_styles=LOOKS, video_sizes=SIZES)
    app.jinja_env.globals["app_version"] = APP_VERSION
    app.jinja_env.globals["story_replay_enabled"] = story_replay.enabled
    dependency_error = script_dependency_error()
    app.jinja_env.globals["script_dependency_error"] = dependency_error

    @app.before_request
    def check_script_contract():
        if dependency_error and request.method == "POST" and (
                request.path in {"/api/scripts/auto", "/api/scripts/chat", "/api/scripts/review"}
                or request.path.startswith("/api/script-applications/")):
            return jsonify(error=dependency_error), 503
    config.ensure_dirs()

    # The library resolves its root from this variable. It is read at call
    # time by mie_craft, but setting it here also keeps anything that
    # reads it at import time pointed at the right pack.
    os.environ.setdefault("MIE_PLUGIN_ROOT", str(config.PLUGIN_ROOT))

    # ------------------------------------------------------------------ #
    # pages
    # ------------------------------------------------------------------ #

    def page_context(**extra):
        theme_id = theme.load_saved_theme()
        context = {
            "theme_id": theme_id,
            "theme_css_content": theme.apply_theme(theme_id),
            "page_bg_color": theme.PAGE_BG_COLOR,
            "themes": theme.list_themes(),
        }
        context.update(extra)
        return context

    @app.route("/")
    def index():
        return render_template("scripts.html", **page_context(active="scripts"))

    @app.route("/workflows")
    def workflow_page():
        return render_template("workflows.html", **page_context(active="workflows"))

    @app.route("/llm")
    def llm_page():
        return render_template("llm.html", **page_context(active="llm"))

    @app.route("/assets")
    def assets_page():
        return render_template("assets.html", **page_context(active="assets"))

    @app.route("/scripts")
    def scripts_page():
        return render_template("scripts.html", **page_context(active="scripts"))

    @app.route("/apply")
    def application_page():
        return render_template("apply.html", **page_context(active="apply"))

    @app.route("/video")
    def video_page():
        return render_template("video.html", **page_context(active="video"))

    @app.route("/history")
    def history_page():
        """The task history: what was made, what is still running, what
        the author wants to keep."""
        return render_template("history.html", **page_context(active="history"))

    # ------------------------------------------------------------------ #
    # theme and status
    # ------------------------------------------------------------------ #

    @app.route("/api/themes")
    def api_themes():
        return jsonify(theme.list_themes())

    @app.route("/api/theme", methods=["POST"])
    def api_set_theme():
        data = request.get_json(silent=True) or {}
        theme_id = theme.save_theme(str(data.get("theme") or ""))
        return jsonify({"theme": theme_id})

    @app.route("/api/comfy_status")
    def api_comfy_status():
        return jsonify(comfy.status())

    @app.route("/api/health")
    def api_health():
        """Who am I? The engine's node asks this to find out whether the
        web app is already up before it starts one - and the operator
        asks it whether the process matches the files on disk."""
        return jsonify({
            "status": "ok",
            "app": "comfyui-mie-web",
            "script_dependency_error": dependency_error,
            "version": APP_VERSION,
            "plugin_root": str(config.PLUGIN_ROOT),
            "settings_file": str(config.SETTINGS_FILE),
            "pid": os.getpid(),
            "idle": not runner.render_busy(),
        })

    # ------------------------------------------------------------------ #
    # LLM platforms
    # ------------------------------------------------------------------ #

    @app.route("/api/llm/platforms")
    def api_llm_platforms():
        return jsonify({
            "platforms": llm.list_platforms(),
            "current": llm.current_platform(),
            "keys_file": str(config.LLM_KEYS_FILE),
        })

    @app.route("/api/llm/key", methods=["POST"])
    def api_llm_key():
        data = request.get_json(silent=True) or {}
        return jsonify(llm.set_key(str(data.get("key") or ""),
                                   str(data.get("token") or "")))

    @app.route("/api/llm/model", methods=["POST"])
    def api_llm_model():
        data = request.get_json(silent=True) or {}
        return jsonify(llm.set_model(str(data.get("key") or ""),
                                     str(data.get("model") or "")))

    @app.route("/api/llm/current", methods=["POST"])
    def api_llm_current():
        data = request.get_json(silent=True) or {}
        return jsonify(llm.set_current(str(data.get("key") or "")))

    @app.route("/api/llm/host", methods=["POST"])
    def api_llm_host():
        data = request.get_json(silent=True) or {}
        return jsonify(llm.set_host(str(data.get("key") or ""),
                                    str(data.get("host") or "")))

    @app.route("/api/llm/test", methods=["POST"])
    def api_llm_test():
        data = request.get_json(silent=True) or {}
        return jsonify(llm.test_connection(
            str(data.get("key") or ""), str(data.get("model") or ""),
            str(data.get("prompt") or "")))

    # ------------------------------------------------------------------ #
    # assets
    # ------------------------------------------------------------------ #

    @app.route("/api/assets")
    def api_assets():
        return jsonify(library.list_assets())

    @app.route("/api/assets/<kind>/<name>")
    def api_asset(kind, name):
        try:
            if kind == "character":
                return jsonify(library.get_character(name))
            if kind == "scene":
                return jsonify(library.get_scene(name))
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 404
        abort(404)

    @app.route("/api/assets/<kind>", methods=["POST"])
    def api_save_asset(kind):
        # An upload is multipart, so the text fields arrive in
        # request.form - NOT in get_json(), which is empty for anything
        # that is not application/json. Both are accepted so the endpoint
        # works with a file and without one.
        data = request.get_json(silent=True) or {}
        form = request.form
        name = str(data.get("name") or form.get("name") or "")
        # A field the caller did not send is None, and None means "keep
        # what is on disk". An empty string is a real value: the caller
        # said so.
        description = _field(data, form, "description")
        voice = _field(data, form, "voice")
        image_raw = _uploaded("image")
        audio_raw = _uploaded("audio")
        # F06: the new-and-save flows mean CREATE. 'create' refuses a
        # same-named asset atomically (server-side, not a page-side
        # check that can race); the default stays the old upsert for
        # the edit flows.
        on_exists = str(form.get("on_exists") or data.get("on_exists")
                        or "upsert")
        expected_hash = form.get("expected_hash")
        if expected_hash is None:
            expected_hash = data.get("expected_hash")
        if expected_hash == "":
            expected_hash = None
        try:
            if kind == "character":
                result = library.save_character(
                    name, description, voice,
                    identity_en=_field(data, form, "identity_en"),
                    image_raw=image_raw, audio_raw=audio_raw,
                    confirm_description=form.get("confirm_description")=="yes" or data.get("confirm_description") is True,
                    confirm_voice=form.get("confirm_voice")=="yes" or data.get("confirm_voice") is True,
                    voice_inferred=form.get("voice_inferred")=="yes" or data.get("voice_inferred") is True,
                    on_exists=on_exists, expected_hash=expected_hash)
            elif kind == "scene":
                ambience = _field(data, form, "ambience")
                result = library.save_scene(
                    name, description, ambience=ambience,
                    image_raw=image_raw, on_exists=on_exists,
                    environment_en=_field(data, form, "environment_en"),
                    confirm_description=form.get("confirm_description")=="yes" or data.get("confirm_description") is True,
                    expected_hash=expected_hash)
            else:
                abort(404)
        except library.AssetConflictError as exc:
            return jsonify({
                "error": str(exc),
                "code": "conflict",
                "kind": exc.kind,
                "name": exc.name,
                "current_hash": exc.current_hash,
            }), 409
        except library.AssetExistsError as exc:
            existing = dict(exc.detail or {})
            existing.pop("images", None)
            existing.pop("audios", None)
            return jsonify({"error": str(exc), "code": "exists",
                            "kind": exc.kind, "name": exc.name,
                            "existing": existing}), 409
        except (ValueError, FileNotFoundError) as exc:
            return jsonify({"error": str(exc)}), 400
        result.pop("png_bytes_list", None)
        result.pop("audio_bytes_list", None)
        return jsonify(result)

    @app.route("/api/assets/<kind>/<name>/delete", methods=["POST"])
    def api_delete_asset(kind, name):
        try:
            if kind == "character":
                return jsonify(library.delete_character(name))
            if kind == "scene":
                return jsonify(library.delete_scene(name))
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 404
        abort(404)

    # ------------------------------------------------------------------ #
    # auto drafts (the web's version of the auto save / generator nodes)
    # ------------------------------------------------------------------ #

    @app.route("/api/assets/auto", methods=["POST"])
    def api_autodraft_asset():
        """Draft the EMPTY text fields of one character/scene asset.

        Nothing is written here: the draft lands in the edit form and the
        author saves it through the normal endpoint.
        """
        data = request.get_json(silent=True) or {}
        try:
            return jsonify(autodraft.asset_fields(
                str(data.get("kind") or ""),
                str(data.get("name") or ""),
                hint=str(data.get("hint") or ""),
                current=data.get("current") or {},
                image_data_url=str(data.get("image") or "") or None))
        except (ValueError, FileNotFoundError) as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:  # noqa: BLE001 - the provider's error is the answer
            return jsonify({"error": "%s: %s" % (type(exc).__name__, exc)}), 400

    # ------------------------------------------------------------------ #
    # scripts
    # ------------------------------------------------------------------ #

    @app.route("/api/scripts")
    def api_scripts():
        # ``items`` is additive metadata for the list view; ``names`` stays
        # the canonical field the video page and older clients read.
        counts = runner.script_job_counts()
        return jsonify({
            "names": library.list_storyboards(),
            "items": [dict(item, job_count=counts[item["name"]])
                      for item in library.list_storyboards_meta()],
        })

    @app.route("/api/scripts/<name>")
    def api_script(name):
        try:
            board = library.get_storyboard(name)
            if request.args.get("production") == "1":
                from webapp.services import shot_visuals
                board["visual_sheet"] = shot_visuals.sheet(board["json"], script_name=name)
            return jsonify(board)
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 404

    @app.route("/api/scripts", methods=["POST"])
    def api_save_script():
        data = request.get_json(silent=True) or {}
        payload = data.get("json")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError as exc:
                return jsonify({"error": "the JSON does not parse: %s" % exc}), 400
        if not isinstance(payload, dict):
            return jsonify({"error": "剧本 JSON 必须是对象"}), 400
        try:
            return jsonify(library.save_storyboard(
                payload, note=str(data.get("note") or ""),
                create_only=data.get("on_exists") == "create",
                authoring=data.get("authoring"),
                copy_from=data.get("copy_from"),
                expected_current=data.get("expected_current"),
                expected_revision=data.get("expected_revision")))
        except versions.RevisionConflict as exc:
            return jsonify({"error": str(exc), "code": "conflict"}), 409
        except versions.StoryboardExistsError as exc:
            return jsonify({"code": "exists", "error": str(exc),
                            "revision": library.get_storyboard(payload["name"])["revision"]}), 409
        except (ValueError, FileNotFoundError) as exc:
            return jsonify({"error": str(exc)}), 400

    # ------------------------------------------------------------------ #
    # the versions of one script
    # ------------------------------------------------------------------ #

    @app.route("/api/scripts/<name>/versions")
    def api_script_versions(name):
        """Every version of one script, newest first.

        The current one is the copy the engine renders; the others are
        what it was before, kept exactly as it was.
        """
        try:
            return jsonify(versions.list_versions(name))
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 404

    @app.route("/api/scripts/<name>/versions/<int:number>")
    def api_script_version(name, number):
        """One version's script, to look at or to build on."""
        try:
            board = versions.read_version(name, number)
            return jsonify(number=number, json=board, authoring=versions.authoring_for(name,board,number))
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 404

    @app.route("/api/scripts/<name>/versions/<int:number>/restore", methods=["POST"])
    def api_restore_script_version(name, number):
        """Make an old version the current one.

        Not by moving a pointer back: the old content is saved as a new
        version, so the history only grows and nothing is lost.
        """
        try:
            body = request.get_json(silent=True) or {}
            return jsonify(versions.restore_version(name, number, body.get("expected_revision"),
                                                    body.get("expected_current")))
        except versions.RevisionConflict as exc:
            return jsonify({"error": str(exc)}), 409
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 404

    @app.route("/api/scripts/<name>/versions/<int:number>/activate", methods=["POST"])
    @app.route("/api/scripts/<name>/versions/<int:number>", methods=["DELETE"])
    def api_change_script_version(name, number):
        """Select an existing snapshot or remove one without renumbering history."""
        body = request.get_json(silent=True) if request.is_json else {}
        if not isinstance(body, dict):
            return jsonify(error="请核对剧本版本。"), 400
        revision = body.get("expected_revision", request.args.get("expected_revision"))
        current = body.get("expected_current", request.args.get("expected_current"))
        change = versions.delete_version if request.method == "DELETE" else versions.activate_version
        try:
            if isinstance(current, str) and current.isdecimal():
                current = int(current)
            return jsonify(change(name, number, revision, current))
        except versions.RevisionConflict as exc:
            return jsonify(error=str(exc), code="conflict"), 409
        except FileNotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        except ValueError as exc:
            # Older clients could only delete archived versions.
            legacy_delete = request.method == "DELETE" and revision is None and current is None
            return jsonify(error=str(exc)), 404 if legacy_delete else 400

    @app.route("/api/scripts/validate", methods=["POST"])
    def api_validate_script():
        data = request.get_json(silent=True) or {}
        payload = data.get("json")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError as exc:
                return jsonify({"ok": False, "errors": [str(exc)], "warnings": []})
        slow = data.get("slow_events", [])
        if not isinstance(slow, list) or not all(isinstance(k,str) for k in slow):
            return jsonify(error="请核对发言条目。"), 400
        return jsonify(library.validate_storyboard(payload, slow_events=set(slow)))

    @app.route("/api/scripts/<name>/delete", methods=["POST"])
    def api_delete_script(name):
        body = request.get_json(silent=True) if request.is_json else {}
        if not isinstance(body, dict):
            return jsonify(error="请核对剧本版本。"), 400
        try:
            return jsonify(library.delete_storyboard(name, body.get("expected_revision"),
                                                     body.get("expected_current")))
        except versions.RevisionConflict as exc:
            return jsonify(error=str(exc), code="conflict"), 409
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 404

    @app.route("/api/scripts/<name>/confirm_execution", methods=["POST"])
    def api_confirm_execution(name):
        """Record that the English execution mirror matches the source.

        The mirror is written by hand, so nothing kept it in step with
        the Chinese source; this is the page's way of saying "I have
        looked at it, it is what I want".
        """
        body = request.get_json(silent=True) or {}
        with versions._save_lock:
            try:
                script = library.get_storyboard(name)
            except (FileNotFoundError, ValueError) as exc:
                return jsonify({"error": str(exc)}), 404
            if body.get("expected_revision") != script["revision"]:
                return jsonify({"error": "剧本版本已变化，请重新打开并核对英文描述。"}), 409
            return jsonify(library.confirm_execution(name, script["json"]))

    @app.route("/api/scripts/risk/plan", methods=["POST"])
    def api_risk_plan():
        """What to do about one render risk.

        Some risks are arithmetic and the app works them out itself -
        a shot that is too short for its lines is made longer, with the
        contract's own numbers. The rest need a decision, and the app
        hands the model the diagnosis together with the way to fix it.

        Nothing is changed here: this is the answer, not the action.
        """
        data = request.get_json(silent=True) or {}
        payload = data.get("json")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError as exc:
                return jsonify({"error": "剧本 JSON 解析不了：%s" % exc}), 400
        if not isinstance(payload, dict):
            return jsonify({"error": "没有剧本可改。"}), 400
        warnings = data.get("warnings")
        if warnings is None:
            warning = str(data.get("warning") or "")
            warnings = [warning] if warning else []
        if not warnings:
            return jsonify({"error": "没有说清是哪一条风险。"}), 400
        try:
            result = riskfix.plan_all(payload, warnings)
            if len(warnings) == 1:
                # 一条风险一个答案：页面上那一行问的就是这一条。
                result.update(riskfix.plan(payload, warnings[0]))
            return jsonify(result)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/scripts/risk/fix", methods=["POST"])
    def api_risk_fix():
        """Act on render risks - all of them, or the one that was named.

        The order is the whole point: the arithmetic first, so the
        model is handed a board that already fits, and the arithmetic
        once more afterwards, because the model rewrote the words and
        the budget has to be measured on what it wrote.

        Nothing is written to the library here. The result comes back
        as a draft and lands in the editor; the author looks at it and
        saves it like any other change.
        """
        data = request.get_json(silent=True) or {}
        payload = data.get("json")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError as exc:
                return jsonify({"error": "剧本 JSON 解析不了：%s" % exc}), 400
        if not isinstance(payload, dict):
            return jsonify({"error": "没有剧本可改。"}), 400
        warnings = data.get("warnings")
        if warnings is None:
            warning = str(data.get("warning") or "")
            warnings = [warning] if warning else []
        warnings = [str(w) for w in warnings if str(w).strip()]
        if not warnings:
            return jsonify({"error": "没有说清是哪一条风险。"}), 400

        def revise(request_text, board):
            """Hand the diagnosis to the model, on the board that fits."""
            drafted = autodraft.storyboard(
                "revise", request_text,
                base_asset=board,
                name=str(board.get("name") or "新剧本"),
                language=str(board.get("language") or "zh"),
                target_duration_seconds=float(
                    board.get("target_duration_seconds") or 20),
                audio_mode=str(board.get("audio_mode") or "generated"),
                critic="on")
            return drafted["json"]

        try:
            return jsonify(riskfix.fix_all(payload, warnings, revise=revise))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/scripts/<name>/execution/draft", methods=["POST"])
    def api_execution_draft(name):
        """Rewrite ONLY the English execution mirror, from the source.

        The author asks for this explicitly: the mirror is their text,
        and it is never replaced behind their back. The reply carries
        the new mirror and a field-by-field diff, so the page can show
        what would change before anything is replaced.

        Nothing is written here. The draft lands in the workbench
        editor, and it is saved like any other edit.
        """
        data = request.get_json(silent=True) or {}
        payload = data.get("json")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError as exc:
                return jsonify({"error": "剧本 JSON 解析不了：%s" % exc}), 400
        try:
            if not isinstance(payload, dict):
                script = library.get_storyboard(name)["json"]
            else:
                script = payload
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 404
        try:
            return jsonify(autodraft.execution_mirror(script))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:  # noqa: BLE001 - the provider's error is the answer
            return jsonify({"error": "%s: %s" % (type(exc).__name__, exc)}), 400

    @app.route("/api/scripts/<name>/plan", methods=["POST"])
    def api_script_plan(name):
        data = request.get_json(silent=True) or {}
        role_assets = {str(k): str(v) for k, v in (data.get("role_assets") or {}).items()}
        settings = data.get("settings")
        if not isinstance(settings, dict):
            settings = {}
        try:
            return jsonify(runner.plan_preview(
                name, role_assets,
                scene_asset=str(data.get("scene_asset") or ""),
                render_settings=settings,
                **{k: data[k] for k in ("shot_visuals", "shot_visuals_board_hash") if k in data},
                **({"preflight": True} if data.get("preflight") is True else {})))
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/scripts/intake", methods=["POST"])
    def api_intake():
        """Read the materials the author brought - text, picture or both.

        The first step of the intake plan: understand before generating.
        This route never writes anything; the reading (what is visible,
        what the model guesses, where picture and text contradict) comes
        back as draft data the page lets the author confirm or edit.

        Every answer carries the request_id and revision back, so a late
        answer that belongs to an older revision of the page's materials
        can be told apart and dropped by the caller.
        """
        raw_body = request.get_data(cache=True)
        if len(raw_body) > intake.MAX_BODY_BYTES:
            return jsonify({"code": "too_large",
                            "error": "请求体超过 %d MB 上限" %
                                     (intake.MAX_BODY_BYTES // (1024 * 1024)),
                            "request_id": "", "revision": None}), 413
        data = request.get_json(silent=True) or {}
        request_id = str(data.get("request_id") or "")
        revision = data.get("revision")
        if not request_id or type(revision) is not int or revision < 0:
            return jsonify({"code": "bad_request",
                            "error": "request_id 和 revision（非负整数）都要带，"
                                     "用于丢掉迟到的响应",
                            "request_id": request_id, "revision": revision}), 400
        action = str(data.get("action") or "")
        if action not in ("read", "events"):
            return jsonify({"code": "bad_request",
                            "error": "action 只能是 read 或 events（收到 %r）" % action,
                            "request_id": request_id,
                            "revision": revision}), 400
        try:
            if action == "read":
                result = intake.read_materials(
                    str(data.get("text") or ""),
                    (data.get("image") or "") or None,
                    str(data.get("manual_caption") or ""))
            else:
                result = {"code": "ok",
                          "events": intake.structure_events(
                              str(data.get("text") or ""),
                              data.get("reading") or None)}
        except intake.IntakeError as exc:
            return jsonify({"code": exc.code, "error": str(exc),
                            "request_id": request_id,
                            "revision": revision}), exc.status
        except Exception as exc:  # noqa: BLE001 - the provider's error is the answer
            return jsonify({"code": "provider",
                            "error": "%s: %s" % (type(exc).__name__, exc),
                            "request_id": request_id,
                            "revision": revision}), 400
        return jsonify(dict(result, request_id=request_id, revision=revision))

    @app.route("/api/scripts/intake/validate", methods=["POST"])
    def api_intake_validate():
        """The deterministic checks on a confirmed event list - no model.

        The serialization into the shared parser's formats, the contract
        probe the generator itself uses, and the duration arithmetic
        that holds for every possible grouping: anything provably wrong
        comes back field by field (which event, which line) BEFORE a
        long generation is paid for. Nothing is written.
        """
        data = request.get_json(silent=True) or {}
        request_id = str(data.get("request_id") or "")
        revision = data.get("revision")
        if not request_id or type(revision) is not int or revision < 0:
            return jsonify({"code": "bad_request",
                            "error": "request_id 和 revision（非负整数）都要带",
                            "request_id": request_id,
                            "revision": revision}), 400
        roles = data.get("roles")
        events = data.get("events")
        if not isinstance(roles, list) or not isinstance(events, list):
            return jsonify({"code": "bad_request",
                            "error": "roles 和 events 要是数组",
                            "request_id": request_id,
                            "revision": revision}), 400
        try:
            result = intake.validate_submission(
                roles, events,
                name=str(data.get("name") or "新剧本"),
                language=str(data.get("language") or "zh"),
                shot_count=data.get("shot_count") or 0,
                target_duration_seconds=float(
                    data.get("target_duration_seconds") or 20),
                audio_mode=str(data.get("audio_mode") or "generated"),
                camera=data.get("camera") or {},
                look=str(data.get("look") or ""),
                setting=str(data.get("setting") or ""),
                scene=str(data.get("scene") or ""),
                constraints=str(data.get("constraints") or ""),
                light=str(data.get("light") or "follow_image"),
                light_text=str(data.get("light_text") or ""))
        except Exception as exc:  # noqa: BLE001 - a bug is a 500, not a lie
            raise
        return jsonify({"code": "ok", "validation": result,
                        "request_id": request_id, "revision": revision})

    @app.post("/api/scripts/story-action")
    def api_story_action():
        if not request.content_length or request.content_length > 512:
            return "", 400
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not story_trace.valid(data.get("replay_id")):
            return "", 400
        return ("", 204) if story_replay.interaction(data["replay_id"], data) else ("", 400)

    @app.get("/api/scripts/progress/<token>")
    def api_script_progress(token):
        response = jsonify(story_trace.progress(token))
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/api/scripts/chat", methods=["POST"])
    @story_trace.track
    def api_script_chat():
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"error": "请求必须是 JSON 对象。"}), 400
        try:
            if data.get("mode") == "synopsis" and data.get("phase") == "understand":
                from webapp.services.story_outline import understand
                return jsonify(understand(intake._connector(), data.get("messages"), data.get("image")))
            if data.get("mode") == "read_material":
                from webapp.services.story_outline import read_material
                return jsonify(image_text=read_material(intake._connector(), data.get("image")))
            if data.get("mode") == "role_names":
                return jsonify({"reply": intake.named_synopsis(data.get("synopsis"))})
            result = intake.storyboard_chat(data.get("messages"), data.get("image"), data.get("board_context"),
                                            synopsis=data.get("mode") == "synopsis",
                                            arrange_beats=data.get("arrange_beats") is True)
            return jsonify(result)
        except intake.IntakeError as exc:
            story_trace.record("chat", "error", exc=exc)
            return jsonify({"error": str(exc)}), exc.status
        except autodraft.ModelReplyError as exc:
            story_trace.record("chat", "error", exc=exc)
            return jsonify(error="助手没能整理好这次回复。原有内容和输入已保留，请重试。"), 400
        except Exception as exc:  # connector failure is shown next to the composer
            story_trace.record("chat", "error", exc=exc)
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/scripts/review", methods=["POST"])
    @story_trace.track
    def api_author_review():
        from webapp.services import author_review
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="请提供当前剧情或分镜。"), 400
        try:
            if data.get("stage") == "beat_edit":
                from webapp.services import beat_edit
                return jsonify(beat_edit.edit(data.get("outline"), data.get("change")))
            if data.get("stage") == "story":
                return jsonify(author_review.story(data.get("outline"), data.get("messages")))
            if data.get("stage") == "keep_review":
                return jsonify(author_review.keep_review(data.get("outline"), data.get("choice")))
            if data.get("stage") == "edit_line":
                return jsonify(author_review.edit_line(data.get("outline"), data.get("choice")))
            if data.get("stage") == "confirm_reading":
                return jsonify(author_review.confirm_reading(data.get("outline"), data.get("choice")))
            if data.get("stage") == "repair_actions":
                try:
                    return jsonify(author_review.repair_actions(data.get("outline"), data.get("instruction"), data.get("messages")))
                except ValueError as exc:
                    story_trace.record("repair_actions", "invalid", exc=exc)
                    return jsonify(error="未能生成动作预览，当前稿已保留。可以继续使用或自行修改。"), 400
            if data.get("stage") == "camera":
                return jsonify(author_review.camera(data.get("json"), data.get("target", ""),
                                                    data.get("author_intent"), data.get("slow_events")))
            return jsonify(error="请选择剧情或分镜审核。"), 400
        except author_review.ReviewIncomplete as exc:
            story_trace.record("review", "unavailable", exc=exc)
            return jsonify(stage="story", incomplete=True, checks=[],
                           warning="剧情已保留，助手还没完成核对。可以重新审稿，或继续分镜。")
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:  # Keep provider errors and credentials out of the browser.
            return jsonify(error="审核模型未完成请求，请检查模型连接并重试。"), 502

    @app.route("/api/scripts/auto", methods=["POST"])
    @story_trace.track
    def api_autodraft_script():
        """Draft a storyboard from an idea (concept), a change request
        (revise, with the open board as base_asset), or the author's
        confirmed roles and events (script - the intake plan's locked
        path, where the model may only group and stage, never rewrite).

        Nothing is written here: the draft lands in the workbench editor
        and the author reviews it before the normal save.
        """
        data = request.get_json(silent=True) or {}
        mode = str(data.get("mode") or "concept")
        if mode not in ("concept", "revise", "script", "outline"):
            return jsonify({"error": "mode 只能是 concept、revise、script 或 outline，"
                                     "收到的是 %r" % mode}), 400
        try:
            if mode == "revise" and data.get("discussion") is not None:
                from webapp.services.director import LOCKED
                from webapp.services.story_revision import revise
                if isinstance(data["discussion"], dict) and data["discussion"].get("edit_story"):
                    raise ValueError(LOCKED)
                return jsonify(revise(data.get("base_asset"),data["discussion"]))
            if mode == "outline":
                from webapp.services.story_outline import board_inputs
                from webapp.services.director import initial_duration
                confirmed = board_inputs(data.get("outline"))
                notes = data.get("connection_notes")
                if isinstance(notes, str) and notes.strip():
                    confirmed["material_context"] = (
                        "只提取作者对镜头连接的要求。沿用已确认剧情，以最后的连接要求为准。\n" + notes[-1200:])
                duration = data.get("target_duration_seconds")
                if "author_intent" in confirmed:
                    confirmed["fixed_duration"] = bool(duration)
                if not duration:
                    duration = initial_duration(confirmed)
                return jsonify(autodraft.storyboard_script(
                    **confirmed, name=data.get("name") or "新剧本",
                    shot_count=int(data.get("shot_count") or 0),
                    target_duration_seconds=float(duration),
                    audio_mode=data.get("audio_mode") or "generated"))
            if mode == "script":
                return jsonify(autodraft.storyboard_script(
                    data.get("roles") or [],
                    data.get("events") or [],
                    name=str(data.get("name") or "新剧本"),
                    shot_count=int(data.get("shot_count") or 0),
                    language=str(data.get("language") or "zh"),
                    target_duration_seconds=float(
                        data.get("target_duration_seconds") or 20),
                    audio_mode=str(data.get("audio_mode") or "generated"),
                    critic=str(data.get("critic") or "on"),
                    camera=data.get("camera") or {},
                    look=str(data.get("look") or ""),
                    setting=str(data.get("setting") or ""),
                    scene=str(data.get("scene") or ""),
                    constraints=str(data.get("constraints") or ""),
                    material_context=str(data.get("material_context") or ""),
                    light=str(data.get("light") or "follow_image"),
                    light_text=str(data.get("light_text") or "")))
            return jsonify(autodraft.storyboard(
                mode,
                str(data.get("concept") or ""),
                base_asset=data.get("base_asset") or None,
                name=str(data.get("name") or "新剧本"),
                shot_count=int(data["shot_count"] if data.get("shot_count") is not None else 2),
                language=str(data.get("language") or "zh"),
                target_duration_seconds=float(data.get("target_duration_seconds") or 20),
                audio_mode=str(data.get("audio_mode") or "generated"),
                character_settings=str(data.get("character_settings") or ""),
                critic=str(data.get("critic") or "on")))
        except Exception as exc:
            story_trace.handled_failure(exc)
            if isinstance(exc, (ValueError, FileNotFoundError)):
                return jsonify({"error": str(exc)}), 400
            if isinstance(exc, RuntimeError) and str(exc).startswith("storyboard asset validation failed after 3 attempts: Extra data"):
                return jsonify(error="分镜回复中有多余内容，重试后仍无法确认唯一版本。原稿已保留，请重新生成分镜。"), 400
            if isinstance(exc, (TypeError, LookupError, AttributeError, ArithmeticError)):
                return jsonify(error="这次没能完成分镜，当前稿已保留。请重试，无需重新起草剧情。"), 400
            return jsonify({"error": "%s: %s" % (type(exc).__name__, exc)}), 400

    # ------------------------------------------------------------------ #
    # render
    # ------------------------------------------------------------------ #

    @app.route("/api/render/submit", methods=["POST"])
    def api_render_submit():
        data = request.get_json(silent=True) or {}
        role_assets = {str(k): str(v) for k, v in (data.get("role_assets") or {}).items()}
        # The author's model choices: the page sends the state it is
        # showing right now, and an empty set means "keep the workflow's
        # own defaults".
        settings = data.get("settings")
        if not isinstance(settings, dict):
            settings = {}
        # The review opt-in is a saved setting, but the page sends the
        # state it is showing right now: a toggle that has not been
        # saved yet must still reach the graph that is submitted.
        asked = data.get("review")
        if isinstance(asked, dict) and "enabled" in asked:
            review_opt_in = {
                "enabled": bool(asked.get("enabled")),
                "candidate_count": asked.get("candidate_count", 1),
            }
        else:
            review_opt_in = review.review_settings()
        try:
            record = runner.submit(
                str(data.get("script") or ""), role_assets,
                run_name=str(data.get("run_name") or ""),
                width=int(data.get("width") or 960),
                height=int(data.get("height") or 544),
                steps=int(data.get("steps") or 20),
                duration=int(data.get("duration") or 18),
                continue_run=bool(data.get("continue_run")),
                continue_from=str(data.get("continue_from") or ""),
                scene_asset=str(data.get("scene_asset") or ""),
                render_settings=settings,
                **{k: data[k] for k in ("shot_visuals", "shot_visuals_board_hash") if k in data},
                review=review_opt_in)
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        except comfy.ComfyUnavailable as exc:
            return jsonify({"error": str(exc)}), 502
        return jsonify(record)

    @app.route("/api/render/models")
    def api_render_models():
        """What ComfyUI can load, and the presets the author saved.

        The list comes from ComfyUI's own node registry, so it is what
        this machine really has - not a table of file names.
        """
        return jsonify(models.overview())

    @app.route("/api/render/presets", methods=["GET", "POST"])
    def api_render_presets():
        if request.method == "GET":
            return jsonify({"presets": models.presets()})
        data = request.get_json(silent=True) or {}
        settings = data.get("settings")
        if not isinstance(settings, dict):
            settings = {}
        try:
            return jsonify(models.save_preset(str(data.get("name") or ""),
                                              settings))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/render/presets/<name>", methods=["DELETE"])
    def api_delete_render_preset(name):
        try:
            return jsonify(models.delete_preset(name))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    # ------------------------------------------------------------------ #
    # the shot review gate
    # ------------------------------------------------------------------ #

    @app.route("/api/render/review/settings")
    def api_review_settings():
        """The review opt-in: off by default, remembered when it is on."""
        return jsonify(review.review_settings())

    @app.route("/api/render/review/settings", methods=["POST"])
    def api_save_review_settings():
        data = request.get_json(silent=True) or {}
        return jsonify(review.save_review_settings(
            bool(data.get("enabled")),
            data.get("candidate_count", 1)))

    @app.route("/api/render/review/<job_id>")
    def api_render_review(job_id):
        """The pending review of one attempt of this workbench."""
        record = runner.find_record(job_id)
        if not record:
            return jsonify({"error": "这条任务不在历史里。"}), 404
        try:
            pending = review.pending_for(record)
        except review.ReviewUnavailable as exc:
            return jsonify({"error": str(exc)}), 502
        return jsonify({"review": review.summarize(pending, record)})

    @app.route("/api/render/review/decision", methods=["POST"])
    def api_render_review_decision():
        """Hand one decision to the engine's own review route.

        The decision is not applied here: it is posted to the engine,
        which owns the review, and the engine's answer is what comes
        back. A refusal (this review is not ours, it is stale, or it
        has already been decided) never reaches the engine.
        """
        data = request.get_json(silent=True) or {}
        record = runner.find_record(str(data.get("job_id") or ""))
        if not record:
            return jsonify({"error": "这条任务不在历史里。"}), 404
        try:
            result = review.decide(
                record,
                str(data.get("token") or ""),
                str(data.get("action") or ""),
                str(data.get("candidate_revision") or ""))
        except review.ReviewError as exc:
            status = 409 if exc.code in ("decided", "stale") else 400
            return jsonify({"error": str(exc), "code": exc.code}), status
        return jsonify(result)

    @app.route("/api/render/assemble", methods=["POST"])
    def api_render_assemble():
        """Join the takes a run already saved - no new frames.

        The engine's own Checkpoint Manager and Assemble do the work;
        the mode is checked before anything is submitted, so a
        "reassemble" can never turn into a re-render.
        """
        data = request.get_json(silent=True) or {}
        try:
            record = runner.assemble(
                str(data.get("job_id") or ""),
                str(data.get("mode") or runner.ASSEMBLY_MODE))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except review.ReviewUnavailable as exc:
            return jsonify({"error": str(exc)}), 502
        except comfy.ComfyUnavailable as exc:
            return jsonify({"error": str(exc)}), 502
        return jsonify(record)

    @app.route("/api/render/interrupt", methods=["POST"])
    def api_render_interrupt():
        """Stop ONE render - the one the caller named, or the one that
        is running.

        The prompt id is the workbench's own job id: the workbench
        never touches a prompt somebody else queued on the same
        ComfyUI, and it never sends a global stop.
        """
        data = request.get_json(silent=True) or {}
        result = runner.stop(str(data.get("job_id") or ""))
        status = 200
        if not result.get("ok"):
            status = {"unreachable": 502, "unknown": 404}.get(
                str(result.get("state") or ""), 409)
        return jsonify(result), status

    @app.route("/api/render/active")
    def api_render_active():
        """How many renders are running right now.

        A cheap question, so a page can decide whether it needs the
        live progress stream: an idle browser must not keep an open
        connection open for nothing.

        The answer carries the last finished run as well. A page that
        opens after the render ended gets no stream - there is nothing
        live to watch - so without this the page would say nothing at
        all about a render that really happened.
        """
        return jsonify({"active": runner.active_count(),
                        "last": progress.terminal_snapshot()})

    @app.route("/api/render/progress")
    def api_render_progress():
        """The live render progress, as Server-Sent Events.

        ComfyUI's event stream is read ONCE, by the progress hub, and
        this route only hands out what the hub knows. So a second
        browser tab costs one HTTP stream, not a second websocket to
        ComfyUI.
        """
        def events():
            # Subscribe FIRST, then send the snapshot. A run that ends
            # between the two would otherwise publish its last word into
            # a channel nobody is listening to yet, and the page would
            # never hear how it ended.
            channel = progress.subscribe()
            try:
                snapshot = progress.payload()
                yield progress.sse_event(snapshot)
                # An update the snapshot already carries must not send
                # the page backwards in time.
                seen_at = float(snapshot.get("server_time") or 0)
                while True:
                    try:
                        payload = channel.get(timeout=progress.KEEPALIVE_SECONDS)
                    except queue.Empty:
                        # A comment line keeps the connection alive
                        # without pretending that something happened.
                        yield ": keep-alive\n\n"
                        continue
                    stamp = float(payload.get("server_time") or 0)
                    if stamp <= seen_at:
                        continue
                    seen_at = stamp
                    yield progress.sse_event(payload)
            finally:
                progress.unsubscribe(channel)

        return Response(events(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache",
                                 "X-Accel-Buffering": "no"})

    @app.route("/api/render/jobs")
    def api_render_jobs():
        """The task history, one page at a time.

        The history grows with every render, so it is cut into pages
        here: the page asks for what it shows, and the files of the
        other pages are never looked at.
        """
        try:
            page = int(request.args.get("page") or 1)
        except (TypeError, ValueError):
            page = 1
        try:
            per_page = int(request.args.get("per_page") or 20)
        except (TypeError, ValueError):
            per_page = 20
        favorites = request.args.get("favorites") in ("1", "true", "yes")
        status = str(request.args.get("status") or "")
        grouped = request.args.get("grouped") in ("1", "true", "yes")
        query = str(request.args.get("q") or "")
        answer = runner.jobs(page=page, per_page=per_page,
                             favorites_only=favorites, status=status,
                             query=query, grouped=grouped,
                             script=request.args.get("script", ""),
                             source=request.args.get("source", "all"))
        # The last finished run comes along: the page shows it in the
        # progress badge, and a page that opens after the end has
        # nothing else to go on.
        answer["last"] = progress.terminal_snapshot()
        return jsonify(answer)

    @app.route("/api/render/jobs/<job_id>/delete", methods=["POST"])
    def api_render_delete(job_id):
        """Take a run out of the history.

        The files stay on disk unless the author asks for them to go:
        a finished film is the one thing here that cannot be written
        again.
        """
        data = request.get_json(silent=True) or {}
        try:
            return jsonify(runner.delete_record(
                job_id, delete_files=bool(data.get("files"))))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.route("/api/render/favorites", methods=["POST"])
    def api_render_favorite():
        """Mark or unmark a run as one to keep in sight."""
        data = request.get_json(silent=True) or {}
        run_name = str(data.get("run_name") or "")
        if not run_name:
            return jsonify({"error": "没说要收藏哪一条。"}), 400
        state = history.toggle_favorite(run_name)
        return jsonify({"run_name": run_name, "favorite": state})

    @app.route("/api/render/run_name", methods=["POST"])
    def api_render_run_name():
        """The run name a submission WOULD use, for the page to show.

        The engine takes the name verbatim, so the page shows the exact
        string instead of letting a Chinese script name become a
        surprise error at submit time. The version number comes with it:
        the author does not have to invent a name to keep the old
        result.
        """
        data = request.get_json(silent=True) or {}
        script = str(data.get("script") or "")
        return jsonify(runner.planned_run_name(
            script, str(data.get("run_name") or "")))

    @app.route("/api/render/<job_id>")
    def api_render_job(job_id):
        return jsonify(runner.job(job_id))

    # ------------------------------------------------------------------ #
    # files
    # ------------------------------------------------------------------ #

    @app.route("/media/<path:relpath>")
    def media(relpath):
        """A finished render's file.

        The boundary is the tree, not a string prefix: a sibling
        directory whose name merely starts the same ("output2" next to
        "output") is not inside, and this route has to refuse it itself
        rather than rely on the file server noticing.
        """
        root = comfy.media_root()
        target = (root / relpath).resolve()
        if not comfy.inside_tree(root.resolve(), target):
            abort(403)
        if not target.is_file():
            abort(404)
        return send_from_directory(root, relpath)

    @app.route("/library/<path:relpath>")
    def library_file(relpath):
        """Serve only asset media, including clips in a configured library."""
        root = pathlib.Path(library.library_dir()).resolve()
        target = (root / relpath).resolve()
        if not comfy.inside_tree(root, target):
            abort(403)
        if target.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".wav", ".mp3"}:
            abort(404)
        if target.relative_to(root).parts[0] not in {"characters", "scenes"}:
            abort(404)
        if not target.is_file():
            abort(404)
        return send_from_directory(root, relpath)

    return app


def _field(data: dict, form, name: str):
    """One text field, from the JSON body or the form.

    None when the caller did not send it - which the service layer reads
    as "keep what is on disk".
    """
    if name in data:
        return data[name]
    if name in form:
        return form[name]
    return None


def _uploaded(field: str) -> bytes | None:
    """One uploaded file, as bytes; None when the field was not sent."""
    if field not in request.files:
        return None
    item = request.files[field]
    if not item or not item.filename:
        return None
    return item.read()


app = create_app()


if __name__ == "__main__":
    # Single process, no reloader: a second process would fight over the
    # render queue. The launcher-style start is in start_webui.bat.
    app.run(host=config.WEB_HOST, port=config.WEB_PORT,
            debug=config.WEB_DEBUG, use_reloader=False, threaded=True)
