#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拆分镜。流程与验收见同级上层 SKILL.md。时间为相对原片起点的秒，范围左闭右开。
scan / mark / review / sheet 用于筛选。lookup 检索实际出现的版式、动效和风格组合。motion / edges / pick / check 只读。
card 出完整参考和浏览动图，sketch 出灰模。compare 只在另行要求复刻时使用。
"""
from __future__ import annotations

import argparse
import os
import math
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from motion_candidates import analyze
from sketch_links import decorate
import layout_review as review
import layer_catalog as catalog
import layout_variants as arrangements
import layer_sheets

HASH_W, HASH_H = 16, 9          # 比较画面用的缩略尺寸
SAME_LAYOUT = 0.16               # 两个镜头差异低于这个值，算同一个画面
FRAME_W = 640                    # 关键帧宽度
WORK = ".过程"                    # 保存可检索的索引和扫描过程数据
BROWSERS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
]


# ---------- 基础 ----------

def run(cmd, check=True, binary=False):
    r = subprocess.run(cmd, capture_output=True, text=not binary)
    if check and r.returncode != 0:
        err = r.stderr if not binary else r.stderr.decode("utf-8", "replace")
        sys.exit("命令失败：%s\n%s" % (" ".join(map(str, cmd[:6])), err[-800:]))
    return r


def need(tool):
    p = shutil.which(tool)
    if not p:
        sys.exit("没找到 %s。先装 ffmpeg：brew install ffmpeg" % tool)
    return p


def fmt(t):
    m, s = divmod(max(t, 0), 60)
    return "%02d:%04.1f" % (m, s)


def fmt_file(t):
    m, s = divmod(int(max(t, 0)), 60)
    return "%02d-%02d" % (m, s)


def wd(out):
    return out / WORK


def load(out):
    p = wd(out) / "shots.json"
    if not p.exists():
        sys.exit("%s 里没有 shots.json，先跑 scan" % out)
    data = catalog.load(wd(out), json.loads(p.read_text(encoding="utf-8")))
    # 老索引只在内存重定位。若有多个候选或画幅、片长、帧率不匹配，拒绝猜测。
    v = data["video"]
    src = Path(v["path"])
    if not src.is_file() and out.parent.name == "01_拆解":
        base = out.parent.parent
        matches = []
        for folder in (base / "待拆视频", base / "B-Roll/待拆视频"):
            alt = folder / src.name
            if alt.is_file():
                info = probe(alt)
                if all(info[k] == v[k] for k in ("width", "height", "fps")) and abs(info["duration"] - v["duration"]) < .05:
                    matches.append(alt)
        if len(matches) != 1:
            raise ValueError("原片路径失效，未找到唯一同名且规格一致的视频 " + str(src))
        v["path"] = str(matches[0])
        print("原片已重定位，仅本次读取使用 " + str(matches[0]), file=sys.stderr)
    return data


def save(out, data):
    if data.get("schema") == 3:
        return catalog.save(wd(out), data)
    (wd(out) / "shots.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def protect(paths, replace=False):
    """同名写入必须先授权。拒绝目录和链接，不清理已经存在的用户文件。"""
    paths = list(map(Path, paths))
    if len(set(paths)) != len(paths):
        sys.exit("有多个输出指向同一路径")
    for p in paths:
        if p.is_symlink() or (p.exists() and not p.is_file()):
            sys.exit("输出为链接或非普通文件：" + str(p))
    conflicts = [str(p) for p in paths if p.exists()]
    if conflicts and not replace:
        sys.exit("保留原文件。请换名称，或确认以下覆盖清单后加 --replace：\n" + "\n".join(conflicts))


def check_range(v, s, e):
    if not (0 <= s < e <= v["duration"] + 0.001):
        sys.exit("需要 0 ≤ 开始 < 结束 ≤ 片长，实际 %.4f–%.4f / %.4f" % (s, e, v["duration"]))


def probe(video):
    r = run([need("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height,r_frame_rate:format=duration", "-of", "json", str(video)])
    j = json.loads(r.stdout)
    st = j["streams"][0]
    num, den = st["r_frame_rate"].split("/")
    return {"width": st["width"], "height": st["height"],
            "fps": round(float(num) / float(den), 3), "duration": float(j["format"]["duration"])}


def thumb_gray(path):
    """关键帧缩成 16×9 灰度，返回 144 个亮度值。"""
    r = run([need("ffmpeg"), "-v", "error", "-i", str(path), "-vf",
             "scale=%d:%d:flags=area,format=gray" % (HASH_W, HASH_H), "-f", "rawvideo", "-"], binary=True)
    return list(r.stdout[:HASH_W * HASH_H])


def diff(a, b):
    """两个缩略图的差异，0 是一模一样，1 是完全不同。亮度差和明暗走向差各占一半。"""
    n = len(a)
    mad = sum(abs(x - y) for x, y in zip(a, b)) / n / 255
    grad_a = [a[i] > a[i + 1] for i in range(n - 1) if (i + 1) % HASH_W]
    grad_b = [b[i] > b[i + 1] for i in range(n - 1) if (i + 1) % HASH_W]
    ham = sum(x != y for x, y in zip(grad_a, grad_b)) / len(grad_a)
    return round(0.5 * mad * 4 + 0.5 * ham, 3)  # 亮度差放大 4 倍，和走向差的量级对齐


def grab(video, t, jpg, width=FRAME_W, bounds=None):
    """只从指定范围取帧。若指定时刻已过最后一个 PTS，退到段内末帧。"""
    start, end = bounds if bounds is not None else (0.0, float("inf"))
    if not (start <= t < end):
        raise ValueError("抽帧时刻不在镜头范围")
    for tail in (False, True):
        begin = max(start, t - 1) if tail else t
        seek = max(0.0, begin - .1)
        vf = "trim=start=%.9f" % begin
        if math.isfinite(end):
            vf += ":end=%.9f" % end
        if tail:
            vf += ",reverse"
        vf += ",scale=%d:-2" % width
        r = run([need("ffmpeg"), "-nostdin", "-v", "error", "-copyts", "-start_at_zero", "-ss",
                 "%.9f" % seek, "-t", "%.9f" % min(1.3, end - seek + .1), "-i", str(video),
                 "-map", "0:v:0", "-an", "-frames:v", "1", "-vf", vf, "-q:v", "4",
                 "-c:v", "mjpeg", "-f", "image2pipe", "-"], binary=True, check=False)
        if r.returncode == 0 and r.stdout:
            Path(jpg).write_bytes(r.stdout)
            return
    raise ValueError("未解出段内画面 %.6f 秒，检查切口与视频帧时间戳" % t)


def signature(video, s, e):
    """仅用于筛选。保留四段变化的强度与方向，避免将相同终帧视为相同运动。"""
    duration = e - s
    r = run([need("ffmpeg"), "-v", "error", "-ss", "%.6f" % s, "-t", "%.6f" % duration,
             "-i", str(video), "-an", "-vf", "fps=%.8f,scale=32:18:flags=area,format=gray" % (5 / duration),
             "-frames:v", "5", "-f", "rawvideo", "-"], binary=True)
    if len(r.stdout) != 5 * 576:
        return None
    # 排掉顶端标识和底部字幕。仅作为复查信号，无法据此确认重复。
    frames = [r.stdout[i * 576 + 64:i * 576 + 480] for i in range(5)]
    changes = []
    for a, b in zip(frames, frames[1:]):
        delta = [y - x for x, y in zip(a, b)]
        energy = sum(map(abs, delta)) / len(delta)
        lr = sum(v * (1 if i % 32 >= 16 else -1) for i, v in enumerate(delta)) / len(delta)
        ud = sum(v * (1 if i >= 208 else -1) for i, v in enumerate(delta)) / len(delta)
        changes.append([round(x, 2) for x in (energy, lr, ud)])
    return changes


def same_motion(a, b):
    if not a or not b:
        return False
    return all(abs(x - y) <= max(2.5, 0.28 * max(abs(x), abs(y)))
               for left, right in zip(a, b) for x, y in zip(left, right))


def make_shot(video, out, sid, s, e, long_shot, every, fps):
    frames = wd(out) / "镜头"
    auto = analyze(str(video), s, e, fps)
    if not auto["candidates"]:
        sys.exit(f"{sid} 在 {s:.4f} 至 {e:.4f} 秒没有视频帧，请重新核对区间")
    t = auto["cover_at"]
    jpg = frames / ("%s_%s.jpg" % (sid, fmt_file(s)))
    protect([jpg])
    grab(video, t, jpg, bounds=(s, e))
    if not jpg.is_file():
        sys.exit(f"{sid} 未解出封面，复核源片和选帧 {t:.4f} 秒")
    shot = {"id": sid, "start": round(s, 6), "end": round(e, 6),
            "frame": jpg.relative_to(wd(out)).as_posix(), "thumb": thumb_gray(jpg),
            "motion": signature(video, s, e), "samples": [], "analysis": auto, "cover_at": t}
    # 同屏保留入场、中段和尾态。长镜头再补间隔采样。
    offsets = [(e - s) * u for u in (0.10, 0.40, 0.91)] if e - s >= 0.14 else []
    if e - s > long_shot:
        k = every / 2
        while k < (e - s) - 1:
            offsets.append(k)
            k += every
    for event in auto["events"][:5]:
        off = event["t"] - s
        if 0 < off < e - s and all(abs(x - off) > 0.16 for x in offsets):
            offsets.append(off)
    for i, off in enumerate(sorted(set(offsets))):
        sj = frames / ("%s_t%02d.jpg" % (sid, i))
        protect([sj])
        if not 0 <= off < e - s:
            raise ValueError("采样超出镜头范围")
        grab(video, s + off, sj, width=320, bounds=(s, e))
        shot["samples"].append({"t": round(s + off, 4), "frame": sj.relative_to(wd(out)).as_posix()})
    return shot


def spread(g):
    mean = sum(g) / len(g)
    return (sum((x - mean) ** 2 for x in g) / len(g)) ** 0.5


# ---------- 分组 ----------

def rebuild_layouts(data):
    """按镜头的 group 和 drop 重新排出版式编号。"""
    layouts, seen = [], {}
    for s in data["shots"]:
        if s.get("drop"):
            continue
        g = s["group"]
        if g not in seen:
            seen[g] = len(layouts)
            layouts.append({"group": g, "shots": []})
        layouts[seen[g]]["shots"].append(s["id"])
    order = {s["id"]: i for i, s in enumerate(data["shots"])}
    by_id = {s["id"]: s for s in data["shots"]}
    for i, L in enumerate(layouts, 1):
        L["id"] = i
        # 合并进来的镜头可能隔开好几段；动图和时间标注用最长的那一段
        runs = []
        for x in L["shots"]:
            if runs and order[x] == order[runs[-1][-1]] + 1:
                runs[-1].append(x)
            else:
                runs.append([x])
        picked = [x for x in L["shots"] if by_id[x].get("cover")]
        if picked:  # 指定了封面，就用封面所在的那一段
            best = next(r for r in runs if picked[0] in r)
        else:
            best = max(runs, key=lambda r: by_id[r[-1]]["end"] - by_id[r[0]]["start"])
        L["start"], L["end"] = by_id[best[0]]["start"], by_id[best[-1]]["end"]
        L["runs"] = len(runs)
        L["intervals"] = [[by_id[r[0]]["start"], by_id[r[-1]]["end"]] for r in runs]
        L["cover"] = picked[0] if picked else max((by_id[x] for x in best), key=lambda s: s["end"] - s["start"])["id"]
        cov = by_id[L["cover"]]
        L["cover_at"] = cov.get("cover_at")
        L["action"] = cov.get("action", "")
    data["layouts"] = layouts


def auto_tag(data, same):
    shots = data["shots"]
    dur = data["video"]["duration"]
    # 1. 全片按画面相似度聚类
    parent = list(range(len(shots)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(shots)):
        for j in range(i + 1, len(shots)):
            if diff(shots[i]["thumb"], shots[j]["thumb"]) <= same:
                parent[find(j)] = find(i)
    for i, s in enumerate(shots):
        s["cluster"] = find(i)
    # 相同构图、不同动作保持独立。高频画面和疑似重复仅供复核，不自动删。
    totals = {}
    for s in shots:
        c = s["cluster"]
        totals[c] = totals.get(c, 0) + s["end"] - s["start"]
    for i, s in enumerate(shots):
        c = s["cluster"]
        s.update(group=i, drop=None)
        if spread(s["thumb"]) < 4 and s.get("motion") and max(v[0] for v in s["motion"]) < 1:
            s["drop"] = "静态纯色候选，核对转场"
        elif i != c:
            other = shots[c]
            s["review"] = ("构图和动作均相似，复核 " if same_motion(s.get("motion"), other.get("motion"))
                           else "同构图，检查动作变体 ") + other["id"]
        if totals[c] >= 0.12 * dur:
            s["review"] = "常驻候选，查叠加层 " + s.get("review", "")
    rebuild_layouts(data)


# ---------- 命令 ----------

def cmd_scan(a):
    video = Path(a.video).expanduser().resolve()
    out = Path(a.out).expanduser().resolve()
    work = wd(out)
    frames = work / "镜头"
    if work.exists() and any(work.iterdir()):
        sys.exit("已有拆解数据。请换新的 --out，避免重扫覆盖修正。")
    if not all(math.isfinite(x) and x > 0 for x in (a.min_shot, a.every, a.long)):
        sys.exit("切镜时长和采样间隔必须为正")
    frames.mkdir(parents=True, exist_ok=True)
    info = probe(video)
    print("视频 %s，%d×%d，%.0f 帧，%.1f 秒" % (video.name, info["width"], info["height"], info["fps"], info["duration"]))

    cuts_file = work / "cuts.txt"
    print("切镜中（阈值 %.2f）……" % a.threshold)
    run([need("ffmpeg"), "-v", "error", "-i", str(video), "-an", "-vf",
         "scale=480:-2,select='gt(scene,%.3f)',metadata=print:file=%s" % (a.threshold, cuts_file.as_posix()),
         "-f", "null", "-"])
    cuts = [float(m) for m in re.findall(r"pts_time:([\d.]+)", cuts_file.read_text())]
    bounds = [0.0]
    for t in cuts:
        if t - bounds[-1] >= a.min_shot:
            bounds.append(t)
    if info["duration"] - bounds[-1] < a.min_shot and len(bounds) > 1:
        bounds.pop()
    bounds.append(info["duration"])

    shots = []
    n = len(bounds) - 1
    print("抽关键帧：%d 个镜头……" % n)
    for i in range(n):
        shots.append(make_shot(video, out, "S%03d" % (i + 1), bounds[i], bounds[i + 1], a.long, a.every, info["fps"]))
    data = {"video": dict(info, path=str(video)), "threshold": a.threshold,
            "long": a.long, "every": a.every, "shots": shots}
    auto_tag(data, a.same)
    save(out, data)
    write_review(out, data)
    print("已生成 %d 条候选，尚未进行动作复核与去重。" % len(shots))
    print("下一步：看 %s 里的全部镜头_N.png，用 review 复核出新索引，再跑 sheet" % work)


def parse_ids(spec, data):
    ids = [s["id"] for s in data["shots"]]
    low = {x.lower(): x for x in ids}
    out = []
    for part in spec.split(","):
        part = part.strip().lower()
        if "-" in part:
            a, b = part.split("-")
            if a not in low or b not in low:
                sys.exit("没有这些镜头：%s" % part)
            out += ids[ids.index(low[a]): ids.index(low[b]) + 1]
        elif part:
            if part not in low:
                sys.exit("没有这个镜头：%s" % part)
            out.append(low[part])
    return out


def cmd_mark(a):
    out = Path(a.out).expanduser().resolve()
    data = load(out)
    if data.get("reviewed"):
        sys.exit("已复核的索引请用 review --dest 另出一版，保留原有来源和裁切")
    # 切开会立刻抽帧，先列出全部可能改写的持久文件。
    if a.cut:
        count = len(data["shots"]) + sum(1 + x.count(",") for x in a.cut)
        protect([wd(out) / "shots.json", wd(out) / "全部镜头.html"] +
                [wd(out) / ("全部镜头_%d.png" % i) for i in range(1, 1 + (count + 23) // 24)], a.replace)
    for spec in a.cut or []:
        sid, _, times = spec.partition("@")
        sid = parse_ids(sid, data)[0]
        idx = next(i for i, s in enumerate(data["shots"]) if s["id"] == sid)
        old = data["shots"][idx]
        ts = sorted({float(x) for x in times.split(",") if x.strip()})
        ts = [x for x in ts if old["start"] + 0.04 < x < old["end"] - 0.04]
        if len(ts) > 25 or any(b - a < 0.04 for a, b in zip(ts, ts[1:])):
            sys.exit("单次切分最多 25 个点，间隔至少 40ms")
        if not ts:
            sys.exit("%s 是 %s–%s 秒，切点要落在这中间" % (sid, old["start"], old["end"]))
        edges = [old["start"]] + ts + [old["end"]]
        top = max(s["group"] for s in data["shots"]) + 1
        pieces = []
        for k in range(len(edges) - 1):
            sh = make_shot(data["video"]["path"], out, "%s%s" % (sid, chr(97 + k)), edges[k], edges[k + 1],
                           data.get("long", 10), data.get("every", 5), data["video"]["fps"])
            sh.update(group=top + k, drop=old.get("drop"), cluster=old.get("cluster"))
            pieces.append(sh)
        data["shots"][idx: idx + 1] = pieces
        print("%s 切成 %s" % (sid, "、".join(p["id"] for p in pieces)))
    by_id = {s["id"]: s for s in data["shots"]}
    for spec in a.drop or []:
        ids, _, why = spec.partition("=")
        for x in parse_ids(ids, data):
            by_id[x]["drop"] = why or "手动去掉"
    for spec in a.keep or []:
        for x in parse_ids(spec, data):
            by_id[x]["drop"] = None
    for spec in a.action or []:
        ids, _, label = spec.partition("=")
        if not label.strip():
            sys.exit("请用 --action S003=推近跟随 的格式写动作")
        for x in parse_ids(ids, data):
            by_id[x]["action"] = label.strip()
    for spec in a.profile or []:
        ids, _, value = spec.partition("=")
        values = [v.strip() for v in value.split("|")]
        if len(values) != 4 or not all(values):
            sys.exit("--profile 需要 镜头=构图|动作|触发|收尾")
        for sid in parse_ids(ids, data):
            by_id[sid].update(zip(review.KEYS, values))
    for spec in a.merge or []:
        ids = parse_ids(spec, data)
        if len(set(ids)) < 2:
            sys.exit("合并需要至少两个不同镜头")
        review.same_profile([by_id[x] for x in ids])
        g = by_id[ids[0]]["group"]
        for x in ids:
            by_id[x]["group"] = g
    for spec in a.split or []:
        top = max(s["group"] for s in data["shots"]) + 1
        for k, x in enumerate(parse_ids(spec, data)):
            by_id[x]["group"] = top + k
    for spec in a.cover or []:
        ids, _, at = spec.partition("@")
        for x in parse_ids(ids, data):
            if at:
                if not by_id[x]["start"] <= float(at) < by_id[x]["end"]:
                    sys.exit("封面时刻不在镜头内")
                by_id[x]["cover_at"] = float(at)
            g = by_id[x]["group"]
            for s in data["shots"]:
                if s["group"] == g:
                    s.pop("cover", None)
            by_id[x]["cover"] = True
    rebuild_layouts(data)
    review.validate_groups(data)
    targets = [wd(out) / "shots.json", wd(out) / "全部镜头.html"]
    targets += [wd(out) / ("全部镜头_%d.png" % i) for i in range(1, 1 + (len(data["shots"]) + 23) // 24)]
    protect(targets, a.replace)
    save(out, data)
    write_review(out, data)
    report(data)


def report(data):
    kept = len(data["layouts"])
    reasons = {}
    for s in data["shots"]:
        if s.get("drop"):
            key = s["drop"].split("，")[0]
            reasons[key] = reasons.get(key, 0) + 1
    print("%d 个镜头 → %d 个版式。去掉：%s" % (len(data["shots"]), kept,
          "，".join("%s %d" % kv for kv in reasons.items()) or "无"))


CSS = """
body{margin:0;padding:28px;background:#16171a;color:#e8e9ea;font:15px -apple-system,"PingFang SC",sans-serif}
h1{font-size:22px;margin:0 0 6px} p{color:#a0a4a8;margin:0 0 20px}
.g{display:grid;grid-template-columns:repeat(var(--c),1fr);gap:14px}
.c{position:relative} .c img{width:100%;display:block;border-radius:4px}
.n{position:absolute;left:6px;top:6px;background:#2f55d4;color:#fff;font-weight:700;font-size:var(--nf);
   padding:2px 9px;border-radius:4px} .t{color:#a0a4a8;font-size:13px;margin-top:4px}
.d img{opacity:.45} .d .n{background:#555}
.sm{display:grid;grid-template-columns:repeat(4,1fr);gap:4px;margin-top:6px}
.sm figure{margin:0} .sm figcaption{font-size:11px;color:#a0a4a8}
"""


def page(title, sub, cells, cols, nf):
    return ("<!DOCTYPE html><meta charset='utf-8'><title>%s</title><style>%s</style>"
            "<body style='--c:%d;--nf:%dpx'><h1>%s</h1><p>%s</p><div class='g'>%s</div>"
            % (html.escape(title), CSS, cols, nf, html.escape(title), html.escape(sub), "".join(cells)))


def write_review(out, data, shoot=True):
    """全部镜头：一页 HTML 给人看；再按每页 24 个镜头截成 PNG，给 AI 看图修正。"""
    work = wd(out)
    cells = []
    for s in data["shots"]:
        cls = "c d" if s.get("drop") else "c"
        note = s["drop"] or s.get("review") or "组 %d" % s["group"]
        if s.get("action"):
            note = s["action"] + " · " + note
        auto = s.get("analysis", {})
        if auto.get("events"):
            note += " · 动作候选 " + " / ".join("%.2f" % x["t"] for x in auto["events"][:3])
        extra = "".join("<figure><img src='%s'><figcaption>%s</figcaption></figure>"
                        % (html.escape(x["frame"]), fmt(x["t"]))
                        for x in s.get("samples", []))
        cells.append("<div class='%s'><img src='%s'><span class='n'>%s</span><div class='t'>%s–%s · %s</div>%s</div>"
                     % (cls, html.escape(s["frame"]), s["id"],
                        fmt(s["start"]), fmt(s["end"]), html.escape(note),
                        "<div class='sm'>%s</div>" % extra if extra else ""))
    sub = "灰色为待排除项。小图按时间排序。先查进出场和动作，再决定保留、拆开或合并。"
    (work / "全部镜头.html").write_text(page("全部镜头", sub, cells, 6, 13), encoding="utf-8")
    if not shoot:
        return
    per, cols, width = 24, 6, 1800
    cell_w = (width - 56 - 14 * (cols - 1)) / cols
    pages = []
    for k in range(0, len(cells), per):
        chunk, shots = cells[k:k + per], data["shots"][k:k + per]
        height = 110
        for r in range(0, len(chunk), cols):
            row = shots[r:r + cols]
            extra_rows = max((-(-len(s.get("samples", [])) // 4) for s in row), default=0)
            height += cell_w * 9 / 16 + 93 + extra_rows * (cell_w / 4 * 9 / 16 + 22) + 14
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            hp = Path(tmp) / "review.html"
            doc = page("全部镜头 %d–%d" % (k + 1, k + len(chunk)), sub, chunk, cols, 13)
            hp.write_text(doc.replace("src='镜头/", "src='../镜头/"), encoding="utf-8")
            png = work / ("全部镜头_%d.png" % (k // per + 1))
            if screenshot(hp, png, width, int(height) + 20):
                pages.append(png.name)
    if pages:
        print("给 AI 看的分页图：%s" % "、".join(pages))


def screenshot(html_path, png, width, height, scale=1):
    configured = os.environ.get("VIDEO_LAYOUT_BROWSER")
    if configured:
        browser = shutil.which(os.path.expanduser(configured))
        if not browser:
            raise ValueError("VIDEO_LAYOUT_BROWSER 未指向可执行的浏览器文件")
    else:
        candidates = BROWSERS + ["google-chrome", "chromium", "chromium-browser", "msedge", "chrome"]
        browser = next((path for name in candidates if (path := shutil.which(name))), None)
    if not browser:
        return False
    with tempfile.TemporaryDirectory() as prof:
        result = run([browser, "--headless=new", "--disable-background-networking", "--no-first-run", "--disable-gpu", "--hide-scrollbars", "--user-data-dir=" + prof,
             "--force-device-scale-factor=%s" % scale, "--window-size=%d,%d" % (width, height),
             "--screenshot=" + str(png), html_path.as_uri()], check=False)
    return result.returncode == 0 and png.is_file()


def cmd_review(a):
    out = Path(a.out).expanduser().resolve()
    dest = Path(a.dest).expanduser().resolve()
    raw = sys.stdin.read() if a.plan == "-" else Path(a.plan).expanduser().read_text(encoding="utf-8")
    plan = json.loads(raw)
    source = load(out)
    if plan.get("schema") != 3:
        print("正在兼容读取旧复核计划，新的 V5 拆解请使用 schema 3 和 bases。", file=sys.stderr)
    data = review.curate(source, plan, analyze, frame_rgb)
    if dest.exists():
        sys.exit("复核结果必须写到新目录")
    wd(dest).mkdir(parents=True)
    save(dest, data)
    print("复核完成，%d 个基础版式，%d 种排法，%d 条剪辑节奏。索引 %s" %
          (len(data.get("bases", data["layouts"])), len(data["layouts"]), len(data["rhythms"]), wd(dest) / "shots.json"))


def cmd_sheet(a):
    out = Path(a.out).expanduser().resolve()
    data = load(out)
    if data.get("schema") == 3:
        return layer_sheets.render(a, out, data, protect, grab, screenshot, fmt_file)
    review.sheet(a, out, data, protect, grab, screenshot, fmt_file, analyze)


def cmd_lookup(a):
    data = load(Path(a.out).expanduser().resolve())
    if a.export_plan:
        if any(arg is not None for arg in (a.layout, a.motion, a.style, a.take, a.variant)):
            raise ValueError("导出完整复核定义时不能同时筛选")
        print(json.dumps(catalog.export_plan(data), ensure_ascii=False, indent=2))
        return
    hits = list(catalog.lookup(data, a.layout, a.motion, a.style, a.take, a.variant))
    print(json.dumps(hits, ensure_ascii=False, indent=1))


def cmd_card(a):
    out = Path(a.out).expanduser().resolve()
    data = load(out)
    L = catalog.select(data, a.layout, a.take, a.variant)
    v = data["video"]
    s = L["start"] if a.start is None else a.start
    e = L["end"] if a.end is None else a.end
    check_range(v, s, e)
    if data.get("schema") == 3 and not (L["start"] <= s < e <= L["end"]):
        raise ValueError("自定范围须在已选片段内，请用 lookup 核对后指定 --take")
    if not a.name or Path(a.name).name != a.name or a.name in (".", "..") or "\n" in a.name:
        sys.exit("卡名必须是单个文件名")
    if a.width < 32 or a.fps < 1 or (a.max is not None and a.max <= 0):
        sys.exit("检查 GIF 宽度、帧率、时长")
    group = Path(a.dest).expanduser().resolve()
    dest = group / a.name
    if dest.is_symlink():
        sys.exit("请指定真实卡目录")
    gif, clip, md = (dest / (a.name + ext) for ext in (".gif", "_参考.mp4", ".md"))
    suffix = "_" + L["take"] if data.get("schema") == 3 else ""
    code = arrangements.identity(data, L).code
    strip = wd(out) / ("L%s%s_动作条.jpg" % (code, suffix))
    protect([gif, clip] + ([strip] if a.strip else []), a.replace)
    # 已编写的正文始终由人或 AI 核实后单独更新，禁止由模板覆盖。
    draft = None
    if a.template and not md.exists() and not a.media_only:
        draft = Path(a.template).expanduser().read_text(encoding="utf-8")
        fields = {"卡名": a.name, "分组": group.name,
                  "学自": "%s 版式 %s（%.6f–%.6f 秒）" % (out.name, code, s, e),
                  "画布": "%d×%d" % (v["width"], v["height"]), "帧率": str(v["fps"]),
                  "起点": "%.6f" % s, "终点": "%.6f" % e, "时长": "%.6f" % (e - s)}
        fields.update(review.template_fields(L, data))
        for k, value in fields.items():
            draft = draft.replace("{" + k + "}", value)
    # 先完成编解码和校验。媒体不含音频，不改变原片帧序或补插动画。
    with tempfile.TemporaryDirectory() as tmp:
        ref, preview = Path(tmp) / "clip.mp4", Path(tmp) / "preview.gif"
        ff = [need("ffmpeg"), "-nostdin", "-v", "error", "-n"]
        run(ff + ["-ss", "%.6f" % s, "-t", "%.6f" % (e - s), "-i", v["path"], "-map", "0:v:0",
                  "-an", "-map_metadata", "-1", "-fps_mode", "passthrough", "-c:v", "libx264",
                  "-crf", "16", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(ref)])
        info = probe(ref)
        if abs(info["duration"] - (e - s)) > max(0.05, 2 / v["fps"]):
            sys.exit("参考片段时长异常，未写入卡目录")
        limit = [] if a.max is None else ["-t", str(a.max)]
        run(ff + ["-i", str(ref)] + limit + ["-vf",
             "fps=%d,scale=%d:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=192:stats_mode=diff[p];"
             "[b][p]paletteuse=dither=bayer:bayer_scale=3" % (a.fps, a.width), "-loop", "0", str(preview)])
        if a.strip:
            rows = max(1, math.ceil((e - s) * 4 / 8))
            run(ff + ["-i", str(ref), "-vf", "fps=4,scale=320:-2,tile=8x%d:padding=4:color=0x202020" % rows,
                      "-frames:v", "1", str(Path(tmp) / "strip.jpg")])
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ref, clip)
        shutil.copyfile(preview, gif)
        if a.strip:
            shutil.copyfile(Path(tmp) / "strip.jpg", strip)
        if draft is not None:
            with md.open("x", encoding="utf-8") as f:
                f.write(draft)
    print("参考 %s  [%.6f, %.6f)  %.3fs  %d×%d" % (clip, s, e, info["duration"], info["width"], info["height"]))
    print("浏览动图", gif, " 已限长" if a.max and a.max < e - s else " 完整范围")
    if md.exists():
        print("已生成草稿" if draft is not None else "已有正文未改，请核对时间范围", md)


# ---------- 逐帧量镜头 ----------

def peaks(profile, lo, hi, top):
    """一维亮度曲线里找「比两边各 6 像素都亮」的细线，按明显程度取前 top 条。"""
    found = []
    for i in range(max(lo, 6), min(hi, len(profile) - 6)):
        v = profile[i]
        prom = v - max(profile[i - 6], profile[i + 6])
        if prom >= 5 and v >= max(profile[i - 2:i + 3]):
            if found and i - found[-1][0] <= 3:
                if prom > found[-1][1]:
                    found[-1] = (i, prom)
            else:
                found.append((i, prom))
    return sorted(sorted(found, key=lambda x: -x[1])[:top])


def native_frames(video, start, end, rate, w, h):
    """按原时间戳选帧。每个采样格取首帧，不用 fps 滤镜重定时。分块限制内存。"""
    if rate < 0 or not math.isfinite(rate):
        sys.exit("采样率用正数，0 表示全部原始帧")
    step = 1.0 if w > 320 else 6.0
    index, previous = 0, -1
    while start + index * step < end - 1e-7:
        begin = start + index * step
        stop = min(end, begin + step)
        index += 1
        # 预读一帧以上，避免在解码器 seek 边界漏帧；严格按显示时间裁切。
        seek = max(0, begin - 0.1)
        vf = "trim=start=%.9f:end=%.9f," % (begin, stop)
        if rate:
            vf += ("select='isnan(prev_selected_t)+gt(floor((t-%.9f)*%.9f+0.000001),"
                   "floor((prev_selected_t-%.9f)*%.9f+0.000001))'," % (start, rate, start, rate))
        vf += "scale=%d:%d:flags=area,format=gray,showinfo=checksum=0" % (w, h)
        r = run([need("ffmpeg"), "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info",
                 "-copyts", "-start_at_zero", "-ss", "%.9f" % seek, "-t", "%.9f" % (stop - seek + 0.06),
                 "-i", video, "-map", "0:v:0", "-an", "-vf", vf, "-fps_mode", "passthrough",
                 "-f", "rawvideo", "-"], binary=True)
        tb = re.search(rb"config in time_base:\s*(\d+)/(\d+)", r.stderr)
        pts = re.findall(rb"\bn:\s*\d+\s+pts:\s*(-?\d+)\s+pts_time:", r.stderr)
        if len(r.stdout) != len(pts) * w * h or (pts and not tb):
            sys.exit("未能逐帧匹配原始时间戳，停止测量")
        for i, raw in enumerate(pts):
            t = int(raw) * int(tb[1]) / int(tb[2])
            bucket = math.floor((t - start) * rate + 1e-6) if rate else t
            if bucket <= previous or t < start - 1e-6 or t >= end:
                continue
            previous = bucket
            yield t, r.stdout[i * w * h:(i + 1) * w * h]


def cmd_motion(a):
    """只读复核同一版式的多次出现；老 shots.json 也可以查。"""
    data = load(Path(a.out).expanduser().resolve())
    v = data["video"]
    if a.layout is not None:
        layout = catalog.select(data, a.layout, a.take, a.variant)
        if data.get("schema") == 3:
            ranges = [(r.code+" "+t["take"]+" "+t["note"], t["start"], t["end"])
                      for r in arrangements.matching(data, a.layout, a.variant)
                      for t in catalog.records(r.row) if not a.take or t["take"] == a.take]
        elif data.get("reviewed"):
            ranges = [(layout["name"], layout["start"], layout["end"])]
            ranges.extend((s["kind"] + " " + s["note"], s["start"], s["end"]) for s in layout["sources"])
        else:
            ranges = [(s["id"], s["start"], s["end"]) for s in data["shots"] if s["id"] in layout["shots"]]
    elif a.take or a.variant:
        raise ValueError("--take 或 --variant 需指定 --layout")
    elif a.start is not None and a.end is not None:
        ranges = [("选段", a.start, a.end)]
    else:
        sys.exit("请传 --layout 或 --start 和 --end")
    for sid, start, end in ranges:
        check_range(v, start, end)
        print("%s %.4f–%.4f s  四段变化 [强度, 左右差, 上下差] %s" %
              (sid, start, end, signature(v["path"], start, end)))
        previous = None
        diffs = []
        for t, f in native_frames(v["path"], start, end, a.fps, 96, 54):
            area = f[6 * 96:45 * 96]
            if previous is not None:
                diffs.append((sum(abs(x - y) for x, y in zip(previous, area)) / len(area), last, t))
            previous, last = area, t
        picks = []
        for energy, left, right in sorted(diffs, reverse=True):
            if energy > 0.5 and all(abs(right - t) >= 0.25 for _, t in picks):
                picks.append((left, right))
            if len(picks) >= 6:
                break
        print("优先复查的变化区间（原片秒，非自动切点）", " ".join("%.4f–%.4f" % pair for pair in sorted(picks)) or "无")


def cmd_edges(a):
    v = load(Path(a.out).expanduser().resolve())["video"]
    check_range(v, a.start, a.end)
    w, h = 960, round(960 * v["height"] / v["width"])
    x0, y0, x1, y1 = map(float, a.region.split(","))
    if not (0 <= x0 < x1 <= 100 and 0 <= y0 < y1 <= 100):
        sys.exit("区域必须在 0–100% 内")
    X0, Y0, X1, Y1 = int(x0 / 100 * w), int(y0 / 100 * h), int(x1 / 100 * w), int(y1 / 100 * h)
    xs, ys = range(X0, X1, 3), range(Y0, Y1, 3)
    if not xs or not ys:
        sys.exit("区域过小")
    print("原片 PTS(s)  相对本次起点(s)  横线 y% | 竖线 x% | 候选高%  比例（仅当两条亮线属于同一框）")
    ref = a.base_height
    count = 0
    for t, f in native_frames(v["path"], a.start, a.end, a.fps, w, h):
        rows = [sum(f[y*w + X0:y*w + X1:3]) / len(xs) for y in range(h)]
        cols = [sum(f[Y0*w + x:Y1*w + x:3*w]) / len(ys) for x in range(w)]
        hy = peaks(rows, Y0, Y1, a.top)
        vx = peaks(cols, X0, X1, a.top)
        strong = sorted(hy, key=lambda x: -x[1])
        gap = next((abs(y - strong[0][0]) / h * 100 for y, _ in strong[1:]
                    if abs(y - strong[0][0]) > h * 0.05), None)
        if gap and not ref:
            ref = gap
        print("%10.6f  %+9.6f  %s | %s | %s" % (t, t - a.start,
              " ".join("%.1f" % (y / h * 100) for y, _ in hy) or "-",
              " ".join("%.1f" % (x / w * 100) for x, _ in vx) or "-",
              "%.2f%% %.3fx" % (gap, gap / ref) if gap else "未识别"))
        count += 1
    if not count:
        sys.exit("指定范围内没有视频帧")


# ---------- 取色 ----------

def frame_rgb(video, t, w, h):
    r = run([need("ffmpeg"), "-v", "error", "-ss", "%.3f" % t, "-i", str(video), "-frames:v", "1",
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], binary=True)
    if len(r.stdout) < w * h * 3:
        sys.exit("这一秒取不到画面：%.2f" % t)
    return r.stdout


def cmd_pick(a):
    out = Path(a.out).expanduser().resolve()
    v = load(out)["video"]
    w, h = v["width"], v["height"]
    d = frame_rgb(v["path"], a.at, w, h)

    def px(x, y):
        i = (y * w + x) * 3
        return d[i], d[i + 1], d[i + 2]

    def lum(c):
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    def hx(c):
        return "#%02X%02X%02X" % tuple(c)

    for spec in a.xy or []:
        xp, yp = (float(s) for s in spec.split(","))
        x, y = int(xp / 100 * w), int(yp / 100 * h)
        r = 4
        ps = [px(min(w - 1, max(0, xx)), min(h - 1, max(0, yy)))
              for yy in range(y - r, y + r + 1) for xx in range(x - r, x + r + 1)]
        c = [round(sum(p[i] for p in ps) / len(ps)) for i in range(3)]
        print("点 %s%%：%s" % (spec, hx(c)))
    for spec in a.text or []:
        x0, y0, x1, y1 = (float(s) for s in spec.split(","))
        X0, Y0, X1, Y1 = int(x0 / 100 * w), int(y0 / 100 * h), int(x1 / 100 * w), int(y1 / 100 * h)
        ps = sorted((px(x, y) for y in range(Y0, Y1) for x in range(X0, X1)), key=lum, reverse=True)[:30]
        c = [round(sum(p[i] for p in ps) / len(ps)) for i in range(3)]
        print("字 %s%%：%s（这块里最亮的字的颜色）" % (spec, hx(c)))


# ---------- 灰模 ----------

SHAPES = ["背景", "框", "圆", "文字", "图片", "人像", "图标"]


def card_elements(md_text):
    if "## 元素排版" not in md_text:
        sys.exit("卡里没有「## 元素排版」这一节")
    sec = md_text.split("## 元素排版", 1)[1].split("\n## ", 1)[0]
    rows = [l for l in sec.splitlines() if l.strip().startswith("|")]
    if len(rows) < 3:
        sys.exit("元素排版表是空的")
    head = [c.strip() for c in rows[0].strip().strip("|").split("|")]

    def col(key, must=True):
        i = next((i for i, c in enumerate(head) if key in c), None)
        if i is None and must:
            sys.exit("元素排版表缺「%s」这一列" % key)
        return i

    i_name, i_shape, i_pos, i_size = col("元素"), col("形状"), col("位置"), col("大小")
    i_layer, i_role = col("层级", False), col("作用", False)
    i_radius = col("圆角", False)
    nums = lambda s: [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", s)]
    els, skipped = [], []
    for r in rows[2:]:
        c = [x.strip() for x in r.strip().strip("|").split("|")]
        if len(c) < len(head) or not c[i_name]:
            continue
        pos, size = nums(c[i_pos]), nums(c[i_size])
        shape = next((s for s in SHAPES if s in c[i_shape]), "框")
        e = {"name": c[i_name], "shape": shape, "role": c[i_role] if i_role is not None else "",
             "layer": (nums(c[i_layer]) or [1])[0] if i_layer is not None else 1}
        if len(pos) >= 2 and len(size) >= 2:
            e.update(x=pos[0], y=pos[1], w=size[0], h=size[1])
            if i_radius is not None and nums(c[i_radius]):
                e["radius"] = nums(c[i_radius])[0]
            els.append(e)
        else:
            skipped.append(c[i_name])
    return sorted(els, key=lambda e: e["layer"]), skipped


def sketch_page(els, bg=None):
    """bg 为空：纸底灰模；bg 是图片文件名：叠在原片上的红框对位图。画布 1280×720，按百分比摆。"""
    css = ("*{margin:0;box-sizing:border-box}html,body{width:1280px;height:720px;overflow:hidden}"
           "body{position:relative;font:14px -apple-system,'PingFang SC',sans-serif;%s}"
           ".e{position:absolute}.l{position:absolute;white-space:nowrap;font-size:14px;color:%s}")
    if bg:
        h = ["<!doctype html><meta charset=utf-8><style>",
             css % ("background:#000 url('%s') 0 0/1280px 720px no-repeat;" % bg, "#ff453a"), "</style>"]
    else:
        h = ["<!doctype html><meta charset=utf-8><style>", css % ("background:#F1F0EB;", "#5f5f5f"), "</style>"]
    for e in els:
        box = "left:%.2f%%;top:%.2f%%;width:%.2f%%;height:%.2f%%;" % (e["x"], e["y"], e["w"], e["h"])
        name = html.escape(e["name"])
        if e["shape"] == "背景":
            note = e["role"].split("：", 1)[-1][:24] if e["role"] else ""
            h.append("<div class=l style='left:3%%;top:91%%'>%s%s</div>"
                     % (name, "：" + html.escape(note) if note and not bg else ""))
            continue
        if bg:
            st = box + "outline:2px solid #ff453a;" + ("border-radius:50%;" if e["shape"] == "圆" else "")
        else:
            st = box + {
                "框": "background:#E6E5E0;border:2px solid #3a3a3a;border-radius:18px;",
                "圆": "background:#6e6e6e;border-radius:50%;",
                "文字": "background:#9a9a9a;border-radius:3px;",
                "图片": "background:linear-gradient(to top right,transparent 49.6%,#9a9a9a 49.6% 50.4%,transparent 50.4%),"
                        "linear-gradient(to bottom right,transparent 49.6%,#9a9a9a 49.6% 50.4%,transparent 50.4%),#D9D8D2;"
                        "border:2px solid #8a8a8a;",
                "人像": "background:radial-gradient(circle at 50% 38%,#8f8f8f 0 17%,transparent 17.5%),"
                        "radial-gradient(ellipse 46% 34% at 50% 100%,#8f8f8f 0 99%,transparent 100%),#D3D2CC;border-radius:10px;",
                "图标": "background:#7a7a7a;border-radius:22%;",
            }[e["shape"]]
        if "radius" in e:
            st += "border-radius:%.2fpx;" % (e["radius"] * 12.8)
        h.append("<div class=e style='%s'></div>" % st)
        if e["shape"] in ("框", "图片", "人像"):
            inset = max(10, min(e.get("radius", 0) * 12.8, e["w"] * 3.2))
            lab = "left:calc(%.2f%% + %.1fpx);top:calc(%.2f%% + 5px)" % (e["x"], inset, e["y"])
        elif e["shape"] == "圆" and e["w"] * 12.8 >= 14 * len(e["name"]) + 8:
            lab = ("left:%.2f%%;top:%.2f%%;transform:translate(-50%%,-50%%);color:%s"
                   % (e["x"] + e["w"] / 2, e["y"] + e["h"] / 2, "#ff453a" if bg else "#fff"))
        elif e["shape"] == "文字" and e["h"] / 100 * 720 >= 16:
            # 名字写在文字条里面
            lab = ("left:calc(%.2f%% + 8px);top:calc(%.2f%% - 9px);color:%s"
                   % (e["x"], e["y"] + e["h"] / 2, "#ff453a" if bg else "#F4F4F2"))
        elif e["x"] + e["w"] < 82:
            lab = "left:calc(%.2f%% + 10px);top:calc(%.2f%% - 9px)" % (e["x"] + e["w"], e["y"] + e["h"] / 2)
        else:
            lab = "left:%.2f%%;top:calc(%.2f%% + 6px)" % (e["x"], e["y"] + e["h"])
        h.append("<div class=l style='%s'>%s</div>" % (lab, name))
    return "".join(h)


def cmd_sketch(a):
    card = Path(a.card).expanduser().resolve()
    md = card.read_text(encoding="utf-8")
    els, skipped = card_elements(md)
    if not els or skipped:
        sys.exit("请补齐所有元素的数值坐标和尺寸：" + "、".join(skipped))
    png = card.with_name(card.stem + "_灰模.png")
    expected = [png]
    if a.out and a.at is not None:
        expected.append(wd(Path(a.out).expanduser().resolve()) / (card.stem + "_对位.jpg"))
    protect(expected, a.replace)
    with tempfile.TemporaryDirectory() as tmp:
        page_ = Path(tmp) / "sketch.html"
        page_.write_text(decorate(sketch_page(els), md, els), encoding="utf-8")
        shot = Path(tmp) / "sketch.png"
        if not screenshot(page_, shot, 1280, 720, scale=1.5):
            sys.exit("没找到 Chrome 或 Edge，画不了灰模")
        if a.out and a.at is not None:
            out = Path(a.out).expanduser().resolve()
            v = load(out)["video"]
            ref = Path(tmp) / "ref.jpg"
            grab(v["path"], a.at, ref, width=1280)
            page_.write_text(decorate(sketch_page(els, bg="ref.jpg"), md, els, overlay=True), encoding="utf-8")
            chk = Path(tmp) / "check.png"
            if not screenshot(page_, chk, 1280, 720):
                sys.exit("对位失败，灰模尚未写入")
            dst = wd(out) / (card.stem + "_对位.jpg")
            run([need("ffmpeg"), "-v", "error", "-y", "-i", str(chk), "-q:v", "3", str(dst)])
            print("对位图（红框叠在原片 %.2f 秒上，对不上就改表）：%s" % (a.at, dst))
        shutil.copyfile(shot, png)
        print("灰模：%s" % png)


# ---------- 对比 ----------

def cmd_compare(a):
    out = Path(a.out).expanduser().resolve()
    v = load(out)["video"]
    mine = Path(a.mine).expanduser().resolve()
    dur = a.dur or json.loads(run([need("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "json",
                                   str(mine)]).stdout)["format"]["duration"]
    card = Path(a.card).expanduser().absolute() if a.card else None
    name = card.stem if card else mine.stem
    save_to = Path(a.save).expanduser().absolute() if a.save else mine.with_name(name + "_对比.mp4")
    targets = [save_to]
    if card:
        keep = card.with_name(card.stem + "_复刻.mp4")
        targets.extend([card] if keep.resolve() == mine else [card, keep])
    if save_to.resolve() in (mine, Path(v["path"]).resolve()):
        sys.exit("禁止覆盖输入视频")
    protect(targets, a.replace)
    run([need("ffmpeg"), "-v", "error", "-y", "-ss", "%.3f" % a.start, "-t", "%.3f" % float(dur), "-i", v["path"],
         "-i", str(mine), "-filter_complex",
         "[0:v]fps=30,scale=960:540,setsar=1[a];[1:v]fps=30,scale=960:540,setsar=1[b];[a][b]hstack=inputs=2[v]",
         "-map", "[v]", "-an", "-t", "%.3f" % float(dur), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "22",
         str(save_to)])
    print("对比视频（左原片，右复刻）：%s" % save_to)
    if card:
        keep = card.with_name(card.stem + "_复刻.mp4")
        if keep.resolve() != mine:
            shutil.copy(mine, keep)
        md = card.read_text(encoding="utf-8")
        md = re.sub(r"^复刻预览:.*$", "复刻预览: %s" % keep.name, md, count=1, flags=re.M)
        card.write_text(md, encoding="utf-8")
        print("复刻放到卡旁边：%s（卡头的「复刻预览」已填）" % keep)


def cmd_check(a):
    """只读。只检查卡与参考附件，不打开复刻预览、源片或工程。"""
    card = Path(a.card).expanduser().resolve()
    md = card.read_text(encoding="utf-8")
    head, sep, body = md.removeprefix("---\n").partition("\n---\n")
    if not sep:
        sys.exit("缺卡头")
    meta = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line and not line.startswith(" "))
    errors = []
    for key in ("卡名", "分组", "用途标签", "运动标签", "原片画布", "原片帧率", "原片起点秒", "原片终点秒", "参考时长秒"):
        if meta.get(key, "").strip() in ("", "[]", "待填", "待测"):
            errors.append("未填 " + key)
    if meta.get("卡片版本") in ("4", "5", "6"):
        for key in ("版式编号", "片段编号", "固定区域", "动效引用", "风格引用"):
            if key not in meta:
                errors.append("分层卡头缺少 " + key)
        for field, pattern in (("版式编号", r"[0-9]{2,}"), ("片段编号", r"E[0-9]{2,}")):
            if not re.fullmatch(pattern, meta.get(field, "").strip('"')):
                errors.append(field + " 格式错误")
        try:
            slots = json.loads(meta.get("固定区域", "[]"))
            if not isinstance(slots, list) or not slots or not all(isinstance(s,str) and s.strip() for s in slots):
                errors.append("固定区域需要列出区域及位置")
        except ValueError:
            errors.append("固定区域请用 JSON 数组")
        for field, prefix in (("动效引用", "M"), ("风格引用", "F")):
            try:
                ids = json.loads(meta.get(field, "[]"))
                if not isinstance(ids, list) or not all(isinstance(i, str) and re.fullmatch(prefix+r"\d{2,}", i) for i in ids) or len(set(ids)) != len(ids):
                    errors.append(field + " 存在错误或重复编号")
            except ValueError:
                errors.append(field + " 请用 JSON 数组")
    if meta.get("卡片版本") in ("5", "6"):
        v6 = meta["卡片版本"] == "6"
        rule = "V5" if v6 else "V4"
        if meta.get("去重标准", "").strip('"') != rule:
            errors.append("分镜卡需注明 " + rule + " 去重标准")
        if v6:
            prefix = meta.get("版式编号", "").strip('"')
            code = meta.get("排列编号", "").strip('"')
            if not re.fullmatch(re.escape(prefix) + "[A-Z]", code):
                errors.append("排列编号应为版式编号加大写字母")
            for field in ("来源版式", "排列名称", "基础结构"):
                if not meta.get(field, "").strip('" '):
                    errors.append("未填 " + field)
            try:
                peers = json.loads(meta.get("同版排法", ""))
                if not isinstance(peers, list) or any(not isinstance(x, str) or
                        not re.fullmatch(re.escape(prefix)+r"[A-Z] .+", x) for x in peers):
                    raise ValueError()
                codes = [x.split(" ", 1)[0] for x in peers] + [code]
                if len(codes) != len(set(codes)):
                    raise ValueError()
            except ValueError:
                errors.append("同版排法应为其他排法的编号和名称数组")
        if meta.get("片段类型", "").strip('"') not in ("主段", "变体", "重复", "回放", "预告"):
            errors.append("片段类型缺失或无效")
        section = body.partition("## 版式边界")[2].split("\n## ", 1)[0]
        labels = ("共用灰模", "同版变体", "单独成版") if v6 else ("共用灰模", "单独成版")
        for label in labels:
            match = re.search(r"^[-*][ \t]+" + label + r"[ \t　：:]+(.+)$", section, re.M)
            if not match or not match[1].strip(" 。—") or "待填" in match[1]:
                errors.append("版式边界未说明" + label + "的条件")
    for title in ("元素排版", "关键帧", "动效", "转场", "质感", "换内容", "验收"):
        if not re.search(r"^## " + title, body, re.M):
            errors.append("缺少 " + title)
    if any(x in md for x in ("待填", "待测", "{卡名}", "【填写")):
        errors.append("还有模板占位")
    elems, skipped = card_elements(body)
    decorate("", md, elems)
    if not elems or skipped:
        errors.append("元素坐标或尺寸不全")
    table = body.partition("## 元素排版")[2].split("\n## ", 1)[0]
    if "父级" not in table or "运动关系" not in table:
        errors.append("缺元素父级或运动关系")
    if meta.get("卡名") != card.stem:
        errors.append("文件名与卡名不符")
    try:
        start, end, duration, fps = (float(meta[k]) for k in ("原片起点秒", "原片终点秒", "参考时长秒", "原片帧率"))
        if not (fps > 0 and 0 <= start < end and abs(end - start - duration) <= 0.001):
            errors.append("起止、时长或帧率不符")
    except (KeyError, ValueError):
        sys.exit("原片时间和帧率必须为数值")
    for ext in (".gif", "_灰模.png", "_参考.mp4"):
        f = card.with_name(card.stem + ext)
        if not f.is_file() or not f.stat().st_size or f.name not in body:
            errors.append("文件或引用缺失 " + f.name)
            continue
        if ext == "_参考.mp4":
            info = probe(f)
            if abs(info["duration"] - duration) > max(0.05, 2 / max(1, fps)):
                errors.append("MP4 与参考时长不符")
            if meta.get("原片画布") != "%d×%d" % (info["width"], info["height"]):
                errors.append("参考与原片画布不一致")
            if abs(info["fps"] - fps) > 0.1:
                print("提示：封装帧率与原片标称值不同，核对可变帧率来源")
            audio = run([need("ffprobe"), "-v", "error", "-select_streams", "a", "-show_entries",
                         "stream=index", "-of", "csv=p=0", str(f)]).stdout
            if audio.strip():
                errors.append("参考片段带音轨")
    keyframes = body.partition("## 关键帧")[2].split("\n## ", 1)[0]
    data_rows = [r for r in keyframes.splitlines() if r.strip().startswith("|")][2:]
    pairs = []
    for row in data_rows:
        cells = [x.strip() for x in row.strip().strip("|").split("|")]
        try:
            pairs.append((float(cells[0]), float(cells[1])))
        except (ValueError, IndexError):
            errors.append("关键帧前两列需为片内秒与原片秒")
    times = [x for x, _ in pairs]
    if len(times) < 2 or times != sorted(set(times)) or any(not 0 <= t < duration for t in times):
        errors.append("关键帧首列用递增片内秒，至少两个，不能超出参考范围")
    if any(not math.isfinite(y) or abs(y - start - x) > max(0.002, 1 / max(1, fps)) for x, y in pairs):
        errors.append("关键帧原片与片内时差偏离卡头起点超过一帧")
    if errors:
        sys.exit("\n".join(errors))
    print("通过结构和附件检查：%d 个排版元素，%d 个关键状态，%.3f 秒。动作与换文案效果仍需独立复核。" %
          (len(elems), len(times), duration))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scan", help="切镜、抽关键帧、自动分组")
    p.add_argument("video")
    p.add_argument("--out", required=True, help="这条视频的拆解文件夹")
    p.add_argument("--threshold", type=float, default=0.12, help="切镜灵敏度，越小切得越碎")
    p.add_argument("--min-shot", type=float, default=0.12, help="短于这个秒数的镜头并进前一个")
    p.add_argument("--same", type=float, default=SAME_LAYOUT, help="画面差异低于这个值算同一画面")
    p.add_argument("--long", type=float, default=10, help="长于这个秒数的镜头，额外每隔几秒抽一张")
    p.add_argument("--every", type=float, default=5, help="长镜头额外抽图的间隔秒数")
    p.set_defaults(fn=cmd_scan)
    p = sub.add_parser("mark", help="修正自动分组")
    p.add_argument("--out", required=True)
    p.add_argument("--drop", action="append", help="去掉，如 S017-S021=实拍空镜")
    p.add_argument("--keep", action="append", help="留下被自动去掉的，如 S054")
    p.add_argument("--merge", action="append", help="合并成一个版式，如 S003-S006")
    p.add_argument("--split", action="append", help="拆成各自一个版式，如 S013,S014")
    p.add_argument("--cut", action="append", help="在长镜头中间切开，如 S019@72,80.5（秒）")
    p.add_argument("--cover", action="append", help="指定封面镜头或绝对秒，如 S003@6.10；sheet 按此时刻输出")
    p.add_argument("--action", action="append", help="记录经复核的动作，如 S002=推近后跟随")
    p.add_argument("--profile", action="append", help="合并前逐条确认，例如 S003=中央框|放大|点击|停稳")
    p.set_defaults(fn=cmd_mark)
    p = sub.add_parser("review", help="按 V5 复核基础版式、排法与来源，不改原扫描")
    p.add_argument("--out", required=True, help="输入扫描或已复核目录")
    p.add_argument("--dest", required=True, help="新的拆解目录")
    p.add_argument("--plan", required=True, help="复核 JSON 文件或 - 从标准输入读取，字段见 SKILL.md")
    p.set_defaults(fn=cmd_review)
    p = sub.add_parser("lookup", help="按版式、动效、风格或来源片段取交集，只返回实际出现过的组合")
    p.add_argument("--out", required=True)
    p.add_argument("--layout", type=int)
    p.add_argument("--motion", help="动效编号 M01 等")
    p.add_argument("--style", help="风格编号 F01 等")
    p.add_argument("--take", help="片段编号 E01 等")
    p.add_argument("--export-plan", action="store_true", help="将可再次 review 的完整分层定义输出到标准输出")
    p.set_defaults(fn=cmd_lookup)
    p = sub.add_parser("sheet", help="出版式总览图")
    p.add_argument("--out", required=True)
    p.add_argument("--cols", type=int, default=4)
    p.add_argument("--edition", help="另出版式到指定新子目录")
    p.set_defaults(fn=cmd_sheet)
    p = sub.add_parser("card", help="提取完整静音参考 MP4、浏览 GIF 和分镜卡草稿")
    p.add_argument("--out", required=True)
    p.add_argument("--layout", type=int, required=True, help="版式总览上的编号")
    p.add_argument("--name", required=True, help="卡名，如 逐字输入")
    p.add_argument("--dest", required=True, help="分镜库里的分组文件夹")
    p.add_argument("--template", help="分镜卡模板路径")
    p.add_argument("--start", type=float, help="动图起点秒数，默认版式开头")
    p.add_argument("--end", type=float, help="动图终点秒数，默认版式结尾")
    p.add_argument("--max", type=float, default=None, help="只限制 GIF 秒数，默认完整")
    p.add_argument("--fps", type=int, default=12)
    p.add_argument("--width", type=int, default=480)
    p.add_argument("--media-only", action="store_true", help="只提取 MP4 和 GIF，不碰 Markdown")
    p.add_argument("--strip", action="store_true", help="另需动作条时开启")
    p.set_defaults(fn=cmd_card)
    p = sub.add_parser("motion", help="只读检查同构图不同运动、标出复查区间")
    p.add_argument("--out", required=True)
    p.add_argument("--layout", type=int)
    p.add_argument("--start", type=float)
    p.add_argument("--end", type=float)
    p.add_argument("--fps", default=12., type=float, help="抽样率，0 表示所有原始帧")
    p.set_defaults(fn=cmd_motion)
    p = sub.add_parser("edges", help="逐帧量镜头的推拉和平移")
    p.add_argument("--out", required=True)
    p.add_argument("--start", type=float, required=True, help="从原片第几秒")
    p.add_argument("--end", type=float, required=True, help="到第几秒")
    p.add_argument("--fps", type=float, default=12, help="每秒抽几张，0 用每个原始 PTS")
    p.add_argument("--region", default="0,8,100,85", help="只在这块里找线，画面百分比 x0,y0,x1,y1；默认去掉顶上水印和底下字幕")
    p.add_argument("--top", type=int, default=4, help="每帧最多列几条线")
    p.add_argument("--base-height", type=float, help="指定 1× 时参考框占画面高度百分数")
    p.set_defaults(fn=cmd_edges)
    p = sub.add_parser("pick", help="在原片某一秒取色")
    p.add_argument("--out", required=True)
    p.add_argument("--at", type=float, required=True, help="原片的第几秒")
    p.add_argument("--xy", action="append", help="取一点的平均色，画面百分比，如 50,15")
    p.add_argument("--text", action="append", help="取一块里最亮的字的颜色，画面百分比 x0,y0,x1,y1")
    p.set_defaults(fn=cmd_pick)
    p = sub.add_parser("sketch", help="按卡里的元素排版表画灰模，并叠回原片出对位图")
    p.add_argument("--card", required=True, help="分镜卡 .md")
    p.add_argument("--out", help="拆解文件夹，给了才出对位图")
    p.add_argument("--at", type=float, help="对位用原片的第几秒（选元素排版表量的那一帧）")
    p.set_defaults(fn=cmd_sketch)
    p = sub.add_parser("compare", help="原片和复刻左右并排出对比视频")
    p.add_argument("--out", required=True)
    p.add_argument("--start", type=float, required=True, help="原片从第几秒开始对")
    p.add_argument("--mine", required=True, help="Remotion 渲染出来的复刻视频")
    p.add_argument("--save", help="对比视频存到哪，默认放在复刻视频旁边，叫 卡名_对比.mp4")
    p.add_argument("--card", help="分镜卡 .md；给了就把复刻复制到卡旁边，叫 卡名_复刻.mp4")
    p.add_argument("--dur", type=float, help="对比几秒，默认复刻视频的长度")
    p.set_defaults(fn=cmd_compare)
    p = sub.add_parser("check", help="只读核查卡、时间、布局、参考附件")
    p.add_argument("--card", required=True)
    p.set_defaults(fn=cmd_check)
    for key in ("lookup", "card", "motion"):
        sub.choices[key].add_argument("--variant", help="V5 版式下的排法字母，如 --layout 2 --variant B")
    for key in ("card", "motion"):
        sub.choices[key].add_argument("--take", help="从版式中指定一个实际使用过的片段，如 E02")
    for key in ("mark", "sheet", "card", "sketch", "compare"):
        sub.choices[key].add_argument("--replace", action="store_true", help="仅在用户核准具体覆盖清单后使用")
    a = ap.parse_args(argv)
    try:
        a.fn(a)
    except (ValueError, KeyError, TypeError, RuntimeError) as exc:
        sys.exit("数据或参数错误：" + str(exc))


if __name__ == "__main__":
    main()
