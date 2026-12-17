"""Offline plan export. The ComfyUI node additionally materializes the media."""
import argparse
import json
from pathlib import Path

from . import compile_application, validate_for_tela, validate_for_segments


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("application", type=Path)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--object-info", type=Path, help="Check a saved ComfyUI /object_info response")
    parser.add_argument("--backend", choices=("loop", "segment-v1"), default="loop",
                        help="Select which Tela interface to check with --object-info")
    args = parser.parse_args()
    paths = [p.resolve() for p in (args.application, args.plan, args.audit, args.object_info) if p]
    if len(set(paths)) != len(paths):
        parser.error("Use separate paths for the application, plan, audit and object info.")
    try:
        source = json.loads(args.application.read_text(encoding="utf-8-sig"))
        result = compile_application(source, base_seed=args.seed)
        if args.object_info:
            check = validate_for_segments if args.backend == "segment-v1" else validate_for_tela
            check(result.plan, json.loads(args.object_info.read_text(encoding="utf-8-sig")))
        for path, value in ((args.plan, result.plan), (args.audit, result.audit)):
            if path:
                path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    frames = sum(entry["delivered_frames"] for entry in result.audit)
    print(f"{len(result.audit)} scenes, {frames} frames, {frames/24:.3f}s. Media loading is deferred to ComfyUI.")


if __name__ == "__main__":
    main()
