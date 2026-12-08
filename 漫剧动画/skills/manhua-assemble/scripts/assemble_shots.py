#!/usr/bin/env python3
"""Trim, conform, per-shot 48fps interpolate, optional dissolve, endcard, concat.

Reads a shots.json written by the manhua-workflow skill. Does not invent
timing: every clip duration comes from the table.

Required shots.json keys:
  spec.width, spec.height, spec.fps   (defaults 1280, 720, 48)
  clips[].id, clips[].duration
  clips[].src or clips[].id + ".mp4" under --src-dir
Optional per clip:
  trim_start (default 0)
  transition_out: "cut" | "fade-in:0.5" | "fade-out:0.5" | "dissolve:0.5"
  dissolve_eats: "none" (default, tpad so story durations still sum)
                 | "outgoing" (overlap eats the tail of the outgoing shot)
  fade_in / fade_out  (seconds; alternative to transition_out fade-*)
Optional top-level endcard:
  duration, lines (1–2 strings), line1_at, line2_at

Usage:
  python3 scripts/assemble_shots.py \\
    --project projects/<slug> \\
    --shots 03_执行分镜/shots.json \\
    --src-dir 05_镜头 \\
    --work-dir 07_剪辑 \\
    --out 08_成片/<slug>_全片.mp4

Failure: any ffmpeg/ffprobe non-zero exit stops the run. Logs go to
<work-dir>/logs/. Re-run is resumable: complete trim/interp files are reused
unless --force is set. Tiny, unreadable, or wrong-duration intermediates are
rebuilt automatically.

Pitfall: never pass an output -t shorter than a tpad result. This script sets
output duration only after padding is applied.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

INTERP_FILTER = (
    "minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
    "fps={fps},format=yuv420p"
)
DEFAULT_FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"


def run(cmd: list[str], log: Path | None = None) -> None:
    print("+", " ".join(cmd), flush=True)
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("w") as fh:
            r = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, text=True)
        if r.returncode != 0:
            sys.stderr.write(log.read_text()[-3000:])
            raise SystemExit(f"command failed ({r.returncode}), see {log}")
        return
    r = subprocess.run(cmd)
    if r.returncode != 0:
        raise SystemExit(f"command failed ({r.returncode}): {' '.join(cmd[:8])}...")


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        text=True,
    ).strip()
    try:
        return float(out)
    except ValueError as exc:
        raise SystemExit(f"cannot probe duration of {path}: {out!r}") from exc


def probe_json(path: Path) -> dict:
    return json.loads(subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration,size",
            "-show_entries", "stream=codec_name,width,height,r_frame_rate,pix_fmt,nb_frames,channels,sample_rate",
            "-of", "json", str(path),
        ],
        text=True,
    ))


def scale_filter(width: int, height: int) -> str:
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    )


def parse_transition(clip: dict) -> tuple[str, float]:
    raw = str(clip.get("transition_out") or "cut")
    if raw in ("cut", "", "none"):
        return "cut", 0.0
    if ":" in raw:
        kind, _, rest = raw.partition(":")
        try:
            return kind, float(rest)
        except ValueError as exc:
            raise SystemExit(f"{clip.get('id')}: bad transition_out {raw!r}") from exc
    return raw, 0.0


def find_font(explicit: str | None) -> str | None:
    candidates = [p for p in [explicit, DEFAULT_FONT] if p]
    candidates += [
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return None



def usable_video(path: Path, expected: float | None = None, tol: float = 0.12) -> bool:
    """Reuse an intermediate only if it is a real, readable clip.

    Mid-write or crashed ffmpeg can leave a tiny/corrupt file. Skipping those
    would bake a broken segment into the final cut.
    """
    if not path.is_file() or path.stat().st_size < 1024:
        return False
    try:
        got = probe_duration(path)
    except Exception:
        return False
    if got < 0.05:
        return False
    if expected is not None and abs(got - expected) > tol:
        return False
    return True


def src_path(project: Path, src_dir: Path, clip: dict) -> Path:
    name = clip.get("src") or f"{clip['id']}.mp4"
    p = Path(name)
    if p.is_absolute():
        return p
    # Prefer src-dir; also accept a path already relative to the project.
    a = src_dir / p.name if p.parent == Path(".") else src_dir / p
    if a.is_file():
        return a
    b = project / p
    if b.is_file():
        return b
    return a


def trim_shot(clip: dict, src: Path, dst: Path, width: int, height: int, log: Path, force: bool) -> float:
    expected_trim = float(clip["duration"])
    kind, amount = parse_transition(clip)
    if kind == "dissolve" and amount > 0 and (clip.get("dissolve_eats") or "none") == "none":
        expected_trim += amount
    if usable_video(dst, expected_trim) and not force:
        print(f"  skip trim {clip['id']}", flush=True)
        return probe_duration(dst)

    start = float(clip.get("trim_start") or 0)
    dur = float(clip["duration"])
    kind, amount = parse_transition(clip)
    fade_out = float(clip.get("fade_out") or 0)
    fade_in = float(clip.get("fade_in") or 0)
    if kind == "fade-out":
        fade_out = amount
    if kind == "fade-in":
        fade_in = amount

    # Pad outgoing shot when a dissolve must not eat story duration.
    pad = 0.0
    if kind == "dissolve" and amount > 0 and (clip.get("dissolve_eats") or "none") == "none":
        pad = amount

    parts = [scale_filter(width, height)]
    if fade_in > 0:
        parts.append(f"fade=t=in:st=0:d={fade_in}")
    if fade_out > 0:
        # Fade starts at (story duration - fade), before any tpad.
        st = max(dur - fade_out, 0)
        parts.append(f"fade=t=out:st={st}:d={fade_out}")
    if pad > 0:
        parts.append(f"tpad=stop_mode=clone:stop_duration={pad}")
    parts += ["fps=24", "format=yuv420p"]
    vf = ",".join(parts)

    # Input-side -ss/-t take exactly `dur` from the source; tpad then extends
    # the output. Do not also set an output -t here.
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start), "-t", str(dur), "-i", str(src),
        "-vf", vf,
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", str(dst),
    ]
    run(cmd, log)
    got = probe_duration(dst)
    expected = dur + pad
    print(f"  trimmed {clip['id']}: {got:.3f}s (expected {expected:.3f}s)", flush=True)
    if abs(got - expected) > 0.12:
        raise SystemExit(
            f"{clip['id']}: trimmed duration {got:.3f}s != expected {expected:.3f}s "
            f"(check tpad vs -t)"
        )
    return got


def interp_shot(sid: str, src: Path, dst: Path, fps: int, expected: float, log: Path, force: bool) -> float:
    if usable_video(dst, expected) and not force:
        print(f"  skip interp {sid}", flush=True)
        return probe_duration(dst)
    vf = INTERP_FILTER.format(fps=fps)
    # Output -t equals the already-padded duration, never the pre-pad duration.
    cmd = [
        "ffmpeg", "-y", "-i", str(src),
        "-vf", vf, "-t", f"{expected:.4f}",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", str(dst),
    ]
    run(cmd, log)
    got = probe_duration(dst)
    print(f"  interp {sid}: {got:.3f}s", flush=True)
    return got


def make_endcard(endcard: dict, dst: Path, width: int, height: int, fps: int, font: str | None, log: Path, force: bool) -> None:
    expected_card = float(endcard.get("duration") or 5)
    if usable_video(dst, expected_card) and not force:
        print("  skip endcard", flush=True)
        return
    if not font:
        raise SystemExit(
            "no Chinese-capable font found for the endcard; install Noto Sans CJK "
            "or pass --font. Do not generate the card with a video model."
        )
    duration = float(endcard.get("duration") or 5)
    lines = list(endcard.get("lines") or [])
    if not lines:
        raise SystemExit("endcard.lines is empty")
    line1_at = float(endcard.get("line1_at") or 0)
    line2_at = float(endcard.get("line2_at") or (2 if len(lines) > 1 else 0))

    def alpha_expr(start: float, fade: float = 0.4) -> str:
        # 0 until `start`, fade in over `fade` seconds, then hold.
        return f"if(lt(t,{start}),0,if(lt(t,{start + fade}),(t-{start})/{fade},1))"

    filters = []
    y_positions = {
        1: ["(h-text_h)/2"],
        2: ["(h-text_h)/2-36", "(h-text_h)/2+36"],
    }
    ys = y_positions.get(len(lines)) or [
        f"(h-text_h)/2+{(i - (len(lines) - 1) / 2) * 48}" for i in range(len(lines))
    ]
    starts = [line1_at, line2_at] + [line2_at] * max(0, len(lines) - 2)
    for i, (text, y, st) in enumerate(zip(lines, ys, starts)):
        safe = text.replace(":", r"\:").replace("'", r"\’")
        filters.append(
            f"drawtext=fontfile={font}:font='Noto Sans CJK SC':"
            f"text='{safe}':fontsize=40:fontcolor=white:"
            f"x=(w-text_w)/2:y={y}:alpha='{alpha_expr(st)}'"
        )
    vf = ",".join(filters)
    cmd = [
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"color=c=black:s={width}x{height}:d={duration}:r={fps}",
        "-vf", vf, "-t", str(duration),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-an", str(dst),
    ]
    run(cmd, log)
    print(f"  endcard: {probe_duration(dst):.3f}s", flush=True)


def xfade(a: Path, b: Path, dst: Path, duration: float, offset: float, log: Path, force: bool) -> float:
    if usable_video(dst) and not force:
        print(f"  skip xfade {dst.name}", flush=True)
        return probe_duration(dst)
    cmd = [
        "ffmpeg", "-y", "-i", str(a), "-i", str(b),
        "-filter_complex",
        f"[0:v][1:v]xfade=transition=fade:duration={duration}:offset={offset},format=yuv420p[v]",
        "-map", "[v]", "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", str(dst),
    ]
    run(cmd, log)
    got = probe_duration(dst)
    print(f"  xfade {dst.name}: {got:.3f}s (offset={offset})", flush=True)
    return got


def concat_and_mux(pieces: list[Path], raw: Path, out: Path, fps: int, log_dir: Path) -> None:
    lst = raw.parent / "concat.txt"
    missing = [p for p in pieces if not p.is_file()]
    if missing:
        raise SystemExit("missing pieces: " + ", ".join(str(p) for p in missing))
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in pieces))
    copy_cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(raw)]
    try:
        run(copy_cmd, log_dir / "concat_copy.log")
    except SystemExit:
        print("concat copy failed, re-encoding instead", flush=True)
        run(
            [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                "-pix_fmt", "yuv420p", "-r", str(fps), "-an", str(raw),
            ],
            log_dir / "concat_reencode.log",
        )
    run(
        [
            "ffmpeg", "-y", "-i", str(raw),
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-shortest",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18",
            "-pix_fmt", "yuv420p", "-r", str(fps),
            "-c:a", "aac", "-b:a", "128k", "-ac", "2",
            "-movflags", "+faststart",
            str(out),
        ],
        log_dir / "final.log",
    )


def validate(out: Path, width: int, height: int, fps: int, expected: float) -> dict:
    info = probe_json(out)
    fmt = info.get("format") or {}
    duration = float(fmt.get("duration") or 0)
    videos = [s for s in info.get("streams", []) if s.get("codec_name") and s.get("width")]
    audios = [s for s in info.get("streams", []) if s.get("sample_rate") or s.get("channels")]
    if not videos:
        raise SystemExit("final file has no video stream")
    v = videos[0]
    issues = []
    if int(v.get("width") or 0) != width or int(v.get("height") or 0) != height:
        issues.append(f"size {v.get('width')}x{v.get('height')} != {width}x{height}")
    rate = v.get("r_frame_rate") or ""
    # Accept 48/1 or 24000/500, etc.
    try:
        num, _, den = rate.partition("/")
        got_fps = float(num) / float(den or 1)
        if abs(got_fps - fps) > 0.05:
            issues.append(f"fps {rate} != {fps}")
    except ValueError:
        issues.append(f"unreadable fps {rate}")
    if v.get("pix_fmt") and v.get("pix_fmt") != "yuv420p":
        issues.append(f"pix_fmt {v.get('pix_fmt')} != yuv420p")
    if not audios:
        issues.append("missing audio track")
    if abs(duration - expected) > 0.15:
        issues.append(f"duration {duration:.3f}s != expected {expected:.3f}s")
    if issues:
        raise SystemExit("validation failed:\n- " + "\n- ".join(issues))
    return {"duration": duration, "expected": expected, "probe": info}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--project", required=True, help="project root, e.g. projects/my-film")
    ap.add_argument("--shots", required=True, help="shots.json path, absolute or relative to project")
    ap.add_argument("--src-dir", default="05_镜头", help="directory of approved generated shots")
    ap.add_argument("--work-dir", default="07_剪辑", help="trim/interp/log workspace")
    ap.add_argument("--out", required=True, help="final mp4, absolute or relative to project")
    ap.add_argument("--font", default=None, help="font file for the endcard")
    ap.add_argument("--force", action="store_true", help="rebuild even if intermediate files exist")
    args = ap.parse_args()

    project = Path(args.project).resolve()
    shots_path = Path(args.shots)
    if not shots_path.is_file():
        shots_path = project / args.shots
    if not shots_path.is_file():
        raise SystemExit(f"shots.json not found: {args.shots}")

    data = json.loads(shots_path.read_text())
    spec = data.get("spec") or {}
    width = int(spec.get("width") or 1280)
    height = int(spec.get("height") or 720)
    fps = int(spec.get("fps") or 48)
    clips = list(data.get("clips") or [])
    if not clips:
        raise SystemExit("shots.json has no clips")

    src_dir = Path(args.src_dir)
    if not src_dir.is_dir():
        src_dir = project / args.src_dir
    work = Path(args.work_dir)
    if not work.is_absolute():
        work = project / args.work_dir
    out = Path(args.out)
    if not out.is_absolute():
        out = project / args.out

    trim_dir = work / "trim"
    interp_dir = work / "interp"
    log_dir = work / "logs"
    for d in (trim_dir, interp_dir, log_dir, out.parent):
        d.mkdir(parents=True, exist_ok=True)

    # Pass 1: trim + interpolate each story clip. Record padded durations.
    padded: dict[str, float] = {}
    for clip in clips:
        sid = clip.get("id")
        if not sid:
            raise SystemExit("a clip is missing id")
        if "duration" not in clip:
            raise SystemExit(f"{sid}: missing duration")
        src = src_path(project, src_dir, clip)
        if not src.is_file():
            raise SystemExit(f"{sid}: missing source video {src}")
        tdst = trim_dir / f"{sid}.mp4"
        trimmed = trim_shot(clip, src, tdst, width, height, log_dir / f"trim_{sid}.log", args.force)
        padded[sid] = trimmed
        interp_shot(sid, tdst, interp_dir / f"{sid}.mp4", fps, trimmed, log_dir / f"interp_{sid}.log", args.force)

    # Pass 2: dissolve pairs. Consumed incoming clips are skipped later.
    consumed = set()
    merged: dict[str, Path] = {}
    i = 0
    while i < len(clips):
        clip = clips[i]
        sid = clip["id"]
        kind, amount = parse_transition(clip)
        if kind == "dissolve" and amount > 0:
            if i + 1 >= len(clips):
                raise SystemExit(f"{sid}: dissolve needs a following clip")
            nxt = clips[i + 1]
            nid = nxt["id"]
            a = interp_dir / f"{sid}.mp4"
            b = interp_dir / f"{nid}.mp4"
            a_dur = padded[sid]
            offset = a_dur - amount
            if offset <= 0:
                raise SystemExit(f"{sid}: dissolve offset {offset} <= 0 (pad or duration too short)")
            dst = interp_dir / f"{sid}_{nid}_xfade.mp4"
            xfade(a, b, dst, amount, offset, log_dir / f"xfade_{sid}_{nid}.log", args.force)
            merged[sid] = dst
            consumed.add(nid)
            i += 2
            continue
        i += 1

    pieces: list[Path] = []
    story_total = 0.0
    for clip in clips:
        sid = clip["id"]
        story_total += float(clip["duration"])
        if sid in consumed:
            continue
        if sid in merged:
            pieces.append(merged[sid])
        else:
            pieces.append(interp_dir / f"{sid}.mp4")

    expected = story_total
    # dissolve_eats=outgoing shortens the timeline; subtract those overlaps.
    for clip in clips:
        kind, amount = parse_transition(clip)
        if kind == "dissolve" and amount > 0 and (clip.get("dissolve_eats") or "none") == "outgoing":
            expected -= amount

    endcard = data.get("endcard")
    if endcard:
        card_path = interp_dir / f"{endcard.get('id') or 'T99'}.mp4"
        make_endcard(endcard, card_path, width, height, fps, find_font(args.font), log_dir / "endcard.log", args.force)
        pieces.append(card_path)
        expected += float(endcard.get("duration") or 5)

    raw = interp_dir / "_concat_raw.mp4"
    concat_and_mux(pieces, raw, out, fps, log_dir)
    result = validate(out, width, height, fps, expected)
    print(json.dumps({
        "output": str(out),
        "duration": result["duration"],
        "expected": result["expected"],
        "width": width,
        "height": height,
        "fps": fps,
        "pieces": [p.name for p in pieces],
    }, ensure_ascii=False, indent=2))
    print("OUTPUT", out)


if __name__ == "__main__":
    main()
