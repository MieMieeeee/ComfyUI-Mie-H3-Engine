"""Decode independent hard cuts and contiguous H3 runs, preserving first-pass sound."""
from . import takes
from .checks import video_history


def runs(items):
    run = []
    for item in items:
        shot = item["record"]["shot"]
        # A return shot contains its own lead-in from an earlier source. Decode
        # that prefix for continuity, then trim it without touching the insert.
        if run and ("continue_from" in shot or not video_history(shot) or shot.get("video_blend_frames", 0)):
            yield run
            run = []
        run.append(item)
    if run:
        yield run


def decode_budget(shots):
    """Count RGB frames, including decoded lead-in, with the same cuts as assemble."""
    groups = list(runs({"record": {"shot": shot}} for shot in shots))
    peak = max((group[0]["record"]["shot"]["context_length"] +
                sum(it["record"]["shot"]["length"] - it["record"]["shot"]["context_length"]
                    for it in group) for group in groups), default=0)
    return {"largest_run_frames": peak, "run_count": len(groups)}


def assemble(items, vae):
    import torch
    import torch.nn.functional as F

    shots = [item["record"]["shot"] for item in items]
    total = sum(s["length"] - s["context_length"] for s in shots)
    cursor = 0
    rate = items[0]["entry"]["rate"]
    output, sounds = None, []
    for run in runs(items):
        first = run[0]["record"]["shot"]
        skip = first["context_length"]
        blend = first["video_blend_frames"]
        parts = []
        start = cursor
        for item in run:
            shot = item["record"]["shot"]
            av, track = takes.load(**item)
            video = av["samples"].tensors[0]
            history = shot["context_length"]
            # A continued latent run keeps the first 5-frame group just once.
            drop = 2 + 5 * ((history - 5) // 17) if parts else 0
            parts.append(video[:, :, drop:])
            if rate != track["sample_rate"]:
                raise ValueError(f"{shot['id']}: inconsistent sample rate")
            next_frame = cursor + shot["length"] - history
            count = round(next_frame * rate / 24) - round(cursor * rate / 24)
            offset = round(history * rate / 24)
            wave = track["waveform"][..., offset:offset+count]
            sounds.append(F.pad(wave, (0, count - wave.shape[-1])))
            cursor = next_frame

        images = vae.decode(parts[0] if len(parts) == 1 else torch.cat(parts, dim=2))
        if images.ndim == 5:
            images = images.flatten(0, 1)
        if images.ndim != 4 or len(images) != cursor - start + skip:
            raise ValueError(f"{first['id']}: VAE output disagrees with the production timeline")
        # A single continuous run already is the final timeline. Copying it
        # again costs another ~15 GiB for 634 frames of float32 1080p RGB.
        if len(run) == len(items) and not skip and not blend:
            output = images.cpu()
            break
        if output is None:
            output = images.new_empty((total, *images.shape[1:]), device="cpu")
        if output.shape[1:] != images.shape[1:]:
            raise ValueError("Cannot assemble different canvas sizes")
        if blend:
            alpha = torch.arange(1, blend + 1, dtype=output.dtype) / (blend + 1)
            output[start-blend:start].lerp_(images[skip-blend:skip].to(output), alpha[:, None, None, None])
        output[start:cursor].copy_(images[skip:])
        del images
    return output, {"sample_rate": rate, "waveform": torch.cat(sounds, dim=-1)}
