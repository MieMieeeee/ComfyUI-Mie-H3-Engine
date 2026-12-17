"""Local vocal identities, independent of visual positions and optional media slots."""
from __future__ import annotations

import re

VOICEOVER = "says in an off-screen voiceover"
_NARRATOR = re.compile(r"旁白|解说|讲述者|\bnarrator\b|\bnarration\b", re.I)
# Only overt sounds, never a smile or a direction to speak more softly.
_SOUND = re.compile(r"\b(?:laughs|chuckles|scoffs|giggles|sobs|sighs|gasps|"
                    r"(?:gives|lets out) (?:an? )?(?:[\w,-]+ ){0,3}(?:laugh|scoff|chuckle|sigh|gasp))\b", re.I)
_SILENT = re.compile(r"\b(?:silent(?:ly)?|mimes?|without (?:a )?sound|does not)\b", re.I)


def audible(event, script):
    if event["type"] != "action":
        return False
    action = script["execution"]["directions"].get(event["id"], event["text"])
    return bool(_SOUND.search(action) and not _SILENT.search(action))


def vocal_order(events, script):
    order = {}
    for event in events:
        if event["type"] == "dialogue" or audible(event, script):
            if len(script.get("action_participants", {}).get(event["id"], ())) > 1:
                raise ValueError(f"{event['id']}: 请明确共同动作中发声的人物")
            order.setdefault(event["character"], len(order) + 1)
    return order


def offscreen_name(role, number, card):
    suffix = f" {number}" if number else ""
    if _NARRATOR.search(role["name"]):
        return "the off-screen narrator" + suffix
    descriptor = card.get("timbre_en", "").split(",")[0].lower().strip()
    quality = descriptor + " " if re.fullmatch(r"(?:young |adult |elderly )?(?:male|female)", descriptor) else ""
    return f"the unseen {quality}interlocutor{suffix}"


def speech_mode(event, role, visible, script):
    if script.get("thought_staging", {}).get(event["id"], {}).get("mode") == "voiceover":
        return "internal"
    if event["character"] in visible:
        return "onscreen"
    return "narration" if _NARRATOR.search(role["name"]) else "offscreen"


_MARK = re.compile(r"\(S(\d+)\)")
_AUDIO = re.compile(r"<Audio (\d+)>")
_DEF = re.compile(r"^<Audio (\d+)> is the voice-timbre reference for (.+?) \(S(\d+)\)", re.M)
_LINE = re.compile(r"<d>\[([^\]]+)\] (.*?)</d>", re.S)


def check_bindings(label, text, voice_count):
    """Verify definitions against actual vocal events, never count repetitions as speakers."""
    text = text.replace("\r\n", "\n")
    definitions, _, rest = text.partition("\nsummary:\n")
    preamble, _, body = rest.partition("\ndetailed_description:\n")
    detail = body.partition("\noverall_soundscape:\n")[0]
    retention = preamble.partition("\nretention_analysis:\n")[2]
    if text.count("<d>") != detail.count("<d>") or text.count("<d>") != len(_LINE.findall(detail)):
        raise ValueError(f"{label}: misplaced or malformed dialogue")
    if _MARK.search(retention):
        raise ValueError(f"{label}: speaker marker in retention_analysis")
    if _MARK.search(preamble) or _MARK.search(body.partition("\noverall_soundscape:\n")[2]):
        raise ValueError(f"{label}: misplaced speaker marker")
    bound = {}
    owners = {}
    for slot, owner, sid in _DEF.findall(definitions):
        if slot in bound or sid in owners:
            raise ValueError(f"{label}: duplicate voice binding")
        bound[slot] = sid
        owners[sid] = owner
    if set(bound) != {str(i+1) for i in range(voice_count)}:
        raise ValueError(f"{label}: missing or unknown voice definition")
    if len(_MARK.findall(definitions)) != len(bound):
        raise ValueError(f"{label}: unexpected definition marker")
    # This is the Engine's export format. Nonverbal events also carry speaker IDs.
    seen = {}
    for row in detail.splitlines():
        head = row.partition("<d>")[0]
        marks = _MARK.findall(head)
        if not marks and "<d>" not in row:
            continue
        if len(marks) != 1 or row.count("<d>") > 1 or _MARK.findall(row) != marks:
            raise ValueError(f"{label}: missing or ambiguous vocal identity")
        sid = marks[0]
        prefix = head.partition("(S")[0].rstrip()
        owner = re.sub(r"^(?:Next, |At the same time, )", "", prefix)
        if sid not in seen and sid != str(len(seen)+1):
            raise ValueError(f"{label}: speaker order at S{sid}")
        if not owner or owners.get(sid, owner) != owner or seen.setdefault(sid, owner) != owner:
            raise ValueError(f"{label}: inconsistent owner for S{sid}")
        if owner.startswith("<Subject ") and not re.search(
                r"^(?:<Picture \d+> defines )?" + re.escape(owner) + r"(?=[,.: ])", definitions, re.M):
            raise ValueError(f"{label}: undeclared {owner}")
        if "<d>" in row:
            expected = [slot for slot, speaker in bound.items() if speaker == sid]
            if _AUDIO.findall(head) != expected:
                raise ValueError(f"{label}: incorrect audio for S{sid}")
    if owners.keys() - seen.keys() or len(set(seen.values())) != len(seen):
        raise ValueError(f"{label}: unused or ambiguous speaker binding")


def verify_dialogue(script, plan, audit):
    """Read back the final, ordered utterances against the master, not a concatenated string."""
    master = [e for shot in script["shots"] for e in shot["events"] if e["type"] == "dialogue"]
    cursor = 0
    if len(plan["shots"]) != len(audit):
        raise ValueError("render plan and audit differ")
    for shot, record in zip(plan["shots"], audit):
        raw = shot["prompt"]
        text = raw if isinstance(raw, str) else "\n".join(raw)
        blocks = list(_LINE.finditer(text))
        if (len(blocks) != len(record["lines"]) or len(blocks) != text.count("<d>")
                or len(blocks) != text.count("</d>") or record["id"] != shot["id"]
                or record["references"] != shot["references"]):
            raise ValueError(f"{shot['id']}: dialogue count, segment or references changed")
        for block, line in zip(blocks, record["lines"]):
            if cursor >= len(master):
                raise ValueError(f"{shot['id']}: unexpected dialogue")
            event = master[cursor]
            cursor += 1
            language = {"zh": "Chinese", "en": "English"}[event.get("language", script["language"])]
            head = text[text.rfind("\n", 0, block.start())+1:block.start()]
            owner = re.sub(r"^(?:Next, |At the same time, )", "", head.partition("(S")[0]).strip()
            audio = [] if line["audio"] is None else [str(line["audio"])]
            if (block.groups() != (language, event["text"]) or line["text"] != event["text"]
                    or (event["id"], event["character"]) != (line["event_id"], line["role_id"])
                    or record["speaker_map"].get(event["character"]) != line["speaker"]
                    or _MARK.findall(head) != [str(line["speaker"])]
                    or owner != line["owner"] or _AUDIO.findall(head) != audio
                    or ("internal off-screen voice" in head) != (line["mode"] == "internal")
                    or (VOICEOVER in head) != (line["mode"] in ("internal", "narration"))
                    or ("speaks from off-screen" in head) != (line["mode"] == "offscreen")):
                raise ValueError(f"{shot['id']}.{event['id']}: 台词、顺序、发声人或声样与剧本不符")
    if cursor != len(master):
        raise ValueError(f"{master[cursor]['id']}: missing dialogue")
