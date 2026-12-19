"""亮度和局部变化只作复核线索，所有时间均为原片秒。"""
import math
import re
import statistics
import subprocess

W, H = 72, 40
FRAME = W * H


def _read(video, start, end, fps):
    # 保留各切点附近的原生帧，其余约 10 Hz。采用解码时间戳，避免变帧率累积偏差。
    base = max(0.0, start - .4)
    pad = max(.045, 1.6 / fps)
    expr = "isnan(prev_selected_t)+gte(t-prev_selected_t,0.099)"
    for edge in (start, end):
        expr += "+between(t,%.7f,%.7f)" % (edge - base - pad, edge - base + pad)
    vf = "select='%s',scale=%d:%d:flags=area,format=gray,showinfo" % (expr, W, H)
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-v", "info",
         "-ss", "%.7f" % base, "-t", "%.7f" % (end + .4 - base), "-i", str(video),
         "-map", "0:v:0", "-an", "-vf", vf, "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
        capture_output=True)
    stamps = re.findall(rb"Parsed_showinfo.*?\bpts_time:\s*([0-9.eE+-]+)", result.stderr)
    if result.returncode or len(result.stdout) != FRAME * len(stamps):
        raise RuntimeError("无法对齐候选帧与时间戳 " + result.stderr[-350:].decode(errors="replace"))
    # 避开顶部水印和底部字幕。保留左右边缘，用来发现文字、框线被裁的候选。
    return [(round(base + float(t), 6), result.stdout[i * FRAME + 4 * W: (i + 1) * FRAME - 6 * W])
            for i, t in enumerate(stamps)]


def _change(a, b):
    """兼顾整体变化和约 1/36 屏的局部变化，减少漏掉高亮和输入框展开。"""
    delta = [abs(x - y) for x, y in zip(a, b)]
    local = max(sum(sum(delta[k:k + 12]) for k in range(j, j + 5*W, W)) / 60
                for row in range(0, len(a), 5*W) for j in range(row, row + W, 12))
    return .65 * sum(delta) / len(delta) + .35 * local


def _detail(a):
    # 中央梯度近似清晰度。仅当侧边梯度密度超过全图时加裁切风险惩罚。
    energy = rim = 0
    for i in range(W, len(a)):
        x = i % W
        if x:
            g = max(abs(a[i] - a[i - W]), abs(a[i] - a[i - 1]))
            if g >= 5:
                energy += g
                if x <= 4 or x >= W - 4:
                    rim += g
    return math.log1p(energy / len(a)), max(0, rim / max(energy, 1) - .113)


def _events(rows, delta):
    if len(rows) < 4:
        return []
    threshold = max(1.15, 1.7 * statistics.median(delta))
    picks = []
    for i, v in enumerate(delta):
        t = rows[i + 1][0]
        if t < rows[0][0] + .18 or t > rows[-1][0] - .18:
            continue
        near = delta[max(0, i-3):i+4]
        if v >= threshold and v == max(near):
            picks.append((v, t, "画面变化峰" if v > 10 else "局部变化峰"))
        elif i >= 3 and i + 3 <= len(delta):
            before, after = statistics.median(delta[i-3:i]), statistics.median(delta[i:i+3])
            if max(before, after) > max(1.5, 3 * min(before, after)):
                picks.append((max(before, after) * .7, t, "变化加快" if after > before else "变化放缓"))
    events = []
    for v, t, why in sorted(picks, reverse=True):
        if all(abs(e["t"] - t) >= .76 for e in events):
            events.append({"t": t, "why": why})
    return sorted(events, key=lambda e: e["t"])


def _boundary(rows, t):
    a = [f for x, f in rows if t - .4 <= x < t]
    b = [f for x, f in rows if t <= x <= t + .4]
    if not a or not b:
        return {"t": t, "why": "端点缺邻帧"}
    jump = _change(a[-1], b[0])
    before = max(_change(f, a[-1]) for f in a)
    after = max(_change(f, b[0]) for f in b)
    if jump >= max(8, 1.4 * max(before, after)):
        why = "疑似硬切"
    elif len(a) > 1 and _change(a[-2], a[-1]) > max(10, 2 * max(jump, after)):
        why = "切口前邻帧突变，复核切口"
    elif len(b) > 1 and _change(b[0], b[1]) > max(10, 2 * max(jump, before)):
        why = "切口后邻帧突变，核对时码"
    elif min(before, after) > 1.5:
        why = "前后仍动，核对衔接"
    elif max(before, after) > 1.5:
        why = "前侧仍动" if before > after else "后侧仍动"
    else:
        why = "两侧较稳"
    return {"t": t, "why": why, "delta": [round(x, 2) for x in (before, jump, after)]}


def analyze(video, start, end, fps):
    """选多个稳定清晰的候选，返回待核对的动作和左右边界，不自动裁剪。"""
    if not (0 <= start < end and fps > 0 and math.isfinite(end) and math.isfinite(fps)):
        raise ValueError("片段范围或帧率无效")
    rows = _read(video, start, end, fps)
    # 允许 showinfo 有微秒级舍入；在边界上使用左闭右开约定。
    for edge in [start, end]:
        rows = [(edge if abs(t-edge) < .0001 else t, a) for t, a in rows]
    inside = [(t, f) for t, f in rows if start <= t < end]
    boundary = {"start": _boundary(rows, start), "end": _boundary(rows, end)}
    if not inside:
        return {"cover_at": start, "candidates": [], "events": [], "boundary": boundary}
    # 选帧以约 10 Hz 为准，避免切点的密集采样让片尾看上去格外稳定。
    sparse = []
    for row in inside:
        if not sparse or row[0] - sparse[-1][0] >= .085:
            sparse.append(row)
    if len(sparse) == 1 and len(inside) > 1:
        sparse = inside
    changes = [_change(a, b) for (_, a), (_, b) in zip(sparse, sparse[1:])]
    scored = []
    for i, (t, frame) in enumerate(sparse):
        detail, clipped = _detail(frame)
        motion = max(changes[max(i - 1, 0):i + 1], default=0)
        progress = (t - start) / (end - start)
        score = detail - 2.4 * clipped - .46 * math.log1p(motion) + .39 * progress
        if min(t-start, end-t) < min(.07, (end-start)*.12):
            score -= .35
        # 下游用毫秒 seek，向下取整避免进位到下一帧。
        at = max(start, math.floor(t * 1000 + 1e-6) / 1000)
        scored.append({"t": at, "score": round(score, 4)})
    ranked = sorted(scored, key=lambda x: x["score"], reverse=True)
    candidates = [ranked[0]]
    # 每段时间各留一个代表，供复核首、中、尾，避免全挤在同一次停顿。
    for k in range(4):
        part = [x for x in ranked if k <= 4*(x["t"] - start)/(end - start) < k+1]
        if part and part[0] not in candidates:
            candidates.append(part[0])
    return {"cover_at": ranked[0]["t"], "candidates": sorted(candidates, key=lambda x: x["t"]),
            "events": _events(sparse, changes), "boundary": boundary}
