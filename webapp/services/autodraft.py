"""LLM-drafted assets: the web front end's version of the auto nodes.

The ComfyUI pack has ``SaveAssetAutoV2`` / the storyboard generator
nodes; the workbench exposes the same three abilities over HTTP:

  * a storyboard draft from an idea (concept mode) or a revision of an
    existing board (revise mode) — ``mie_craft.script.generator`` does
    the actual work, contract validation included;
  * character / scene fields drafted the way the auto save nodes do
    them: description from the reference image, voice from the
    description, ambience for scenes. Fields the author already filled
    are passed through untouched — drafting only fills EMPTY fields,
    and the result lands in the form for review, never straight into
    the library.

The LLM platform is whatever the 大模型 page currently has selected;
a missing key is reported as a friendly error before any call.
"""

from __future__ import annotations

import json
import re
from copy import deepcopy

from mie_craft.assets.library import (
    AMBIENCE_MAX_CHARS,
    DESCRIPTION_MAX_CHARS,
    VOICE_MAX_CHARS,
)

from webapp.services import llm, versions


def _connector():
    """The current platform's connector, with the key pre-checked."""
    key = llm.current_platform()
    if not key:
        raise ValueError("没有选择当前大模型平台：先到大模型页选一个平台并配置 Key")
    row = next((r for r in llm.list_platforms() if r["key"] == key), None)
    if row is None:
        raise ValueError("当前平台 %s 不在平台列表里" % key)
    if not row.get("host") and not llm.read_keys().get(key):
        raise ValueError("平台 %s 还没有配置 API Key：先到大模型页设置" % key)
    return llm.build_connector(row)


def _align_transition_notes(asset):
    """Reconcile an explicit per-shot transition in the global notes with its sole event."""
    notes = asset.get("constraints", "")
    if "第" not in notes:
        return
    names = {role["id"]: role["name"] for role in asset["roles"]}
    ordinals = "一 二 三 四 五 六 七 八 九 十 十一 十二 十三 十四 十五 十六 十七 十八 十九 二十".split()
    for i, shot in enumerate(asset["shots"], 1):
        for kind, verb in (("enter", "入场"), ("exit", "离场")):
            actors = {event["character"] for event in shot["events"] if event["type"] == kind}
            if len(actors) != 1:
                continue
            actor = names[next(iter(actors))]
            others = [re.escape(name) for name in names.values() if name != actor]
            if others:
                # Match a standalone affirmative clause. Leave negation, groups,
                # prop ownership and other kinds of director's notes alone.
                ordinal = f"(?:{i}|{ordinals[i - 1]})"
                pattern = (rf"(^|[，,。；;\n])({'|'.join(others)})"
                           rf"((?:在|于)第{ordinal}镜)(?:末尾|开头|结尾|开始时|结束时)?{verb}(?=[，,。；;\n]|$)")
                notes = re.sub(pattern, lambda m: m[1] + actor + m[3] + verb, notes)
    asset["constraints"] = notes


# The initial planner, revisions and explicit mirror refresh all author the
# same execution.directions. Keep their performance instructions in sync.
_VOICE_STAGING = """
For each line, distinguish the audible speaker from the people visible at that instant.
An off-screen narrator or caller owns the entire line, including quotations. A name or
quotation inside narration does not give an actor a speaking turn. Describe visible
listeners with closed lips and only their assigned physical reactions. For people
eating or drinking, describe natural chewing or swallowing without speech instead.
Never require closed lips during food or drink intake. Resume natural
speech only on that actor's own on-screen line. An internal voice stays off the lips.
Dialogue spoken aloud in a fantasy scene is ordinary on-screen speech there.
In execution.directions, keep simultaneous actions under one event ID. Use one
sentence per performer for distinct reactions, beginning each with its Character N.
Use a plural subject only for a genuinely shared action. Preserve required opening labels.
Only if explicitly requested, stage silent articulation as a bounded physical gesture.
In that performer's own sentence, write the cue, visible movement AND the final lip
position explicitly (e.g. "then closes their lips"). "Brief" alone gives no end pose.
Use a pause between lines unless a specific cue or overlap is requested. Keep other
listeners' lips still. Preserve any specified words, duration or overlap.
Avoid open-ended speaking motions. Never copy narration or dialogue into directions.
Do not add events, invented gestures, speaker tags or these instructions to the asset.
"""


_CAST_NEUTRAL = """
Use Character N for actors AND targets of gaze or movement, including listeners. Never
rename them by occupation. Keep execution.directions independent of casting. Avoid the man, her hair, paws, fur or wardrobe in actions
unless that exact feature is essential to the author's explicit action. Keep appearance
in the character profile. Track the last emotional turn through cuts and fantasy returns.
Do not reset a resolved reaction or add an event to explain a change.
"""

_CAST_DEFAULTS = """
本次新稿请另附顶层 casting_defaults 对象，以 character_1 等角色 ID 为键。
每个出镜角色给出 appearance 和 appearance_en，每个有台词或心声的角色（含画外旁白）
给出 voice 和 voice_en。每对字段为对应的中文短语和英文短语，空缺的职责省略。
英文外貌以可区分的名词短语起头。声线只写音区、音色和年龄感，逐句语速和情绪留给 delivery。每项最多 160 字。
配饰只写实际佩戴的物品、材质、颜色和位置。单侧按角色自身左右标注，证据不足时不猜方向。
先按 cast_context.identity_cues 对应到角色 ID，结合叙述视角、说话人、听者和对白中的称谓，辨清被指的人。把明确的性别、年龄线索一致写入该角色的中英文外貌和声线，现实和幻想沿用同一设定。
没有明确线索时允许中性声线，不按职业猜测性别。换角时以本次应用方案为准。
尊重原有物种、年龄和性别线索，未指定时给可替换的朴素基线，同类人物用不同衣色或发型区分。
外貌只写稳定特征，不写站位、动作、表情、台词、专名或素材编号。无声者不配音，旁白不画人。
这是供应用阶段选用的默认值。原 asset_header、locked_events 和已有作者设定保持原样，
其余 V2 字段仍遵守原契约。不要在 execution 中抢先写入与源字段不配对的值。
"""


def _cast_context(intent):
    intent = intent or {}
    return dict(viewpoint=intent.get("viewpoint", ""), identity_cues=intent.get("identity_cues", {}),
                # Only a cue for speaker/listener attribution. Full lines are in the locked script.
                lines=[dict(speaker=row.get("speaker", ""), listener=row.get("listener", ""),
                            text=row.get("text", "")[:80]) for row in intent.get("lines", [])])


def _apply_cast_defaults(board, defaults):
    """Merge bilingual pairs only after Craft has verified the locked header."""
    from mie_craft.script.contract import validate_v2
    if not board.get("roles") or not board.get("execution"):
        return board, []
    candidate = deepcopy(board)
    spoken = {e["character"] for s in board["shots"] for e in s["events"] if e["type"] == "dialogue"}
    execution = candidate["execution"]
    missing = []
    for role in candidate["roles"]:
        rid = role["id"]
        row = defaults.get(rid) if isinstance(defaults, dict) else None
        for field, label in (("appearance", "外貌"), ("voice", "声线")):
            if field == "appearance":
                if role["presence"] != "on_screen" or rid in candidate.get("character_designs", {}):
                    continue
            elif rid not in spoken or role.get("voice"):
                continue
            pair = [row.get(k) for k in (field, field+"_en")] if isinstance(row, dict) else []
            if (not pair or not all(isinstance(v, str) and 0 < len(v.strip()) <= 160
                                    and not re.search(r"[<>\r\n]|\bCharacter \d|\(S\d+\)", v) for v in pair)
                    or not pair[1].isascii() or not re.search("[a-zA-Z]", pair[1])):
                missing.append(role["name"]+"的"+label)
                continue
            source, english = (v.strip() for v in pair)
            if field == "appearance":
                candidate.setdefault("character_designs", {})[rid] = source
                execution.setdefault("character_designs", {})[rid] = english
            else:
                role["voice"] = source
                execution["voices"][rid] = english
    notes = ["未提供"+"、".join(missing)+"，可在应用时补填或交给 H3。"] if missing else []
    if candidate == board:
        return board, notes
    try:
        return validate_v2(candidate), notes
    except ValueError as exc:
        return board, [f"默认角色描述未通过校验，已保留原稿，可在应用时补填。{exc}"]


def _board_document(raw):
    """Never choose between different drafts when normalizing a response."""
    text = raw.strip()
    if text.startswith("<think>") and "</think>" in text:
        text = text.split("</think>", 1)[1].strip()
    if text.startswith("```"):
        text = text[3:].removeprefix("json").strip()
    board, end = json.JSONDecoder().raw_decode(text)
    if not isinstance(board, dict):
        raise ValueError("Expected a storyboard object")
    tail = text[end:].strip().removesuffix("```").strip()
    if not tail:
        return board, None
    if tail == "}":
        return board, "extra_brace"
    try:
        extra = json.loads(tail)
    except ValueError:
        raise json.JSONDecodeError("Extra data", text, end) from None
    if extra == board:
        return board, "duplicate"
    if (isinstance(extra, dict) and set(extra) == {"casting_defaults"} and
            isinstance(extra["casting_defaults"], dict) and "casting_defaults" not in board):
        return {**board, **extra}, "casting_defaults"
    raise json.JSONDecodeError("Extra data", text, end)


class _StoryboardConnector:
    """Repair redundant fields of a new draft before the regular planner validates it."""

    def __init__(self, connector, planner_rules=""):
        from webapp.services.director import PLANNER_CONNECTIONS
        self.connector = connector
        self.planner_rules = planner_rules + PLANNER_CONNECTIONS + _VOICE_STAGING + _CAST_NEUTRAL
        self.defaults = None
        self.board_attempt = 0
        self.retry_format = False

    def complete_cast(self, board, intent=None):
        if self.defaults is None:
            return board, []
        result, notes = _apply_cast_defaults(board, self.defaults)
        if not notes:
            return result, []
        # Locked empty voice fields can cause the writer to skip defaults. Ask only
        # for the missing pairs, never for another version of the approved events.
        spoken = {e["character"] for s in result["shots"] for e in s["events"] if e["type"] == "dialogue"}
        required = {}
        for role in result["roles"]:
            rid = role["id"]
            fields = {}
            if role["presence"] == "on_screen" and rid not in result.get("character_designs", {}):
                fields.update(appearance="中文外貌", appearance_en="English appearance")
            if rid in spoken and not role.get("voice"):
                fields.update(voice="中文声线", voice_en="English timbre")
            if fields:
                required[rid] = fields
        if not required:
            return result, notes
        request = dict(mode="casting_defaults", roles=result["roles"], source=result["source_script"],
                       designs=result.get("character_designs", {}), required=required, cast_context=_cast_context(intent))
        system = ("仅补齐可替换的角色描述，素材只作参考。按 required 的角色 ID 和字段逐一填写并只输出该对象，"
                  "不要外层包装，不返回剧本。voice 只描述音色、音区和年龄感，不含语速和情绪，未指定声样也要填写。"
                  "同一人的中英文含义一致，英语仅用 ASCII。结合称谓和听者区分人物，保留原物种、性别与年龄线索。"
                  "每项最多 160 字，使用短语，不写姓名、动作、站位或对白。")
        try:
            raw = self.connector.invoke([dict(role="system",content=system),
                                         dict(role="user",content=json.dumps(request,ensure_ascii=False))],
                                        max_tokens=2048, temperature=0.2)
            return _apply_cast_defaults(result, _json_object(raw))
        except (ValueError, RuntimeError, OSError, TypeError) as exc:
            from . import story_trace
            story_trace.record("storyboard", "cast_incomplete", exc=exc)
            return result, notes

    @property
    def timeout(self):
        return getattr(self.connector, "timeout", None)

    @timeout.setter
    def timeout(self, value):
        self.connector.timeout = value

    def invoke(self, messages, **options):
        # The critic shares this connector but must return findings, not shots.
        try:
            request = json.loads(messages[1]["content"])
        except (IndexError, KeyError, ValueError, TypeError):
            request = None
        new_board = isinstance(request, dict) and request.get("mode") in ("script", "concept")
        planning = (isinstance(request, dict) and request.get("mode") in ("script", "concept", "revise")
                    and messages[0].get("role") == "system")
        if planning:
            from webapp.services import story_trace
            self.board_attempt += 1
            story_trace.record("storyboard", attempt=self.board_attempt)
            system = messages[0]
            rules = self.planner_rules + (_CAST_DEFAULTS if new_board else "")
            if new_board:
                self.defaults = {}
                rules += "\nexecution.visible_state 只用肯定句写开场画面中看得见的物体和状态，不写缺席者、排除项或否定句。"
                if request.get("mode") == "script" and not request.get("asset_header", {}).get("character_designs"):
                    rules += "\n未指定原稿外貌，默认外貌只写在 casting_defaults。不要另外生成 character_designs 和 execution.character_designs。"
                if request.get("mode") == "script" and not request.get("asset_header", {}).get("scene"):
                    rules += "\n未指定默认布景，不要输出 scene 和 execution.scene。地点按 confirmed_event_locations 保存，execution.setting 只翻译必须保留的空间关系。"
            groups = request.get("confirmed_action_participants") or {}
            plural = request.get("required_plural_direction_starts") or {}
            for eid, actors in groups.items():
                if eid in plural:
                    continue
                labels = ["Character " + actor.rsplit("_", 1)[-1] for actor in actors]
                rules += (f"\n{eid} 的动作各有分工。一个事件内按下面的英文句式写，"
                          "分别替换方括号为该人的可见表演。直接从第一人的动作起笔，省略集体开场句。"
                          + " ".join(f"{label} [individual action]." for label in labels))
            if self.retry_format:
                # Keep Craft's retry budget without replaying a malformed draft.
                messages = messages[:2]
                rules += "\n上次回复无法解析。请只输出一个完整的分镜 JSON 对象，casting_defaults 放在对象内部，不拼接其他内容。"
            messages = [dict(system, content=system["content"] + rules), *messages[1:]]
        raw = self.connector.invoke(messages, **options)
        if planning and isinstance(raw, str):
            try:
                draft, recovery = _board_document(raw)
            except ValueError as exc:
                self.retry_format = True
                story_trace.record("storyboard", "invalid_json", attempt=self.board_attempt,
                    offset=getattr(exc, "pos", None), chars=len(raw),
                    extra=getattr(exc, "msg", "") == "Extra data")
                return raw
            self.retry_format = False
            if recovery:
                story_trace.record("storyboard", "normalized", attempt=self.board_attempt, kind=recovery)
            raw = json.dumps(draft, ensure_ascii=False)
        if not isinstance(raw, str) or '"source_script"' not in raw:
            return raw
        from mie_craft.script import contract

        try:
            if not planning:
                draft = _json_object(raw)
            if new_board and "casting_defaults" in draft:
                self.defaults = draft.pop("casting_defaults")
                raw = json.dumps(draft, ensure_ascii=False)
            if draft.get("version") != 2:
                return raw
            header = request.get("asset_header", {}) if new_board else {}
            if (new_board and request["mode"] == "script" and request.get("confirmed_event_locations")
                    and header.get("setting") and draft.get("setting") != header["setting"]):
                # The approved bilingual locations supply the actual per-event staging.
                # Do not trust a second transcription of their Chinese summary.
                draft["setting"] = header["setting"]
                raw = json.dumps(draft, ensure_ascii=False)
            if new_board and request["mode"] == "script" and "target_duration_seconds" in header:
                # The confirmed header owns the budget. Craft still validates each shot.
                draft["target_duration_seconds"] = header["target_duration_seconds"]
                raw = json.dumps(draft, ensure_ascii=False)
            mirror = draft.get("execution", {})
            # A planner may duplicate optional cast defaults as Chinese in the
            # English mirror. Only discard unsolicited pairs on locked drafts.
            if (new_board and request["mode"] == "script" and not header.get("character_designs")
                    and isinstance(mirror, dict) and isinstance(mirror.get("character_designs"), dict)):
                for rid, value in list(mirror["character_designs"].items()):
                    if isinstance(value, str) and re.search(r"[\u3400-\u9fff]", value):
                        mirror["character_designs"].pop(rid)
                        if isinstance(draft.get("character_designs"), dict):
                            draft["character_designs"].pop(rid, None)
                        raw = json.dumps(draft, ensure_ascii=False)
            if (header.get("setting") and not header.get("scene") and isinstance(mirror, dict)
                    and draft.get("setting") == header["setting"] and draft.get("scene")
                    and mirror.get("scene") and mirror["scene"] == mirror.get("setting")
                    and draft["scene"] in draft["setting"]):
                # The generated optional default is already fully represented
                # in both languages by the locked staging. Never drop user input.
                draft.pop("scene")
                mirror.pop("scene")
            source = contract.parse_script(draft["source_script"], draft["roles"], draft["language"])
            events = [event for shot in draft["shots"] for event in shot["events"]]
            if len(events) != len(source):
                return raw
            for event, original in zip(events, source):
                if any(event[k] != original[k] for k in ("id", "type", "character", "language")):
                    return raw
                # The source owns punctuation. Substantive differences still go to validation.
                ending = "，。！？；,.!?; "
                if event["text"].rstrip(ending) != original["text"].rstrip(ending):
                    return raw
                event["text"] = original["text"]
            contract.validate_v2(draft, _check_execution=False)
        except (KeyError, TypeError, AttributeError, ValueError):
            return raw
        # Dialogue is already locked in source_script. Some planners also
        # translate it into the action map, which the contract forbids.
        execution = draft.get("execution")
        directions = execution.get("directions") if isinstance(execution, dict) else None
        if isinstance(directions, dict):
            for event in events:
                if event["type"] == "dialogue":
                    directions.pop(event["id"], None)
        try:
            contract.validate_v2(draft)
        except ValueError:
            try:
                draft["execution"] = execution_mirror(draft, attempts=2)["execution"]
            except ValueError:
                pass  # The ordinary contract and critic still judge this candidate.
        return json.dumps(draft, ensure_ascii=False)


# --------------------------------------------------------------------------- #
# storyboard drafts
# --------------------------------------------------------------------------- #

def storyboard(mode: str, concept: str, *, base_asset=None, name: str = "新剧本",
               shot_count: int = 2, language: str = "zh",
               target_duration_seconds: float = 20, audio_mode: str = "generated",
               character_settings: str = "", critic: str = "on") -> dict:
    """One checked draft pass; returns the validated asset and its notes.

    The enhancer re-rolls up to three times on its own; a contract
    failure surfaces as RuntimeError, a provider failure as whatever the
    connector raised. Both become the endpoint's 400 body verbatim.
    """
    from mie_craft.script.generator import AssetStoryboardEnhancer

    mode = "revise" if mode == "revise" else "concept"
    concept = str(concept or "").strip()
    if not concept:
        raise ValueError("点子/修改要求是空的：写一段话再生成")
    if mode == "revise" and not isinstance(base_asset, dict):
        raise ValueError("修订模式需要当前剧本作为底稿：先打开它再点修订")
    connector = _connector()
    writer = _StoryboardConnector(connector)
    planner = AssetStoryboardEnhancer(writer, timeout=300)
    # Authoring guidance belongs to the planner request, outside the saved
    # asset. Locked script mode below receives the author's events verbatim.
    brief = (
        "编剧审阅要求（仅指导写稿）：逐镜核对谁在场、何时出入、谁在画外发言。"
        "每个独立人物占一个可选角的 character_N。优先用梗概里稳定的姓名或身份，未知才用人物A、人物B等。"
        "把素材叙述者的‘我’归到同一个实际角色。动作使用第三人称，保留原话和心声里的第一人称。"
        "修订时沿用已有角色 ID 和名字，除非作者明确要求更名、增删人物。"
        "对白和动作分别归到实际角色。素材或用户确认的沉默、留在原位、注视某人等"
        "有剧情意义的表演，用对应角色的 action 事件写明；多人同场时保留沉默在场者。"
        "只有没写台词不足以推出主动沉默、点头或移动。已有事件或场面设定已交代的"
        "表演不要重复补写。锁定的事件和台词照原文；修订只改用户指定之处。"
        "已确认梗概中的幻想和内心独白必须与现场对白区分。按剧情在进入、退出内心戏时"
        "切换镜头或用源动作事件交代可见的主观画面转换，并同步到 execution；"
        "独白仍归原角色，其他角色听不见，不接话。保留原稿中可辨认的表情转折。"
        "在独立地点、时间跳跃或现实与幻想硬切处拆镜。保留已确认的称呼和身份线索。"
        "新设计幻想时用具体意象、色彩和光线呈现情绪。独自入镜仍需布景，只有作者指定才留白。"
        "不同布景分别命名。同一幻想内转念时，光影变化跟随对应那句的表演，不提前揭示或另切场。"
        "场景切换使用 event_locations 声明新地点和 blocking 开场站位。切镜本身不产生进出场。"
        "light_text 和 execution.light 会用于全片。只写各场共有的光照，分场时间与灯光只写到对应场景 en。"
        "仅人物确实走入或离开画面才写 enter/exit；已在 blocking 的人物不得重复 enter。"
        "每条 execution.directions 必须以对应事件角色的 Character N 开头，尤其是硬切处。"
        "如 character_2 的 exit 写 Character 2 disappears from view at the cut. 不要用镜头术语开头。"
        "constraints 只写成片中可观察到的连续性事实；保留原话、锁定时长、禁止添戏等编辑指令不可写入资产。"
        "execution 内的角色设计、声音、动作和场景全部写英文，不含中文角色名。"
        "例如原稿写「小猫」，execution.character_designs 对应角色写 a small kitten。"
        "保留中文原文和对白在源字段。使用原有 v2 字段，以上编剧规则留在工作指令中。\n\n用户素材或修订意见：\n"
        + concept)
    options = dict(mode=mode, base_asset=base_asset,
                    name=str(name or "新剧本").strip() or "新剧本",
                    language=language if language in ("zh", "en") else "zh",
                    target_duration_seconds=float(target_duration_seconds or 20),
                    audio_mode=audio_mode if audio_mode in ("generated", "reference")
                    else "generated",
                    character_settings=str(character_settings or ""),
                    critic="on" if critic != "off" else "off",
                    seed=0)
    count = int(shot_count) if shot_count else 0
    try:
        asset = planner(brief, count, **options)
    except RuntimeError as exc:
        prefix = "storyboard asset validation failed after 3 attempts: "
        if not str(exc).startswith(prefix):
            raise
        # The previous conversation is anchored on a rejected full JSON draft.
        # Replan from the author's original material with the precise contract finding.
        finding = str(exc)[len(prefix):][:1000]
        retry = brief + "\n\n上次分镜未通过校验，请从原稿重新编排。检查这一处：" + finding
        asset = planner(retry, count, **options)
    from webapp.services.intake import _first_person

    def check_cast(board):
        for role in board["roles"]:
            if role["name"].strip(" “”。「」\"'").casefold() in {"我", "我们", "本人", "自己", "i", "me", "myself", "we", "us"}:
                return "将角色表中的第一人称改为已有姓名、身份或人物代号，并同步所有引用。"
        for shot in board["shots"]:
            for event in shot["events"]:
                if event["type"] != "dialogue" and _first_person(event["text"]):
                    return f"{shot['id']} 中 {event['id']} 的动作含第一人称。用该角色的固定称呼表达。"
        return ""

    issue = check_cast(asset)
    if issue:
        asset = planner(brief + "\n请修正本次角色归属问题：" + issue, count, **options)
        if issue := check_cast(asset):
            raise ValueError(issue)
    profile_notes = []
    if mode == "concept":
        asset, profile_notes = writer.complete_cast(asset)
        _align_transition_notes(asset)
    from webapp.services.director import complete_connections
    complete_connections(asset)
    from webapp.services.production_review import draft_notes
    return {"json": asset, "notes": draft_notes(planner.warnings) + profile_notes}


# --------------------------------------------------------------------------- #
# script mode: the author's confirmed roles and events, kept verbatim
# --------------------------------------------------------------------------- #

#: The shared parser's column separators - a role NAME that contains one
#: would be split into several columns and read back as somebody else.
_ROLE_SEPARATORS = ("|", "，", ",", "、")

_EVENT_TYPES = ("dialogue", "action", "enter", "exit")

_STATUS_WORDS = {"on_screen": "画面内", "off_screen": "画外"}

_POSITION_WORDS = {"left": "左侧", "right": "右侧", "center": "中间",
                   "none": "无"}


def _role_settings_line(number: int, role: dict) -> str:
    """One confirmed role as the shared parser's one-line format.

    The page edits structured role cards; the core and every existing
    node read ``character_settings`` lines. This is the one direction
    the translation goes in, so both sides share one parser and cannot
    disagree about what a role is.
    """
    name = str(role.get("name") or "").strip()
    if not name:
        raise ValueError("角色 %d 还没有名字：每个角色都要有个名字" % number)
    if any(mark in name for mark in _ROLE_SEPARATORS):
        raise ValueError(
            "角色 %d 的名字「%s」里有分隔符（| ， 、）：名字里不能有这些符号，"
            "否则没法可靠地写进角色表" % (number, name))
    if len(name) > 40:
        raise ValueError("角色 %d 的名字太长：最多 40 个字符" % number)
    presence = str(role.get("presence") or "on_screen")
    if presence not in _STATUS_WORDS:
        raise ValueError("角色 %d 的画面状态无法识别：%r" % (number, presence))
    status = _STATUS_WORDS[presence]
    if presence == "on_screen" and role.get("initially_visible") is False:
        status = "稍后入场"
    position = _POSITION_WORDS.get(str(role.get("position") or ""),
                                   str(role.get("position") or ""))
    if presence == "off_screen":
        position = "无"  # the parser requires it; no off-screen staging
    voice = str(role.get("voice") or "").strip()
    if "\n" in voice or "\r" in voice:
        raise ValueError("角色 %d 的声音说明里有换行：改成一句" % number)
    columns = [name, status]
    if position or voice:
        columns.append(position or "无")
    if voice:
        columns.append(voice)
    return "角色%d：%s" % (number, " | ".join(columns))


def _event_line(number: int, event: dict, role_count: int,
                script_language: str) -> str:
    """One confirmed event as one source_script line.

    The role is written as its ``character_N`` id, never its display
    name: a name that happens to match a type word or another alias
    would silently retarget the line. The language tag is only written
    when the line's language differs from the script's.
    """
    role = event.get("role")
    if type(role) is not int or not 0 <= role < role_count:
        raise ValueError(
            "第 %d 条事件引用的角色不存在：事件要指明是哪个角色（0..%d）"
            % (number, role_count - 1))
    kind = str(event.get("type") or "")
    if kind not in _EVENT_TYPES:
        raise ValueError(
            "第 %d 条事件的类型无法识别：%r（可用：台词 dialogue、动作 action、"
            "入场 enter、离场 exit）" % (number, kind))
    text = str(event.get("text") or "")
    if "\n" in text or "\r" in text:
        raise ValueError(
            "第 %d 条事件里有换行：一条事件就是一行，把长段拆成几条"
            % number)
    text = text.strip()
    if not text:
        raise ValueError("第 %d 条事件是空的：写内容或删掉这一条" % number)
    if len(text) > 2000:
        raise ValueError("第 %d 条事件太长：最多 2000 个字符" % number)
    language = str(event.get("language") or script_language)
    tag = "" if language == script_language else " [%s]" % language
    return "character_%d %s%s：%s" % (role + 1, kind, tag, text)


def _round_trip_problems(events: list, parsed: list,
                         language: str) -> list:
    """Field-level differences between confirmed and parsed-back events.

    Shared by the generator path (which raises on any problem) and the
    validate path (which reports each problem with its line number).
    """
    problems = []
    for number, (event, back) in enumerate(zip(events, parsed), 1):
        expected_role = "character_%d" % (int(event.get("role")) + 1)
        found = []
        if back["character"] != expected_role:
            found.append("角色变成了 %s" % back["character"])
        if back["type"] != event.get("type"):
            found.append("类型变成了 %s" % back["type"])
        if back["text"] != str(event.get("text") or "").strip():
            found.append("文字被改写")
        if back["language"] != str(event.get("language") or language):
            found.append("语言变成了 %s" % back["language"])
        if found:
            problems.append({"event_index": number - 1,
                             "message": "第 %d 条事件写进事件稿后走了样：%s。原文：「%s」"
                                        % (number, "、".join(found),
                                           str(event.get("text") or "")[:60])})
    if len(parsed) != len(events):
        problems.append({
            "event_index": None,
            "message": "事件稿往返不一致：确认了 %d 条，解析回来 %d 条"
                       % (len(events), len(parsed))})
    return problems


def _round_trip(source: str, count: int, settings: str, events: list,
                language: str) -> list:
    """Serialize, parse back, and prove nothing was lost on the way.

    The events the author confirmed are structured; the generator only
    reads text. Whatever the translation writes has to read back as the
    same events - same order, type, actor, wording (apart from the
    shared parser's leading/trailing space rule) and language - or the
    draft would quietly stage something the author never confirmed.
    """
    from mie_craft.script.contract import parse_roles, parse_script

    roles = parse_roles(count, settings)
    parsed = parse_script(source, roles, language)
    problems = _round_trip_problems(events, parsed, language)
    if problems:
        raise ValueError(problems[0]["message"])
    return parsed


def _recommended_board(board, author_intent, cut_before, slow_events):
    """Only translate the confirmed story. The model cannot rewrite shots or timing."""
    from mie_craft.script import contract
    from mie_craft.script.review import check_execution_grounding
    from . import beat_edit, director, shot_pairs, story_outline, story_trace
    from .production_review import storyboard_warnings

    director.plan_visits(board, cut_before, slow_events)
    board = contract.validate_v2(board, _check_execution=False)
    beat_edit.fill_positions(board)
    prompt = _EXECUTION_SYSTEM + _CAST_DEFAULTS
    prompt += "\n只返回英文执行描述和同级 casting_defaults。只写开场的可见状态。无需回传分镜、事件或时长。"
    payload = {"source": _mirror_prompt(board), "places": board.get("event_locations", {}),
               "cast_context": _cast_context(author_intent)}
    writer = _StoryboardConnector(_connector())
    cameras = [d["evidence"] for d in author_intent["directives"] if d["kind"]=="camera"]
    if cameras:
        payload["camera_requests"] = cameras
        payload["shot_starts"] = [s["events"][0]["id"] for s in board["shots"]]
        prompt += ('\n按 camera_requests 额外给顶层 camera 默认拍法和 cuts 镜内切点。'
                   '例如 {"camera":{"framing":"medium_shot"},"cuts":[{"event":2,"framing":"close_up"}]}。'
                   'event 为全剧条号，不在镜头开头或同拍中间切换。' + shot_pairs.RULE)

    def parse(data):
        source = data.get("execution", data)
        if not isinstance(source, dict):
            raise ValueError("请返回英文执行描述。")
        mirror = {key:source.get(key) for key in ("setting","visible_state","directions")}
        mirror["look"] = ""
        voices = source.get("voices") if isinstance(source.get("voices"), dict) else {}
        mirror["voices"] = {role["id"]:voices.get(role["id"], "") if role.get("voice") else ""
                            for role in board["roles"]}
        if not board["setting"]:
            mirror["setting"] = ""
        actions = {e["id"] for s in board["shots"] for e in s["events"] if e["type"] != "dialogue"}
        if not actions:
            mirror["directions"] = {}
        elif isinstance(mirror["directions"], dict):
            mirror["directions"] = {k:v for k,v in mirror["directions"].items() if k in actions}
        result = contract.validate_v2(dict(board, execution=mirror))
        check_execution_grounding(result)
        writer.defaults = data.get("casting_defaults") or {}
        notes = []
        pairs = {}
        if cameras:
            try:
                result, pairs = shot_pairs.compose(result, {k:data[k] for k in ("cuts","camera") if data.get(k)})
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                story_trace.record("storyboard", "camera_skipped", exc=exc)
                notes.append("沿用当前拍法，可以在分镜表中调整景别和切点。")
        return result, notes, pairs

    connector = writer.connector
    if hasattr(connector, "timeout"):
        connector.timeout = max(connector.timeout or 0, 90)
    asset, notes, pairs = story_outline._ask(connector, prompt, json.dumps(payload, ensure_ascii=False),
                                      parse, stage="storyboard", temperature=.15, attempts=2, max_tokens=8192)
    attempt = story_trace.current_attempt("storyboard")
    beat_edit.repair_directions(asset)
    asset = contract.validate_v2(asset)
    asset, gaps = writer.complete_cast(asset, author_intent)
    notes.extend(gaps)
    story_trace.record("storyboard", "planned", attempt=attempt,
                       events_per_shot=[len(s["events"]) for s in asset["shots"]],
                       duration_seconds=[s["duration_seconds"] for s in asset["shots"]])
    return {"json":contract.tag_cast(asset), "notes":storyboard_warnings(asset) + notes,
            **({"shot_pairs": pairs} if pairs else {}),
            "author_intent":author_intent, "cut_before":cut_before,
            **({"slow_events":slow_events} if slow_events else {})}


def storyboard_script(roles: list, events: list, *, name: str = "新剧本",
                      language: str = "zh", shot_count: int = 0,
                      target_duration_seconds: float = 20,
                      audio_mode: str = "generated", critic: str = "on",
                      camera: dict = None, look: str = "", setting: str = "",
                      scene: str = "", constraints: str = "",
                      material_context: str = "", thought_staging=None, event_locations=None,
                      author_intent=None, cut_before=None, fixed_duration=False, slow_events=None,
                      action_participants=None, event_beats=None, sustained_actions=None, beat_pauses=None,
                      light: str = "follow_image",
                      light_text: str = "") -> dict:
    """Generate from the author's CONFIRMED roles and events.

    Script mode is the locked path of the intake plan: the roles, the
    event list and the global picture fields are the author's word, and
    the model only groups events into shots, spreads the duration and
    writes the English execution mirror. The confirmed text goes to the
    generator's FIRST positional argument - the core's ``**_unused``
    would silently swallow a ``source_script=`` keyword, so this mapping
    is what the intake tests lock in place.
    """
    from mie_craft.script.generator import AssetStoryboardEnhancer

    if not isinstance(roles, list) or not roles:
        raise ValueError("至少要有一个角色")
    if len(roles) > 8:
        raise ValueError("角色太多：最多 8 个")
    if not isinstance(events, list) or not events:
        raise ValueError("至少要有一条事件")
    if len(events) > 200:
        raise ValueError("事件太多：最多 200 条")
    language = language if language in ("zh", "en") else "zh"
    settings = "\n".join(_role_settings_line(number, role)
                         for number, role in enumerate(roles, 1))
    source = "\n".join(_event_line(number, event, len(roles), language)
                       for number, event in enumerate(events, 1))
    if len(source) > 30000:
        raise ValueError("事件稿太长：全文最多 30000 个字符")
    confirmed = _round_trip(source, len(roles), settings, events, language)

    camera = dict(camera or {})
    if (author_intent and not any((fixed_duration, shot_count, constraints, look, scene, light_text))
            and light == "follow_image"
            and not material_context.startswith("只提取作者对镜头连接的要求")
            and not any(d["kind"]=="split" for d in author_intent["directives"])):
        from mie_craft.script.contract import parse_roles
        from .performance import authoring_cues
        rows = [dict(e, **authoring_cues(row)) for e,row in zip(confirmed, events, strict=True)]
        board = dict(version=2, name=name, language=language, roles=parse_roles(len(roles), settings),
                     camera=dict({"framing":"medium_shot","movement":"locked","perspective":"observer"}, **camera),
                     look="", setting=setting, constraints="", source_script=source, execution={},
                     audio_mode=audio_mode, timing_mode="net_v1", shots=[dict(id="scene_01", events=rows, duration_seconds=1)],
                     event_beats=event_beats or {e["id"]:f"b{i}" for i,e in enumerate(rows,1)},
                     sustained_actions=sustained_actions or {}, beat_pauses=beat_pauses or {})
        for field, value in (("event_locations",event_locations), ("thought_staging",thought_staging),
                             ("action_participants",action_participants)):
            if value:
                board[field] = deepcopy(value)
        return dict(_recommended_board(board, author_intent, cut_before or {}, slow_events), events=confirmed)
    keys = [e["id"] for e in confirmed if e["type"] != "dialogue"]
    planner_rules = ("\n分镜 JSON 的 execution.directions 只包含以下动作、出入场事件编号，逐条写英文表演，"
                         "不能漏掉动作，也不能加入台词编号。无动作则使用空对象。编号列表 " + json.dumps(keys))
    if thought_staging:
        planner_rules += ("\n保留已确认的幻想布景与各句光影变化。跳出幻想不继承幻想光效。"
                          "单人幻想以表情转折为主且未指定景别时，优先选 medium_close_up。"
                          "同一内心空间内的情绪转折用表演完成，不拆成独立采样段。")
        material_context += "\n已确认的心声画面及返回现实的安排（对应事件 ID）：" + json.dumps(thought_staging, ensure_ascii=False)
    if event_beats:
        material_context += "\n节拍映射如下。相同节拍内的事件同时发生，不能拆镜或在中间切换景别。" + json.dumps(event_beats)
    if author_intent and not fixed_duration and not shot_count:
        from tela_production.preflight import pacing
        from tela_production.reference_prompt import MAX_SAMPLE_FRAMES
        timeline = dict(timing_mode="net_v1", event_beats=event_beats or {},
                        beat_pauses=beat_pauses or {}, thought_staging=thought_staging or {})
        rows = [dict(row, id=e["id"]) for row, e in zip(events, confirmed, strict=True)]
        timing = pacing(timeline, [{"events": rows}], target_duration_seconds, slow_events=slow_events)
        limit = MAX_SAMPLE_FRAMES / 24
        if slow_events:
            material_context += "\n慢速发言（保留本人的慢速演法，不增写停顿）：" + json.dumps(slow_events)
        if timing["estimated_seconds"] > limit:
            planner_rules += (f"\n单段含续接历史最多建议 {limit:.2f} 秒。按下面的逐拍常规估时，在完整节拍间的自然停顿"
                              "分成尽量少的采样段。不要截断持续动作或用镜内切点代替分段。")
            material_context += "\n逐拍秒数（已含停顿）：" + json.dumps(
                [[b["event_ids"], b["seconds"]] for b in timing["beats"]])
        else:
            planner_rules += "\n整段时长已按节拍核算。同一连续场景优先一段完成，保留作者要求的分幕和切点。"
    if action_participants:
        planner_rules += "\n同一条多人动作在一个连续画面同步执行。画外旁白覆盖同一地点的动作，保持同镜，换地点再切镜。"
    if event_beats:
        planner_rules += ("\n只翻译每个动作本身。每个地点保持在同镜直到换场或需要超过时长上限。不要自行添加定格、"
                          "停留、沉默、口型管理等拍摄指令。无旁白时不需要安排听者闭嘴。execution.setting 只写空间关系和站位，"
                          "灯光单独放 light 和 execution.light，地点留在对应场景。")
    if any(r.get("presence") == "off_screen" for r in roles):
        planner_rules += "\n同一地点同时发生的画外发言和画内反应保留在同一生成镜头，按事件顺序标清每个反应对应的语句。"
    if author_intent:
        material_context += "\n当前有效的作者原话、单独推断的条件和硬切起点：" + json.dumps(
            dict(directives=author_intent["directives"], conditions=author_intent["conditions"],
                 cast_context=_cast_context(author_intent),
                 cut_before=cut_before),ensure_ascii=False)
        planner_rules += "\n只用 directives 作为作者拍法要求，conditions 是推断。cut_before 中的序号是必须另起一镜硬切的全局事件序号，不以镜内景别替代。"
    writer = _StoryboardConnector(_connector(), planner_rules)
    planner = AssetStoryboardEnhancer(writer, timeout=300)
    asset = planner(
        source,                                   # the FIRST argument
        int(shot_count) if shot_count else 0,
        mode="script",
        character_count=len(roles),
        character_settings=settings,
        name=str(name or "新剧本").strip() or "新剧本",
        language=language,
        target_duration_seconds=float(target_duration_seconds or 20),
        audio_mode=audio_mode if audio_mode in ("generated", "reference")
        else "generated",
        camera_framing=str(camera.get("framing") or "medium_shot"),
        camera_movement=str(camera.get("movement") or "locked"),
        camera_perspective=str(camera.get("perspective") or "observer"),
        look=str(look or ""), setting=str(setting or ""),
        scene=str(scene or ""), constraints=str(constraints or ""),
        material_context=material_context,
        thought_staging=thought_staging,
        event_locations=event_locations,
        action_participants=action_participants,
        light=str(light or "follow_image"), light_text=str(light_text or ""),
        critic="off" if author_intent or critic == "off" else "on",
        seed=0)
    asset, profile_notes = writer.complete_cast(asset, author_intent)
    from mie_craft.script.contract import tag_cast
    # The locked source carries literal speech only. Restore performance by
    # verified event ID, independent of any camera regrouping by the planner.
    if any("delivery" in row or "during" in row for row in events):
        from mie_craft.script.contract import validate_v2
        from .performance import authoring_cues
        result = [e for shot in asset["shots"] for e in shot["events"]]
        for actual, original, row in zip(result, confirmed, events, strict=True):
            if any(actual.get(k) != original[k] for k in ("id","character","type","text","language")):
                raise ValueError("分镜改变了对白归属或原文，无法保留表演。")
            actual.update(authoring_cues(row))
        asset = validate_v2(asset)
    if action_participants and asset.get("action_participants") != action_participants:
        raise ValueError("分镜未保留多人动作，请检查本机 Mie Craft 是否已更新。")
    from webapp.services.director import complete_connections
    from .director import bind_cuts, fit_initial_budget
    if cut_before:
        bind_cuts(asset,cut_before)
    if event_beats or author_intent:
        from .beat_edit import apply_board, fill_positions
        event_beats = event_beats or {f"event_{i:03d}":f"b{i}" for i in range(1,len(events)+1)}
        asset = apply_board(asset, event_beats, sustained_actions or {}, beat_pauses or {})
        fill_positions(asset)
        if not cut_before and not shot_count and not constraints and not material_context.startswith("只提取作者对镜头连接的要求"):
            asset = _group_short_visits(asset)
    if not cut_before and not shot_count and action_participants and event_locations:
        asset = _group_narrated_actions(asset)
    complete_connections(asset)
    # The planner can group the same outline differently on every run. Keep
    # the actual boundaries and timing for diagnosis, without recording text.
    from . import story_trace
    story_trace.record("storyboard", "planned", attempt=writer.board_attempt,
                       events_per_shot=[len(s["events"]) for s in asset["shots"]],
                       duration_seconds=[s["duration_seconds"] for s in asset["shots"]])
    from webapp.services.production_review import storyboard_warnings, draft_notes
    if author_intent:
        from mie_craft.script.contract import validate_v2
        from .beat_edit import repair_directions
        repair_directions(asset)
        profile_notes.extend(fit_initial_budget(asset, fixed=fixed_duration, slow_events=slow_events))
        asset = validate_v2(asset)
    notes = storyboard_warnings(asset) if author_intent else draft_notes(planner.warnings)
    return {"json": tag_cast(asset), "notes": notes + profile_notes, "events": confirmed,
            **({"slow_events":slow_events} if slow_events else {}),
            **({"author_intent":author_intent,"cut_before":cut_before} if author_intent else {})}


def _group_short_visits(asset):
    """Default draft only. Avoid a separate sample for each line of one short scene."""
    from webapp.services import director, script_application
    from mie_craft.script import contract
    if asset.get("timing_mode") != "net_v1" or not asset.get("thought_staging"):
        return asset
    visits, previous, starts, kinds = [], None, [], []
    for i, (_, event, place, _, _) in enumerate(script_application._locations(asset), 1):
        key = (place.get("kind", "reality"), place["name"])
        if key != previous:
            visits.append([])
            kinds.append(key[0])
            starts.append(i)
            previous = key
        visits[-1].append(event)
    if len(visits) > 20 or any(contract.estimate_shot_seconds(
            {"events": events}, asset=asset, rate=5.5, beat_seconds=1.2, travel_seconds=2) > 14.9
            for events in visits):
        return asset
    first = {events[0]["id"] for events in visits}
    # A link belongs to its immediate predecessor. A return to an earlier
    # fantasy cannot inherit the picture of the intervening reality shot.
    links = {s["events"][0]["id"]:s.get("connection", {}) for s in asset["shots"]}
    resets = [{"shot":i+1, "connection":{"mode":"hard_cut", "reason":"现实与幻想切换，画面和声音重新开始。"}}
              for i, events in enumerate(visits) if i and kinds[i] != kinds[i-1]
              and links.get(events[0]["id"], {}).get("mode") in ("video_only","audio_video")]
    if not resets and first == set(links):
        return asset
    if any(c["before_event"] in first for s in asset["shots"] for c in s.get("camera_cuts", [])):
        return asset
    try:
        return director.apply(asset, {"starts": starts, "connections": resets})
    except ValueError:
        # Preserve validated planner splits if a cut or duration cannot be represented.
        return asset


def _group_narrated_actions(asset):
    """Keep a short ensemble performance and its narration in the same clip."""
    from mie_craft.script import contract

    voices = {r["id"] for r in asset["roles"] if r["presence"] == "off_screen"}
    if not voices or asset.get("thought_staging"):
        return asset
    clips = []
    place = None
    for shot in asset["shots"]:
        cuts = {cut["before_event"]: cut for cut in shot.get("camera_cuts", [])}
        for event in shot["events"]:
            eid = event["id"]
            if event["type"] == "dialogue" and event["character"] not in voices:
                return asset
            location = asset["event_locations"].get(eid, {}).get("name", place)
            if not location:
                return asset
            if location != place:
                place = location
                clips.append({"id": f"scene_{len(clips)+1:02d}", "events": []})
            clip = clips[-1]
            if eid in cuts:
                if not clip["events"]:
                    return asset  # preserve an explicit cut across locations
                clip.setdefault("camera_cuts", []).append(cuts[eid])
            clip["events"].append(event)
    if [s["events"] for s in clips] == [s["events"] for s in asset["shots"]]:
        return asset
    links = {s["events"][0]["id"]: s["connection"] for s in asset["shots"] if "connection" in s}
    for clip in clips:
        events = clip["events"]
        if events[0]["id"] in links:
            clip["connection"] = links[events[0]["id"]]
        if not (any(e["id"] in asset["action_participants"] for e in events)
                and any(e["type"] == "dialogue" for e in events)):
            return asset
        clip["duration_seconds"] = max(1, contract.estimate_shot_seconds(clip))
    candidate = {**asset, "shots": clips}
    try:
        contract.allocate_frames(candidate)
    except ValueError:
        return asset  # long acts may require multiple clips
    return contract.validate_v2(candidate)


# --------------------------------------------------------------------------- #
# character / scene field drafts (the auto save nodes' semantics)
# --------------------------------------------------------------------------- #

_SCENE_DESCRIPTION_HINT = (
    "Describe the PLACE in one paragraph (60-100 words, English): the "
    "space, its key furniture/objects, the lighting, and the atmosphere. "
    "State spatial facts an image reference must preserve (what stands "
    "where). Output only the description, no preamble."
)

PORTRAIT_DETAILS = (
    "For clothing and accessories, name the pieces actually worn, in positive terms. "
    "Include their materials, colors and placement. For a one-sided accessory "
    "use the character's own left or right, independent of the viewer or pose. "
    "Check all available views or author notes. In a turnaround, reason about each view "
    "separately before merging. For a front view, viewer-right is the wearer's left; "
    "for a back view, viewer-right is the wearer's right. A repeated item on the same "
    "anatomical side across views is one item. Only describe a pair if both are "
    "visible together in one view or confirmed by the author. If uncertain omit side or count. "
    "If the side is unclear, leave it unspecified. "
    "Do not list absent items or describe the opposite side as bare."
)

# The generic reference captioner also covers scenery and requests an explicit
# absence of clothing. A portrait is reused across scenes and needs positive facts.
_CHARACTER_IMAGE_HINT = (
    "Write a reusable English portrait of the named character from the reference. "
    "Combine turnaround views of the same character into one description. Start with "
    "a noun phrase giving species, apparent age, build, colors, face and distinguishing "
    "features. Then describe wardrobe and accessories in short complete sentences. "
    "Exclude poses, actions, props being held, background, lighting, layout and camera. "
    "Aim for 300-380 characters TOTAL, including spaces. Use one compact noun phrase "
    "with all key colors and facial markings, one short sentence for clothes, and "
    "one for distinguishing accessories. Reserve room for their colors and exact "
    "placement before minor tailoring details. For an animal use its species and age, "
    "not human role nouns. Name the visible color of each accessory alongside its material. "
    "Give each one-sided accessory its own short sentence, separate from bows, "
    "clothing or other items. State the wearer's own side and exact anatomical "
    "attachment point if clear, using the species' limb name where appropriate. "
    "Output only the portrait, without tags or directions."
)

_CHARACTER_TEXT_HINT = (
    "Describe the CHARACTER in one English paragraph of up to 420 characters: "
    "age build, hair, clothing, and the impression they give. Output "
    "only the description, no preamble."
)

_VOICE_SYSTEM = (
    "You write one-line English voice (timbre) descriptors for video "
    "characters, in the exact style: 'adult female, clear and slightly "
    "warm timbre, low-mid register, unhurried pace'. Given a character "
    "name and their appearance description, infer the most plausible "
    "voice (age, gender, register, pace, texture). You CANNOT hear any "
    "audio — this is a draft from the name and appearance only, and the "
    "user will edit it after hearing their sample. Output ONLY the one "
    "descriptor sentence, at most 200 characters, no quotes, no "
    "explanation."
)

_AMBIENCE_SYSTEM = (
    "You write one-line English ambience (room tone) descriptors for "
    "video scenes, in the exact style: 'Quiet room tone, faint clock "
    "ticking'. Given the scene description, infer the background sound "
    "of the place with no people and no music. Output ONLY the one "
    "descriptor line, at most %d characters, no quotes, no explanation."
    % AMBIENCE_MAX_CHARS
)


def _clean(text: str, limit: int) -> str:
    """Collapse whitespace, trim at the last sentence end inside the cap."""
    body = " ".join(str(text or "").split())
    if len(body) <= limit:
        return body
    window = body[:limit]
    cut = max(window.rfind(". "), window.rfind(".…"), window.rfind("。"))
    if cut < int(limit * 0.5):
        cut = window.rfind(" ")
    return (window[:cut + 1] if cut >= 0 else window).rstrip()


def _invoke(connector, system: str, user_text: str, image_data_url: str = None,
            max_tokens: int = 2048) -> str:
    content = []
    if image_data_url:
        content.append({"type": "image_url",
                        "image_url": {"url": image_data_url, "detail": "auto"}})
    content.append({"type": "text", "text": user_text})
    reply = connector.invoke([
        {"role": "system", "content": system},
        {"role": "user", "content": content},
    ], max_tokens=max_tokens)
    return " ".join(str(reply or "").split())


def asset_fields(kind: str, name: str, hint: str = "", current: dict = None,
                 image_data_url: str = None) -> dict:
    """Draft the EMPTY fields of one character/scene asset.

    Mirrors the auto save nodes: a filled field is the author's word and
    passes through untouched. With a reference image the description is
    drafted from the image (multimodal call); without one, from the
    name and the author's hint alone.
    """
    kind = "scene" if kind == "scene" else "character"
    current = dict(current or {})
    out = {
        "description": str(current.get("description") or ""),
        "voice": str(current.get("voice") or ""),
        "ambience": str(current.get("ambience") or ""),
    }
    drafted = []
    connector = _connector()
    hint = str(hint or "").strip()

    if not out["description"]:
        if kind == "scene":
            system, task = _SCENE_DESCRIPTION_HINT, "Describe this place for a scene reference image."
        else:
            system, task = _CHARACTER_IMAGE_HINT, "Describe this character for the identity reference image."
        if not image_data_url:
            system = (_CHARACTER_TEXT_HINT if kind == "character"
                      else _SCENE_DESCRIPTION_HINT)
            task = "No reference image is available; draft from the name and notes alone."
        if kind == "character":
            system += "\n" + PORTRAIT_DETAILS
        user_text = "Name: %s\n%s" % (name, task)
        if hint:
            user_text += ("\n\nAuthor notes (facts you must respect; keep the output "
                          "style the system prompt defines): " + hint)
        description = _clean(_invoke(connector, system, user_text,
                                     image_data_url, max_tokens=16384),
                             DESCRIPTION_MAX_CHARS)
        if not description:
            raise ValueError("LLM 返回了空的描述草稿")
        out["description"] = description
        drafted.append("description")

    if kind == "character" and not out["voice"]:
        user_text = "Name: %s\nAppearance: %s" % (name, out["description"][:400])
        if hint:
            user_text += ("\nAuthor voice notes (ground truth from the author, who "
                          "has heard the sample; follow them over your inference): "
                          + hint)
        user_text += "\nDraft the one-line voice descriptor."
        voice = _clean(_invoke(connector, _VOICE_SYSTEM, user_text,
                               max_tokens=512), VOICE_MAX_CHARS)
        if not voice:
            raise ValueError("LLM 返回了空的音色草稿")
        out["voice"] = voice
        drafted.append("voice")

    if kind == "scene" and not out["ambience"]:
        user_text = "Scene: %s" % (out["description"][:400] or name)
        if hint:
            user_text += "\nAuthor notes: " + hint
        ambience = _clean(_invoke(connector, _AMBIENCE_SYSTEM, user_text,
                                  max_tokens=512), AMBIENCE_MAX_CHARS)
        if not ambience:
            raise ValueError("LLM 返回了空的环境音草稿")
        out["ambience"] = ambience
        drafted.append("ambience")

    if kind == "character":
        from mie_craft.assets.identity import extract_identity
        out["identity_en"] = current.get("identity_en") or extract_identity(out["description"])
    return {"drafted": drafted, **out}


# --------------------------------------------------------------------------- #
# the English execution mirror
# --------------------------------------------------------------------------- #

_EXECUTION_SYSTEM = (
    "You write the English EXECUTION MIRROR of a Chinese storyboard. The "
    "mirror is what the video compiler actually reads: the staging, what "
    "is visible, the voice of every character and the action of every "
    "non-dialogue event.\n"
    "Rules:\n"
    "- English only. Use short sentences, one per distinct on-screen reaction.\n"
    "- Output ONE JSON object and nothing else: no prose, no code fence.\n"
    "- voices maps EVERY role id exactly once, using the ids you are given.\n"
    "- directions maps EVERY non-dialogue event id exactly once, using the "
    "ids you are given. Each direction MUST begin with the actor exactly as "
    "the id list writes it, for example \"Character 2 ...\".\n"
    "- Describe only what the source says. Never invent a character, a prop "
    "or a place the source does not mention.\n"
    "- Write directions as positive visual descriptions of what is on "
    "screen. \"Character 2 does not move\" is not a description.\n"
    + _VOICE_STAGING + _CAST_NEUTRAL
)


class ModelReplyError(ValueError):
    """The connector returned no usable JSON object, independent of the author's input."""


def _json_object(text: str) -> dict:
    """The JSON object in a model reply, fences and all."""
    body = str(text or "").strip()
    if body.startswith("```"):
        body = body.split("```", 2)[1] if body.count("```") >= 2 else body
        if body.lower().startswith("json"):
            body = body[4:]
    body = body.strip()
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        raise ModelReplyError("模型没有返回 JSON 对象。")
    try:
        payload = json.loads(body[start:end + 1])
    except ValueError as exc:
        raise ModelReplyError("模型返回的 JSON 解析不了：%s" % exc) from exc
    if not isinstance(payload, dict):
        raise ModelReplyError("模型返回的不是一个 JSON 对象")
    return payload


def _actor_label(role_id: str, roles: list) -> str:
    """How a direction has to open: "Character 2".

    The contract wants the ROLE INDEX in English, not the role id
    ("character_2") and not the role's name ("Claude娘"). The model
    guesses wrong here often enough that the prompt has to spell it
    out.
    """
    for index, role in enumerate(roles, 1):
        if role.get("id") == role_id:
            return "Character %d" % index
    return ""


def _mirror_prompt(script: dict) -> str:
    """The source, laid out so the reply has one obvious shape."""
    roles = script.get("roles") or []
    events = [event for shot in (script.get("shots") or [])
              for event in (shot.get("events") or [])]
    lines = ["Source (Chinese):"]
    for key, label in (("look", "look"), ("setting", "setting")):
        if script.get(key):
            lines.append("%s: %s" % (label, script[key]))
    if script.get("scene"):
        lines.append("scene: %s" % script["scene"])
    if script.get("light") == "custom":
        lines.append("light: %s" % (script.get("light_text") or ""))

    lines.append("")
    lines.append("Roles (id | name | presence | position | voice):")
    for role in roles:
        lines.append("- %s | %s | %s | %s | %s" % (
            role.get("id"), role.get("name"), role.get("presence"),
            role.get("position"), role.get("voice") or ""))

    lines.append("")
    if script.get("character_designs"):
        lines.append("Translate these appearance defaults under character_designs, preserving the exact IDs:")
        lines.append(json.dumps(script["character_designs"], ensure_ascii=False))
    lines.append("Events (id | type | character | text):")
    for event in events:
        lines.append("- %s | %s | %s | %s" % (
            event.get("id"), event.get("type"), event.get("character"),
            event.get("text") or ""))

    actions = [e for e in events if e.get("type") != "dialogue"]
    if actions:
        subjects = {}
        if script.get("action_participants"):
            from mie_craft.script.contract import shared_subjects
            subjects = shared_subjects(script, actions)
        lines.append("")
        lines.append("Directions are required for these events, and each one "
                     "has to OPEN with the exact words given here:")
        for event in actions:
            label = subjects.get(event.get("id")) or _actor_label(event.get("character"), roles)
            lines.append("- %s: must start with %r, then say what is on screen"
                         % (event.get("id"), label + " "))
            actors = script.get("action_participants", {}).get(event.get("id"))
            if actors:
                lines.append("  Same beat. Give each distinct reaction its own sentence. Participants: " +
                             ", ".join(_actor_label(a, roles) for a in actors))

    shape = {
        "look": "...",
        "setting": "...",
        "visible_state": "...",
        "voices": {role.get("id"): "..." for role in roles},
        "directions": {event.get("id"): "%s ..." % _actor_label(
            event.get("character"), roles)
                       for event in actions},
    }
    if script.get("character_designs"):
        shape["character_designs"] = dict.fromkeys(script["character_designs"], "...")
    if script.get("scene"):
        shape["scene"] = "..."
    if script.get("light") == "custom":
        shape["light"] = "..."

    lines.append("")
    lines.append("Output JSON with exactly this shape (fill in every value):")
    lines.append(json.dumps(shape, ensure_ascii=False, indent=2))
    return "\n".join(lines)


def execution_mirror(script: dict, attempts: int = 3) -> dict:
    """Rewrite ONLY the English mirror, from the Chinese source.

    The mirror is the text the compiler reads. When the Chinese source
    moves, the mirror has to follow - but it is written by hand (or by a
    model) and is never overwritten behind the author's back. This is
    the explicit action that brings it back in step, and it touches
    nothing else in the script.

    The contract is the judge, and it is strict: a direction has to
    open with "Character 2", a voice has to be a bare phrase, and so
    on. A model misses those often enough that the mistake is fed back
    to it and the answer is asked for again - the same thing the
    storyboard enhancer does.
    """
    from mie_craft.script import contract

    connector = _connector()
    prompt = _mirror_prompt(script)
    complaint = ""
    for _ in range(max(1, int(attempts))):
        reply = _invoke(connector, _EXECUTION_SYSTEM, prompt,
                        max_tokens=8192)
        try:
            proposed = _json_object(reply)
        except ValueError as exc:
            complaint = str(exc)
            prompt = (_mirror_prompt(script)
                      + "\n\nYour previous answer could not be used: %s\n"
                        "Answer again, with the JSON only." % complaint)
            continue
        try:
            _check_mirror(script, proposed, contract)
        except ValueError as exc:
            complaint = str(exc)
            prompt = (_mirror_prompt(script)
                      + "\n\nYour previous answer was rejected: %s\n"
                        "Fix exactly that and answer again, with the JSON only."
                      % complaint)
            continue
        contract.tag_cast(dict(roles=script["roles"], execution=proposed))
        prior = deepcopy(script.get("execution") or {})
        contract.tag_cast(dict(roles=script["roles"], execution=prior))
        return {"execution": proposed, "diff": execution_diff(prior, proposed)}
    raise ValueError("生成的执行描述不符合契约：%s" % complaint)


def _check_mirror(script: dict, proposed: dict, contract) -> None:
    """The contract's opinion on a proposed mirror."""
    candidate = dict(script)
    candidate["execution"] = proposed
    events = [event for shot in (script.get("shots") or [])
              for event in (shot.get("events") or [])]
    validator = getattr(contract, "_validate_execution", None)
    try:
        if validator is not None:
            validator(candidate, events)
        else:
            contract.validate_v2(candidate, _check_timing=False)
        versions.check_storyboard_execution(candidate)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc


def execution_diff(before: dict, after: dict) -> list:
    """What changed between two mirrors, field by field.

    The author reviews this before the new text replaces the old one:
    the mirror is theirs, and a silent rewrite would throw away a
    hand-written direction.
    """
    rows = []
    for key in ("look", "setting", "visible_state", "scene", "light"):
        old, new = str(before.get(key) or ""), str(after.get(key) or "")
        if old != new:
            rows.append({"field": key, "before": old, "after": new})
    for key in ("voices", "directions", "character_designs"):
        old_map = before.get(key) or {}
        new_map = after.get(key) or {}
        for name in sorted(set(old_map) | set(new_map)):
            old, new = str(old_map.get(name) or ""), str(new_map.get(name) or "")
            if old != new:
                rows.append({"field": "%s.%s" % (key, name),
                             "before": old, "after": new})
    return rows
