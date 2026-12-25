"""Run names the engine will accept verbatim.

The engine's ``_strict_run_name`` refuses to redirect a name it cannot
take as-is: a run's identity is the folder on disk and the file name,
so quietly rewriting one would move the artifacts somewhere the user
does not look. That strictness is right, and the obligation is ours:
the web app is the author of the run name it submits, so it has to
hand the engine a clean one.

The rule (chain_nodes._strict_run_name): 1-96 characters, letters,
numbers, '.', '_' or '-', starting and ending with a letter or number.
Most script names in a Chinese library have no ASCII at all, so the
generated fallback carries a short digest of the name - two different
scripts never share one run.

A run name is also the FOLDER on disk. Re-rendering under the same name
would overwrite the previous result, so every "generate a new version"
gets its own number: the first run of a script is v1, the next v2. The
number is part of the technical name, not of the work's title - the
title is the author's, the folder is the engine's.
"""

from __future__ import annotations

import hashlib
import re

#: The same shape the engine's _safe_name produces.
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_run_name(value: str) -> str:
    """One clean run name, or "" when nothing usable is left."""
    text = _UNSAFE.sub("_", str(value or "").strip())
    # Strip at both ends AND after the cut: truncation can leave a
    # trailing '.', '_' or '-', which the engine would refuse.
    text = text.strip("._-")[:96].strip("._-")
    return text


def base_run_name(script_name: str) -> str:
    """The technical name a script's first run gets."""
    from_script = safe_run_name(script_name)
    original = str(script_name or "")
    # Keep room for the version suffix. A date or episode number can be
    # the only ASCII left after cleaning many unrelated titles.
    if from_script and from_script == original and len(from_script) <= 76:
        return "sb_web_" + from_script
    digest = hashlib.sha1(original.encode("utf-8")).hexdigest()[:8]
    stem = from_script[:67].rstrip("._-")
    return "sb_web_" + (stem + "_" if stem else "") + digest


def effective_run_name(requested: str, script_name: str, attempt: int = 0) -> str:
    """The run name the web app will actually submit.

    A typed name wins (cleaned); otherwise the name is derived from the
    script, and a script whose name loses information gets a digest
    so its run is still unique.

    ``attempt`` is the version number of this generation. From the
    second one on it is appended: two generations of one script are two
    folders, and the earlier result stays where it was.
    """
    typed = safe_run_name(requested)
    base = typed if typed else base_run_name(script_name)
    if attempt and int(attempt) > 0:
        return versioned_run_name(base, attempt)
    return base


def versioned_run_name(base: str, attempt: int) -> str:
    """The name with its version number on the end.

    Every generation of a script is its own folder on disk, and the
    number is what tells them apart.
    """
    suffix = "_v%d" % max(1, int(attempt))
    stem = base[:96 - len(suffix)].strip("._-")
    return (stem or "sb_web") + suffix


def work_title(script_name: str, attempt: int) -> str:
    """The name the author sees: the script, and which version this is."""
    title = str(script_name or "未命名")
    if attempt and int(attempt) > 1:
        return "%s · 第 %d 版" % (title, int(attempt))
    if attempt:
        return "%s · 第 1 版" % title
    return title
