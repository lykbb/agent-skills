#!/usr/bin/env python3
"""Extract first / mid / last frames and a 3-up contact strip from one shot.

Input:  a generated or trimmed shot (any fps/size).
Output: first.jpg, mid.jpg, last.jpg, contact.jpg in --out-dir.
Also prints duration, width, height, fps so a failed probe is obvious.

Exit non-zero if the file cannot be probed or a frame cannot be written.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-4000:] if r.stderr else "")
        raise SystemExit(f"command failed ({r.returncode}): {' '.join(cmd[:8])}...")


def probe(path: Path) -> dict:
    raw = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-show_entries", "stream=codec_type,width,height,r_frame_rate,nb_frames",
            "-of", "json", str(path),
        ],
        text=True,
    )
    data = json.loads(raw)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not video:
        raise SystemExit(f"no video stream in {path}")
    duration = float(data.get("format", {}).get("duration") or 0)
    if duration <= 0:
        raise SystemExit(f"cannot read duration of {path}")
    return {
        "duration": duration,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": video.get("r_frame_rate"),
    }


def grab(src: Path, dst: Path, ss: str, is_eof: bool = False) -> None:
    # Accurate seek: for mid/first, place -ss after -i. For last frame, -sseof.
    cmd = ["ffmpeg", "-y"]
    if is_eof:
        cmd += ["-sseof", ss, "-i", str(src)]
    else:
        cmd += ["-i", str(src), "-ss", ss]
    cmd += ["-frames:v", "1", "-q:v", "2", str(dst)]
    run(cmd)
    if not dst.exists() or dst.stat().st_size == 0:
        raise SystemExit(f"failed to write {dst}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, help="path to the shot mp4")
    ap.add_argument("--out-dir", required=True, help="directory for first/mid/last/contact jpg")
    args = ap.parse_args()

    src = Path(args.input)
    if not src.is_file():
        raise SystemExit(f"missing input: {src}")
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    info = probe(src)
    dur = info["duration"]
    mid = max(dur / 2.0, 0)
    # Stay a hair inside the last frame so -sseof does not overshoot empty.
    eof = "-0.04"

    first = out / "first.jpg"
    mid_p = out / "mid.jpg"
    last = out / "last.jpg"
    contact = out / "contact.jpg"

    grab(src, first, "0")
    grab(src, mid_p, f"{mid:.3f}")
    grab(src, last, eof, is_eof=True)

    # 3-up contact strip from the three stills, 426x240 tiles on a 1280x240 canvas.
    run([
        "ffmpeg", "-y",
        "-i", str(first), "-i", str(mid_p), "-i", str(last),
        "-filter_complex",
        "[0:v]scale=426:240:force_original_aspect_ratio=decrease,pad=426:240:(ow-iw)/2:(oh-ih)/2:color=black[s0];"
        "[1:v]scale=426:240:force_original_aspect_ratio=decrease,pad=426:240:(ow-iw)/2:(oh-ih)/2:color=black[s1];"
        "[2:v]scale=426:240:force_original_aspect_ratio=decrease,pad=426:240:(ow-iw)/2:(oh-ih)/2:color=black[s2];"
        "[s0][s1][s2]hstack=inputs=3,format=yuv420p",
        "-frames:v", "1", "-q:v", "2", str(contact),
    ])

    print(json.dumps({
        "input": str(src),
        "duration": dur,
        "width": info["width"],
        "height": info["height"],
        "fps": info["fps"],
        "frames": {
            "first": str(first),
            "mid": str(mid_p),
            "last": str(last),
            "contact": str(contact),
        },
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
