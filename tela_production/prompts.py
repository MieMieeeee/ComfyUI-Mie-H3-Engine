"""Compile directions and literal dialogue from events, never from an old prompt."""
from __future__ import annotations

import re

from . import staging
from .reference_prompt import HEADERS, VOCAL, retention, sentence, check_compiled
from .speech import VOICEOVER, audible, offscreen_name, speech_mode, vocal_order
from .reference_prompt import animal_cast, animal_blocking, cast_location, scoped_light

_RESERVED = re.compile(r"<\s*(?:/?d\s*>|Picture\b|Audio\b|Subject\b|Video\b)|\(S\d+\)|\[Shot \d+\]", re.I)
_CHARACTER = re.compile(r"\bCharacter\s+(\d+)\b", re.I)
_FACING = re.compile(
    r"<Character (\d+)> (?:turns? (?:to face|towards?)|faces) <Character (\d+)>\.?", re.I)


def _held_facing(prev, who, script, visible, role_ids):
    """Only carry an unambiguous completed turn. Never infer the addressee from dialogue."""
    from mie_craft.script.contract import character_refs
    if prev["type"] != "action" or prev["character"] != who:
        return None
    key = prev["id"]
    if (script.get("action_participants", {}).get(key, [who]) != [who]
            or key in script.get("sustained_actions", {})):
        return None
    raw = script["execution"]["directions"].get(key, "")
    match = _FACING.fullmatch(character_refs(raw.strip()))
    if match and role_ids.get(match[1]) == who:
        target = role_ids.get(match[2])
        if target != who and target in visible:
            return target


def _plain(text, label):
    if (not isinstance(text, str) or not text.strip() or _RESERVED.search(text)
            or any(row.strip() in (*HEADERS, "Do not include:", "integrated_multimodal_description:")
                   for row in text.splitlines())):
        raise ValueError(f"{label}: empty text or embedded production tags")
    return text


def _narrated_order(events, beats, cuts, roles, visible, script):
    """Reorder only silent visual actions within one narrated beat and camera."""
    ordered = list(events)
    for i, line in enumerate(events):
        eid = line["id"]
        if line["type"] != "dialogue" or eid not in beats:
            continue
        if speech_mode(line, roles[line["character"]], visible[eid], script) not in ("narration", "offscreen"):
            continue
        j = i + 1
        while j < len(events):
            action = events[j]
            if (action["id"] in cuts or beats.get(action["id"]) != beats[eid]
                    or action["type"] != "action" or audible(action, script)):
                break
            j += 1
        if j > i+1:
            ordered[i:j] = [*events[i+1:j], line]
    return ordered


def _pair_direction(pair, subjects, visible):
    if not isinstance(pair, dict):
        return ""
    left, right = pair.get("left"), pair.get("right")
    if (left == right or not all(isinstance(role, str) and role in visible and role in subjects
                                 for role in (left, right))):
        return ""
    a, b = f"{subjects[left]} on screen left", f"{subjects[right]} on screen right"
    if pair.get("behind") == "right":
        return f"Frame {b} just behind {a}, both faces visible. "
    link = " just behind " if pair.get("behind") == "left" else " and "
    return f"Frame {a}{link}{b}, both faces visible. "


def compile_prompt(script, act, scene, shots, portraits, voices, scenery, video, context,
                   entering, visible_at_line, *, cards=None, notes=None, multi_scene=False, inherited=()):
    cards = cards or {}
    notes = [] if notes is None else notes
    referenced = bool(portraits or scenery or video or voices)
    events = [e for shot in shots for e in shot["events"]]
    execution = script["execution"]
    present = act["present"]
    cards = {r:dict(c) for r,c in cards.items()}
    figures = {r:pos for r,pos in scene.get("figures", {}).items() if r not in portraits}
    if figures and ("composition" not in scenery or set(figures) - (set(present) - entering)):
        raise ValueError(f"{act['id']}: 构图人物必须在开场可见并有对应的构图图")
    anchored = [r for r in present if r in portraits or r in figures]
    subjects = {}
    # Keep unanchored speakers stable across cuts, even when the visible order changes.
    labels = {r["id"]: f"Character {i}" for i, r in enumerate(script["roles"], 1)}
    for role in present:
        if role in anchored:
            subjects[role] = f"<Subject {anchored.index(role)+1}>"
            continue
        subjects[role] = labels[role]
    animals = animal_cast(cards, present)
    speakers = dict(subjects)
    roles = {role["id"]: role for role in script["roles"]}
    speaker_map = vocal_order(events, script)
    unseen = [r for r in speaker_map if r not in subjects]
    for i, role in enumerate(unseen, 1):
        speakers[role] = offscreen_name(roles[role], i if len(unseen) > 1 else None, cards.get(role, {}))
    role_ids = {str(i): r["id"] for i, r in enumerate(script["roles"], 1)}

    def direction(text, key, targets=None):
        from mie_craft.script.contract import character_refs
        def local_name(match):
            role = role_ids.get(match[1])
            if role not in speakers or (targets is not None and role not in targets):
                raise ValueError(f"{act['id']}.{key}: {match[0]} not declared here")
            return speakers[role]
        return _CHARACTER.sub(local_name, character_refs(_plain(text, key), len(roles), legacy=True))

    prompt = []
    names = {r["name"]: "Character " + str(i) for i, r in enumerate(script["roles"], 1)}
    meals = {e["id"]: script.get("action_participants", {}).get(e["id"], [e["character"]])
             for shot in shots for e in shot["events"]
              if e["type"] == "action" and staging.MEAL.search(e["text"] + " " + execution["directions"].get(e["id"], ""))
             }
    eating = {rid for diners in meals.values() for rid in diners}
    look = scene.get("style_en") or execution.get("look")
    style = sentence(direction(look, "look")) if look else (
        "Match the visual medium, proportions and rendering style of the visual references."
        if referenced else "Consistent cinematic staging with natural motion and coherent lighting.")
    light = script.get("light", "follow_image")
    lighting = scene.get("lighting_en")
    if lighting:
        lighting = sentence(direction(lighting, "lighting_en"))
    elif multi_scene and light == "custom":
        matched = scoped_light(script, scene, execution.get("light"))
        if matched and "scene" not in scenery:
            lighting = sentence(direction(matched, "light"))
            notes.append("光照按逐场地名及中英文分句顺序匹配，请核对本幕时间与灯光。")
        else:
            notes.append("自定义光照覆盖多个场景，本幕仅使用地点描述或场景图中的光照。请复核分场时间和灯光。")
    elif "scene" not in scenery and light != "follow_image" and scene["kind"] != "fantasy":
        from mie_craft.script.contract import LIGHT_PROMPTS
        cue = execution.get("light") if light == "custom" else LIGHT_PROMPTS.get(light)
        lighting = sentence(direction(cue, "light"))
    place = scene.get("description") or ("the setting shown in the environment reference"
                                         if "scene" in scenery else scene["name"])
    if not scene.get("description") and place == "现实":
        place = "the current setting"
    setting = "Subjective fantasy" if scene["kind"] == "fantasy" else "Location"
    location = sentence(f"{setting}: {direction(place, scene['id'])}")
    if animals or figures:
        location = cast_location(location, subjects.values())
    prompt.append("subject_definitions:" if referenced else "integrated_multimodal_description:")
    for role, subject in subjects.items():
        if role in portraits:
            card = cards.get(role, {})
            identity = f"<Picture {portraits[role]}> defines {subject}"
            if card.get("identity_en"):
                identity += ", " + direction(card["identity_en"], role).rstrip(".")
            else:
                notes.append(f"{subject} 缺少英文身份说明，按肖像参考保留外观。")
            identity += ". Preserve the exact species, face, outfit and proportions shown"
        elif role in figures:
            locator = direction(figures[role], role).rstrip(".")
            identity = f"{subject} is the figure {locator} in <Picture {scenery['composition']}>"
            if cards.get(role, {}).get("identity_en"):
                identity += ", " + direction(cards[role]["identity_en"], role).rstrip(".")
        else:
            name = next(r["name"] for r in script["roles"] if r["id"] == role)
            design = (cards.get(role, {}).get("identity_en")
                      or (names[name] if staging.HAN.search(name) else name))
            description = direction(design, role)
            identity = subject if description == subject else f"{subject}: {description.rstrip('.')}"
        position = None if role in entering or role in inherited else act.get("blocking_en", {}).get(role) or act["blocking"].get(role)
        if position:
            position = staging.translate(position, names, f"{act['id']}.{role}")
            if animals:
                position = animal_blocking(position, notes, role)
            identity += f". Opening position: {direction(position, role)}"
        prompt.append(sentence(identity))
    if "scene" in scenery:
        prompt.append(f"<Picture {scenery['scene']}> supplies the environment only.")
    if "composition" in scenery:
        intent = (" and supplies the appearance of " + " and ".join(subjects[r] for r in figures)) if figures else ""
        prompt.append(f"<Picture {scenery['composition']}> sets framing, positions and relative scale{intent}.")
    if entering:
        prompt.append("Absent until entry: " + ", ".join(subjects[r] for r in present if r in entering) + ".")
    if present and not any(e["type"] in ("enter", "exit") for s in shots for e in s["events"]):
        prompt.append("Keep only " + " and ".join(subjects.values()) + " in frame, one of each.")
    if video:
        prompt.append("<Video 1> provides visual motion only.")
    for role in unseen:
        prompt.append(f"Keep {speakers[role]} entirely off screen.")
    for role, slot in voices.items():
        prompt.append(f"<Audio {slot}> is the voice-timbre reference for {speakers[role]} (S{speaker_map[role]}).")
        desc = cards.get(role, {}).get("timbre_en")
        if desc:
            prompt.append(sentence(f"Voice quality for {speakers[role]}: {direction(desc, role)}"))
        else:
            notes.append(f"Audio {slot} 缺少英文声线描述，仅按所选音频确定音色。")
            prompt.append(f"Keep the pitch, accent and vocal texture of <Audio {slot}> across every assigned line.")
    if voices:
        prompt.append("Use samples for timbre only. Never repeat their words.")
    if referenced:
        prompt.append("summary:")
        task = ["reference generation"]
        if context:
            task.append("audio reuse" if act["transition"] == "audio_only" else "video continuation")
        if voices:
            task.append("audio reference")
        count = sum(e["type"] == "dialogue" for e in events)
        brief = "Show " + (" and ".join(subjects.values()) or "the setting")
        if video and not portraits and not scenery:
            brief = "Transfer the referenced motion to this scene"
        if count:
            brief += f" with {count} spoken line{'s' if count > 1 else ''} in the specified order."
        else:
            brief += " without dialogue."
        if speaker_map:
            brief += " First heard in order: " + ", ".join(
                speakers[r] + (f" with the timbre of <Audio {voices[r]}>" if r in voices else "")
                for r in speaker_map) + "."
        prompt.append("[" + " + ".join(task) + "] " + brief + " " + location)
        prompt.append("retention_analysis:")
        prompt.extend(retention(subjects, voices, scenery, video, entering, speakers, figures))
        prompt.append("detailed_description:")
    prompt.append(style)
    if animals:
        prompt.append("Preserve the on-screen animal anatomy and appearance of " +
                      " and ".join(subjects.values()) + ".")
    if not referenced:
        prompt.append(location)
    if lighting:
        prompt.append(lighting)
    if scene["kind"] == "fantasy":
        prompt.append("Stay entirely inside this imagined space. Follow the described lighting and visual cues in order.")
    if context:
        if act["transition"] == "audio_only":
            prompt.append(f"First {context} frames: continue only the previous sound over a fresh view of this scene. "
                          "Begin the new action and dialogue after that overlap.")
        elif act["transition"] == "audio_video":
            prompt.append(f"First {context} frames: continue the previous image and soundtrack. "
                          "Begin the new action and dialogue after that overlap.")
        else:
            prompt.append(f"First {context} frames: continue the previous image without speech. "
                          "Begin the new action and dialogue after that overlap.")
    lines = []
    camera = script["camera"]
    n, previous_stage = 0, None
    beats = script.get("event_beats", {})
    spans = script.get("sustained_actions", {})
    pauses = script.get("beat_pauses", {})
    all_events = [e for s in script["shots"] for e in s["events"]]
    seq = {e["id"]: i for i, e in enumerate(all_events)}
    starts, ends = {}, {}
    for event in all_events:
        k = event["id"]
        if k in beats:
            starts.setdefault(beats[k], k)
            ends[beats[k]] = k

    def finish(key):
        beat = beats.get(key)
        if pauses.get(beat) and display_ends[beat] == key:
            prompt.append(f"Hold for {pauses[beat]:g} seconds without new speech. Keep the preceding speech at normal speed.")

    paired = {}
    by_beat = {beats[e["id"]]: e for e in events if e["type"] == "dialogue" and e["id"] in beats}
    for e in events:
        eid = e["id"]
        line = by_beat.get(beats.get(eid))
        if e["type"] != "action" or not line:
            continue
        acting = script.get("action_participants", {}).get(eid, [e["character"]])
        if line["character"] not in acting:
            if VOCAL.search(e["text"] + " " + execution["directions"].get(eid, "")):
                raise ValueError(f"{act['id']}.{eid} 发声动作与他人的对白同拍，请并入本人发言。")
            continue
        # A short performance by the speaker belongs inside that utterance.
        # Leave shared actions and ongoing business on their own timeline.
        if (len(acting) == 1 and eid not in spans and line["character"] in visible_at_line[line["id"]]
                and seq[ends[beats[eid]]] - seq[starts[beats[eid]]] == 1
                and script.get("thought_staging", {}).get(line["id"], {}).get("mode") != "voiceover"):
            paired[line["id"]] = e
    folded = {e["id"] for e in paired.values()}

    def two_shot_subjects(rows, index, cuts, visible):
        """Use the participants of this cut, never infer screen sides or alter timing."""
        event = rows[index]
        eid, who = event["id"], event["character"]
        if len(visible) <= 2 or who not in visible or who not in subjects:
            return None
        line = event
        if event["type"] == "action":
            actors = script.get("action_participants", {}).get(eid, [who])
            if len(actors) == 2 and actors[0] != actors[1] and all(a in visible and a in subjects for a in actors):
                return subjects[actors[0]], subjects[actors[1]]
            if actors != [who] or eid in spans:
                return None
            if index + 1 == len(rows) or rows[index + 1]["type"] != "dialogue":
                target = _held_facing(event, who, script, visible, role_ids)
                return (subjects[who], subjects[target]) if target in subjects else None
            line = rows[index + 1]
            beat = beats.get(eid)
            if line["character"] != who or line["id"] in cuts or (ends.get(beat) == eid and pauses.get(beat)):
                return None
        if line["type"] != "dialogue" or line["id"] in script.get("thought_staging", {}):
            return None
        target = act.get("listeners", {}).get(line["id"])
        if target == who or target not in visible or target not in subjects:
            return None
        # An explicit third role in the action makes the framing ambiguous.
        if event is not line:
            refs = _CHARACTER.findall(execution["directions"].get(eid, ""))
            if any(role_ids.get(slot) not in (who, target) for slot in refs):
                return None
        return subjects[who], subjects[target]

    display_ends = dict(ends)
    following = {e["id"]: nxt for e, nxt in zip(events, events[1:])}
    vocal_actions = {e["id"] for e in events if audible(e, script) and e["id"] not in folded}
    emitted_beats = set()
    in_frame = set(present) - set(entering)
    for shot_index, shot in enumerate(shots):
        composition = ""
        cuts = {c["before_event"]: c["framing"] for c in shot.get("camera_cuts", [])}
        ordered = [e["id"] for e in shot["events"][1:] if e["id"] in cuts]
        if list(cuts) != ordered or len(cuts) != len(shot.get("camera_cuts", [])):
            raise ValueError(f"{shot['id']}.camera_cuts: invalid event order")
        # Two consecutive dialogue shots can share one uninterrupted camera.
        # Keep actual camera cuts, returns to the default view and staged thoughts.
        previous = shots[shot_index-1] if shot_index else None
        handoff = (previous and not previous.get("camera_cuts")
                   and all(row["type"] == "dialogue" and row["id"] not in script.get("thought_staging", {})
                           for row in (previous["events"][-1], shot["events"][0])))
        ordered_events = _narrated_order(shot["events"], beats, cuts, roles, visible_at_line, script)
        for original, displayed in zip(shot["events"], ordered_events):
            key = original["id"]
            if key in beats and ends[beats[key]] == key:
                display_ends[beats[key]] = displayed["id"]
        for i, event in enumerate(ordered_events):
            eid, who = event["id"], event["character"]
            boundary = shot["events"][i]["id"]
            original = shot["events"][i]
            if cuts.get(boundary) == "two_shot":
                composition = _pair_direction(act.get("shot_pairs", {}).get(boundary), subjects, in_frame)
            if original["type"] == "enter":
                in_frame.add(original["character"])
            elif original["type"] == "exit":
                in_frame.discard(original["character"])
            if (not i and not handoff) or boundary in cuts:
                n += 1
                framing, movement, view = staging.opening(camera, scene)
                framing = cuts.get(boundary, framing).replace("_", " ")
                if (cuts and framing in ("medium close up", "close up")
                        and event["type"] == "dialogue" and who in subjects
                        and speech_mode(event, roles[who], visible_at_line[eid], script) == "onscreen"):
                    framing += f" of {subjects[who]}"
                elif cuts.get(boundary) == "two_shot" and not composition:
                    duo = two_shot_subjects(shot["events"], i, cuts, in_frame)
                    if duo:
                        framing += f" of {duo[0]} and {duo[1]}"
                movement = movement.replace("_", " ")
                view = view.replace("_", " ")
                prompt.append(f"[Shot {n}] {framing}, {movement} camera, {view} viewpoint.")
                if referenced and n == 1 and "scene" not in scenery:
                    prompt.append(location)
            beat = beats.get(eid)
            prefix = ""
            if beat:
                if not i:
                    for start, end in spans.items():
                        if seq[start] < seq[boundary] <= seq[ends[beats[end]]]:
                            prompt.append("Already in progress: " + direction(execution["directions"][start], start))
            if eid in folded:
                continue
            if beat:
                if beat in emitted_beats:
                    prefix = "At the same time, "
                elif starts[beat] != shot["events"][0]["id"]:
                    prefix = "Next, "
                emitted_beats.add(beat)
            # The opening action may be folded into the line on the same beat.
            if composition:
                prefix += composition
                composition = ""
            if event["type"] != "dialogue":
                action = direction(execution["directions"].get(eid, event["text"]), eid)
                actors = script.get("action_participants", {}).get(eid, [who])
                # Preserve individual assignments instead of prefixing a second
                # collective subject when a narrated action already names everyone.
                assigned = act["offscreen_speakers"] and all(subjects[r] in action for r in actors)
                if len(actors) > 1 and not assigned:
                    people = " and ".join(subjects[r] for r in actors)
                    action = f"{people} simultaneously: {action}"
                elif event["type"] in ("enter", "exit"):
                    action = f"{subjects[who]} {event['type']}s the frame: {action}"
                elif subjects[who] not in action:
                    action = f"{subjects[who]}: {action}"
                if eid in vocal_actions:
                    subject = subjects[who]
                    if not action.startswith(subject):
                        action = f"{subject}: {action}"
                    action = action.replace(subject, f"{subject} (S{speaker_map[who]})", 1)
                prompt.append(prefix + action)
                if eid in spans and beats[spans[eid]] != beat:
                    endpoint = ends[beats[spans[eid]]]
                    through = all_events[seq[starts[beat]]:seq[endpoint]+1]
                    count = sum(e["type"] == "dialogue" for e in through)
                    if count and through[-1]["type"] == "dialogue":
                        prompt.append(f"This action continues throughout all {count} lines starting with this moment.")
                    else:
                        prompt.append("Keep this action going through the following movements.")
                finish(eid)
                continue
            stage = script.get("thought_staging", {}).get(eid, {})
            visible = visible_at_line[eid]
            mode = speech_mode(event, roles[who], visible, script)
            offscreen = mode != "onscreen"
            if stage.get("mode") == "fantasy" and scene["kind"] != "fantasy":
                raise ValueError(f"{act['id']}.{eid}: fantasy needs its own scene")
            performance = ""
            if stage.get("performance_en") and (beat or stage != previous_stage):
                if beat and not offscreen:
                    performance = direction(stage["performance_en"], eid)
                else:
                    prompt.append(prefix + direction(stage["performance_en"], eid))
                    prefix = "At the same time, " if beat else ""
            if eid in paired:
                action = paired[eid]
                performance = direction(execution["directions"].get(action["id"], action["text"]), action["id"])
                if animals:
                    performance = re.sub(r"\bthe (?:queued|waiting) customers\b", "the queue area",
                                         performance, flags=re.I)
            previous_stage = stage
            actor = speakers[who]
            phrase = f"{actor} (S{speaker_map[who]})"
            slot = voices.get(who)
            if slot:
                phrase += f" using <Audio {slot}>"
            else:
                description = cards.get(who, {}).get("timbre_en") or execution.get("voices", {}).get(who)
                if description:
                    phrase += ", " + direction(description, eid).rstrip(".") + ","
            lang = {"zh": "Chinese", "en": "English"}.get(event.get("language", script["language"]))
            if not lang:
                raise ValueError(f"{eid}: unsupported language")
            text = _plain(event["text"], eid)
            # State the speaker first, then give each listener just one mouth cue.
            active = {rid for key, people in meals.items() if seq[key] < seq[eid] for rid in people}
            if beat:
                active = {rid for k, people in meals.items() if k in beats
                          and seq[starts[beats[k]]] <= seq[eid] <= seq[ends[beats[spans.get(k,k)]]]
                          for rid in people}
            others = [r for r in visible if offscreen or r != who]
            listeners = [subjects[r] for r in others if r not in active]
            diners = [subjects[r] for r in others if r in active]
            listener = act.get("listeners", {}).get(eid)
            if mode == "offscreen":
                phrase += " speaks from off-screen"
            elif offscreen:
                if mode == "internal":
                    phrase += " as an internal off-screen voice"
                phrase += " " + VOICEOVER
            else:
                speech_start = len(phrase)
                phrase += " speaks aloud"
                if performance:
                    action = performance.rstrip(".")
                    action = re.sub(r",? and (?:they )?speaks?(?: with their mouth open)?$", "", action)
                    action = re.sub(r" (?:for the line that follows|while speaking the following line)$", "", action)
                    # Use one sentence for a concurrent performance. A separate
                    # beat stays in event order, including after the closing </d>.
                    action = re.sub(r"^" + re.escape(actor) + r"['’]s ", "their ", action)
                    action = re.sub(r"\s+as " + re.escape(actor) + r" opens (?:their|her|his) mouth$", "", action)
                    if action.startswith(actor + " gives ") and " and " not in action and "." not in action:
                        action = "giving " + action[len(actor + " gives "):]
                    if action.startswith(actor + " lowers their voice"):
                        rest = action[len(actor + " lowers their voice"):].lstrip(", ").removeprefix("and ")
                        phrase = phrase.removesuffix(" aloud") + " softly, keeping the original pitch and timbre"
                        if rest:
                            phrase += " while " + re.sub(r"\b(smiles|leans|forms)\b", lambda m: {
                                "smiles":"smiling", "leans":"leaning", "forms":"forming"}[m[0]], rest)
                    elif action.startswith(actor + " "):
                        # Coordinate predicates instead of trying to inflect arbitrary verbs.
                        phrase += " and simultaneously " + action[len(actor) + 1:]
                    elif action.startswith("speaking with "):
                        phrase += action[len("speaking"):]
                    else:
                        phrase += " while " + action
            if "delivery" in event or "during" in event:
                from mie_craft.script.contract import speech_cues
                cues = speech_cues(event)
                if "delivery" in cues and "during" in cues:
                    tone_key = cues["delivery"]["en"].strip(" .").casefold()
                    motion_key = cues["during"]["en"].strip(" .").casefold()
                    if (sorted(motion_key.split()) == sorted(tone_key.split())
                            or motion_key.startswith(tone_key + " and ")):
                        del cues["delivery"]
                    elif tone_key.endswith("ly") and motion_key.endswith(" " + tone_key):
                        cues["during"] = dict(cues["during"], en=motion_key.removesuffix(" " + tone_key))
                if "delivery" in cues:
                    tone = _plain(cues["delivery"]["en"], eid).rstrip(".")
                    tone = re.sub(r"\b(?:lower(?:s|ing)? (?:their|her|his|the) voice|in a lowered voice)\b",
                                  "softly", tone, flags=re.I)
                    tone = re.sub(r"^lowering (?:the |their |her |his )?volume\b", "softly", tone, flags=re.I)
                    tone = re.sub(r"^softly and speaking ", "softly ", tone, flags=re.I)
                    tone = re.sub(r"^softly and (laughing|chuckling)$", "softly with amusement", tone, flags=re.I)
                    if not offscreen:
                        phrase = phrase.replace(" speaks aloud", " speaks", 1)
                    tone = re.sub(r"^(?:speaking|saying|rebutting|answering|replying|asking)\s+", "", tone, flags=re.I)
                    if re.match(r"^[a-z]+ing\b", tone, re.I):
                        tone = "while " + tone
                    phrase += " " + tone + ", keeping the original pitch and timbre"
                if "during" in cues:
                    if offscreen or performance:
                        raise ValueError(f"{eid} 同步动作仅由出镜说话人表演一次，请检查重复的动作或幻想表演。")
                    motion = _plain(cues["during"]["en"], eid).rstrip(".")
                    targets = set(visible) - {who}
                    if "<Character " not in motion:
                        # Old assets sometimes translated the target literally. Trust
                        # only a unique name in the source, never infer sex from a photo.
                        def participant(m):
                            titles = {"customer": "顾客", "clerk": "店员", "worker": "工人"}
                            options = [rid for rid in targets if roles[rid]["name"] in cues["during"]["text"]]
                            if not options:
                                title = m[1].lower()
                                options = [rid for rid in targets if roles[rid]["name"].lower() in (title, titles.get(title))]
                            if len(options) != 1:
                                raise ValueError(f"{eid} 同步动作指向不明确，请使用 <Character N> 指定在场对象。")
                            return f"<Character {list(roles).index(options[0])+1}>"
                        motion = re.sub(r"\bthe (customer|clerk|worker|woman|man|girl|boy)\b", participant, motion, flags=re.I)
                    motion = direction(motion, eid, targets)
                    phrase += " while " + motion.removeprefix("while ")
            if (i and not offscreen and not stage and not performance and not event.get("during")
                    and eid not in paired and boundary not in cuts and eid == boundary
                    and ordered_events[i-1] == shot["events"][i-1]
                    and (not beat or beats.get(ordered_events[i-1]["id"]) != beat)):
                target = _held_facing(ordered_events[i-1], who, script, visible, role_ids)
                if target and (not listener or target == listener):
                    phrase += f" while still facing {subjects[target]}"
            if mode != "offscreen" and not offscreen and not stage and listener != who and listener in visible:
                speech = phrase[speech_start:].replace(" speaks", f" speaks to {subjects[listener]}", 1)
                phrase = phrase[:speech_start] + speech
            if stage.get("scene_shift_en"):
                shift = direction(stage["scene_shift_en"], eid).rstrip(".")
                if prefix and shift.startswith(("The ", "A ", "An ")):
                    shift = shift[0].lower() + shift[1:]
                prompt.append(prefix + shift + " as the following line is spoken.")
                prefix = ""
            spoken = f"{phrase}: <d>[{lang}] {text}</d>"
            closed = " and ".join(f"{s}'s lips remain completely closed" for s in listeners)
            if not offscreen:
                spoken += f" {actor}'s lips move naturally with this line."
                if closed:
                    spoken += f" During this line, {closed}."
                nxt = following.get(eid)
                mouth_action = (nxt and nxt["character"] == who and nxt["type"] == "action"
                                and (nxt["id"] in vocal_actions or re.search(
                                    r"嘴|笑|吃|喝|mouth|lips|laugh|chew|drink|bite", nxt["text"] + " " +
                                    execution["directions"].get(nxt["id"], ""), re.I)))
                if not mouth_action:
                    spoken += f" After speaking, {actor} closes their mouth."
            prompt.append(prefix + spoken)
            if offscreen and closed:
                prompt.append(f"While this line is spoken, {closed}.")
            if diners:
                prompt.append(" and ".join(diners) + " keep their lips together between bites or sips, without speaking or lip-syncing to this line.")
            lines.append(dict(event_id=eid, role_id=who, text=text, offscreen=offscreen,
                              owner=actor, speaker=speaker_map[who], mode=mode,
                              **{k:event[k]["text"] for k in ("during","delivery") if k in event},
                              picture=portraits.get(who, scenery.get("composition") if who in figures else None), audio=slot))
            finish(ends[beat] if beat and ends[beat] in folded else eid)
    end_detail = len(prompt)
    prompt.append("overall_soundscape:")
    if scene.get("soundscape_en"):
        prompt.append(sentence(direction(scene["soundscape_en"], "soundscape_en")))
    else:
        prompt.append("Quiet ambient sound matching the setting. Synchronize contact sounds and nonverbal reactions with the depicted actions.")
    if not lines:
        mouths = ("Only the indicated vocal reactions." if vocal_actions else
                  "Natural eating movements only." if eating else "All mouths closed.")
        prompt.append("No speech, no narration, no singing. " + mouths +
                      " Only the natural ambience and action sounds are audible.")
    elif all(line["offscreen"] for line in lines):
        prompt.append("Only the marked off-screen lines contain speech. On-screen actors stay silent.")
    else:
        prompt.append("Speak only marked dialogue, one speaker at a time. "
                      "Only the designated on-screen speaker lip-syncs to each line.")
    prompt.extend(["non_diegetic_music:", direction(scene.get("music_en") or "N/A", "music_en")])
    negatives = ["No additional characters", "no on-screen subtitles", "no captions"]
    if not scene.get("visible_text") and not re.search(r"字幕|文字|招牌|字样|屏显|时间戳|标牌|\b(?:signage|subtitles?|captions?|timestamp|lettering|readable text)\b",
                                                       place + " " + " ".join(e["text"] for e in events if e["type"] != "dialogue"), re.I):
        negatives.append("no visible text or lettering")
    else:
        negatives = ["No additional characters", "no unrequested lettering or captions"]
    if animals:
        negatives.append("no human actors or bystanders")
    prompt.insert(end_detail, ", ".join(negatives) + ".")
    for header in (HEADERS[1:] if referenced else HEADERS[-2:]):
        prompt.insert(prompt.index(header), "")
    staging.verify_language(prompt, act["id"])
    if referenced:
        check_compiled(prompt, act["id"], events, lines, subjects, voices, speaker_map)
    return prompt, lines
