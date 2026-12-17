"""Offline acceptance of role/voice provenance in exported H3 plans."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tela_production import compile_application, validate_plan
from tela_production.reference_prompt import HEADERS
from tela_production.speech import verify_dialogue


def sample():
    return json.loads((ROOT / "webapp/examples/red_bean.application.json").read_text("utf8"))


def first(result):
    return "\n".join(result.plan["shots"][0]["prompt"])


class SpeechTests(unittest.TestCase):
    def test_unknown_role_must_not_take_the_only_face(self):
        a = sample()
        first_act = a["acts"][0]
        first_act.update(present=["character_1"], silent=[], blocking={"character_1":"center"},
                         offscreen_speakers=["character_2"])
        shot = a["script"]["shots"][0]
        shot["events"] = [dict(id="user", type="dialogue", character="character_2", text="真的吗？"),
                          dict(id="reply", type="dialogue", character="character_1", text="真的。")]
        first_act["event_ids"] = ["user","reply"]
        for binding in a["bindings"]:
            if binding["kind"] == "portrait":
                binding["identity_en"] = "a small lamb"
            if binding["kind"] == "voice" and binding["role_id"] == "character_2":
                binding["timbre_en"] = "adult male, warm"
        result = compile_application(a)
        p = first(result)
        self.assertIn("reference for the unseen adult male interlocutor (S1)", p)
        self.assertIn("reference for <Subject 1> (S2)", p)
        self.assertNotIn("All roles", p)
        self.assertNotIn("voiceover", p)
        self.assertEqual([e["mode"] for e in result.audit[0]["lines"]], ["offscreen","onscreen"])
        shot["events"][0]["character"] = "unknown"
        with self.assertRaisesRegex(ValueError, "unknown"):
            compile_application(a)

    def test_speaker_ids_restart_per_segment_but_not_at_cuts(self):
        a = sample()
        a["script"]["shots"][0]["camera_cuts"] = [{"before_event":"event_004","framing":"close_up"}]
        result = compile_application(a)
        self.assertEqual([e["speaker"] for e in result.audit[0]["lines"]], [1,2])
        self.assertEqual(result.audit[1]["lines"][0]["speaker"], 1)

    def test_role_without_sample_still_owns_first_utterance(self):
        a = sample()
        a["bindings"] = [b for b in a["bindings"] if b["slot_id"] != "voice:character_2"]
        result = compile_application(a)
        self.assertEqual(result.audit[0]["speaker_map"], {"character_2": 1, "character_3": 2})
        self.assertIn("reference for <Subject 3> (S2)", first(result))
        self.assertIn("<Subject 3> (S2) using <Audio 1>", first(result))
        self.assertIn("<Subject 2> (S1) speaks", first(result))

    def test_first_audible_reaction_gets_a_voice_and_smiling_does_not(self):
        a = sample()
        directions = a["script"]["execution"]["directions"]
        a["script"]["shots"][0]["events"][0]["character"] = "character_3"
        directions["event_001"] = "Character 3 gives a brief scoff."
        result = compile_application(a)
        self.assertIn("<Subject 3> (S1) gives a brief scoff.", first(result))
        self.assertEqual(result.audit[0]["speaker_map"], {"character_3": 1, "character_2": 2})
        self.assertEqual(result.audit[0]["references"]["voices"], ["grandpa", "lamb"])
        directions["event_001"] = "Character 3 smiles silently."
        self.assertEqual(compile_application(a).audit[0]["speaker_map"]["character_2"], 1)

    def test_no_extra_closing_before_explicit_laugh(self):
        a = sample()
        events = a["script"]["shots"][0]["events"]
        events[2].update(character="character_2", text="气笑了")
        a["script"]["execution"]["directions"]["event_003"] = "Character 2 laughs."
        p = first(compile_application(a))
        line = next(row for row in p.splitlines() if "<d>" in row)
        self.assertIn("<Subject 3>'s lips remain completely closed", line)
        self.assertNotIn("closes their mouth", line)
        self.assertNotIn("<Subject 2>'s lips remain", line)

    def test_six_sections_and_owner_scoped_animal_constraint(self):
        a = sample()
        for binding in a["bindings"]:
            if binding["kind"] == "portrait":
                binding["identity_en"] = "a young lamb"
        prompt = first(compile_application(a))
        self.assertNotIn("All roles", prompt)
        self.assertNotIn("Do not include:", prompt)
        parts = prompt.split("\n\n")
        self.assertEqual(tuple(p.splitlines()[0] for p in parts), HEADERS)
        self.assertIn("no on-screen subtitles", parts[3])
        self.assertNotIn("(S1)", parts[2])
        self.assertNotRegex(prompt, r"\b(?:workers?|customers?|clerks?)\b")

    def test_wrong_definition_missing_marker_and_unexpected_speaker_rejected(self):
        for old, new in [("reference for <Subject 2> (S1)", "reference for <Subject 2>"),
                         ("reference for <Subject 2>", "reference for <Subject 3>"),
                         ("(S1) using", "(S9) using"),
                         ("(S1) using <Audio 1>", "(S1) using <Audio 2>"),
                         ("fully_preserved", "(S1) fully_preserved")]:
            with self.subTest(old=old):
                result = compile_application(sample())
                result.plan["shots"][0]["prompt"] = first(result).replace(old, new, 1)
                with self.assertRaisesRegex(ValueError, "scene_01"):
                    validate_plan(result.plan)

    def test_master_check_rejects_text_language_role_reorder_and_duplicate(self):
        a = sample()
        original = compile_application(a)
        for change in ("punctuation", "language", "role", "reorder", "duplicate", "loss", "media"):
            with self.subTest(change=change):
                result = deepcopy(original)
                shot = result.plan["shots"][0]
                rows = shot["prompt"]
                i,j = [n for n,row in enumerate(rows) if "<d>" in row]
                if change == "punctuation":
                    rows[i] = rows[i].replace("。", "！")
                elif change == "language":
                    rows[i] = rows[i].replace("[Chinese]", "[English]")
                elif change == "role":
                    rows[i] = rows[i].replace("<Subject 2>", "<Subject 1>")
                elif change == "reorder":
                    rows[i],rows[j] = rows[j],rows[i]
                elif change == "duplicate":
                    rows.insert(i,rows[i])
                elif change == "loss":
                    del rows[i]
                else:
                    shot["references"]["voices"].reverse()
                with self.assertRaises(ValueError):
                    verify_dialogue(a["script"],result.plan,result.audit)

if __name__ == "__main__":
    unittest.main()
