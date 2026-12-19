"""复核选段、来源和封面。与亮度检测分离，语义由读过画面的人或助手确认。"""
import html
import math
import tempfile
from pathlib import Path
import layer_catalog as catalog
import layout_variants as arrangements

KEYS = ("layout", "action", "trigger", "finish")


def text(x):
    if not isinstance(x, str) or not x.strip() or x.strip() in {"待填", "待测", "未标记", "—", "?"}:
        raise ValueError("需要非空文字，不能使用占位符")
    return x.strip()


def profile(row):
    try:
        return tuple(text(row[k]) for k in KEYS)
    except (KeyError, ValueError) as exc:
        raise ValueError("缺少构图、动作、触发或收尾。逐个复核后填写四项") from exc


def same_profile(rows):
    if len({profile(s) for s in rows}) != 1:
        raise ValueError("不能合并成重复片段。固定区域相同的动作或样式差异请登记为同版式变体")


def validate_groups(data):
    by_id = {s["id"]: s for s in data["shots"]}
    for item in data["layouts"]:
        if len(item["shots"]) > 1:
            same_profile([by_id[x] for x in item["shots"]])


def interval(v, row):
    a, b = row["start"], row["end"]
    if not (0 <= a < b <= v["duration"] + .001):
        raise ValueError(f"区间须在片内，实际 {a} 至 {b}")
    return a, b


def curate(raw, plan, analyze, frame_rgb=None):
    if plan.get("schema") == 3:
        if raw.get("dedup_rule") == "V5" and "bases" not in plan:
            raise ValueError("复核 V5 索引须保留基础版式与排法关联")
        spec = catalog.prepare(plan, raw["video"])
        base = _review(raw, spec, analyze)
        return catalog.finish(base, spec, frame_rgb)
    if any(k in plan for k in catalog.PARTS) or raw.get("schema") == 3:
        raise ValueError("分层索引须用 schema 3，不可降级丢失引用")
    return _review(raw, plan, analyze)


def _review(raw, plan, analyze):
    v = raw["video"]
    if not plan["layouts"]:
        raise ValueError("没有入选版式")
    # 新索引只依赖原片，去除临时工作区帧路径。保留全片检测、组别和动作线索。
    shots = [{k: val for k, val in s.items() if k not in ("samples", "frame", "thumb")}
             for s in raw["shots"]]
    used = []
    def bind(item):
        a, b = interval(v, item)
        used.append((a, b))
        item["shots"] = [s["id"] for s in shots if min(s["end"], b) > max(s["start"], a)]
        if not item["shots"]:
            raise ValueError("来源未落在任何原始镜头内")
        return a, b

    result = []
    names = set()
    for i, row in enumerate(plan["layouts"], 1):
        a, b = bind(row)
        name = text(row["name"])
        if name in names:
            raise ValueError("主版式重名 " + name)
        row["name"] = name
        names.add(name)
        profile(row)
        if row.get("family"):
            text(row["family"])
        scores = row["value"]
        if len(scores) != 4 or any(type(n) is not int or not 0 <= n <= 2 for n in scores):
            raise ValueError("复用价值需给出四项 0 至 2 的整数")
        row["tier"] = "优先" if sum(scores) >= 7 else "常用" if sum(scores) >= 5 else "备选"
        row["id"] = i
        source_ranges = {(a, b)}
        for src in row.setdefault("sources", []):
            x, y = bind(src)
            if (x, y) in source_ranges:
                raise ValueError("同版式来源区间重复")
            source_ranges.add((x, y))
            text(src["note"])
            if src["kind"] == "重复":
                same_profile([row, src])
            elif src["kind"] not in ("变体", "回放", "预告"):
                raise ValueError("来源类型用 重复、变体、回放 或 预告")
        row["runs"] = 1 + len(row["sources"])
        if row.get("cover_at") is not None and not a <= row["cover_at"] < b:
            raise ValueError(name + " 的封面超出主段")
        result.append(row)

    for row in plan.get("rhythms", []):
        bind(row)
        text(row["name"])
        text(row["action"])
        row["links"] = [text(x) for x in row.get("links", [])]
        if not set(row["links"]).issubset(names):
            raise ValueError("剪辑节奏指向了不存在的版式")
    for row in plan.get("omit", []):
        bind(row)
        text(row["why"])
    # 允许衔接及叠加，不允许无说明的遗漏。
    edge = 0
    for x, y in sorted(used) + [(v["duration"], v["duration"])]:
        if x > edge + max(.002, 1 / v["fps"]):
            raise ValueError("缺少归类或排除原因 %.4f 至 %.4f 秒" % (edge, x))
        edge = max(edge, y)

    for row in result:
        a, b = row["start"], row["end"]
        old = next((s.get("analysis") for s in shots if s["start"] == a and s["end"] == b), None)
        auto = old or analyze(v["path"], a, b, v["fps"])
        if not auto.get("candidates"):
            raise ValueError(row["name"] + " 区间内无解码帧")
        row["analysis"] = auto
        row["cover_method"] = "自动" if row.get("cover_at") is None else "指定"
        if row["cover_method"] == "自动":
            row["cover_at"] = auto["cover_at"]
        if not a <= row["cover_at"] < b:
            raise ValueError("封面超界 " + row["name"])
    return dict(raw, shots=shots, reviewed=True, schema=2, title=text(plan["title"]),
                layouts=result, order=plan.get("order", "图下标主段时码"), rhythms=plan.get("rhythms", []), omit=plan.get("omit", []))


def template_fields(item, data):
    import json
    sources = [f"{s['kind']} {s['start']:.3f}–{s['end']:.3f} 秒 {s['note']}"
               for s in item.get("sources", [])]
    if not data.get("reviewed"):
        sources += [f"同组 {a:.3f}–{b:.3f} 秒" for a, b in item.get("intervals", [])
                    if (a, b) != (item["start"], item["end"])]
    name = item.get("name", "")
    extra = catalog.fields(item, data)
    if data.get("schema") == 3:
        a = arrangements.identity(data, item)
        name, parent = a.base["name"], a.row
        sources = ["%s %s %.3f–%.3f 秒 %s" % (s["take"], s["kind"], s["start"], s["end"], s["note"])
                   for s in catalog.records(parent) if s["take"] != item["take"]]
    return {**extra, "版式名": json.dumps(name, ensure_ascii=False),
            "同系列": json.dumps(item.get("family", ""), ensure_ascii=False),
            "复用价值": item.get("tier", "未评"),
            "来源记录": json.dumps(sources, ensure_ascii=False),
            "动作说明": item.get("action", "")}


def clock(t):
    m, sec = divmod(round(t * 100), 6000)
    return "%02d:%02d.%02d" % (m, sec // 100, sec % 100)

def sheet(args, base, data, protect, grab, screenshot, fmt_file, analyze):
    """总览直接引用导出的同一张图，避免二次抓帧不一致。"""
    rows = data["layouts"]
    cols = args.cols
    if not rows or not 1 <= cols <= 8:
        raise ValueError("至少一张版式，列数 1 至 8")
    if not data.get("reviewed"):
        validate_groups(data)
    target = base
    if args.edition:
        if Path(args.edition).name != args.edition or args.edition in (".", ".."):
            raise ValueError("版本名不能含路径")
        target = base / args.edition
        if target.exists() or target.is_symlink():
            raise ValueError("版本已存在，请换名称")
    shown = target / "版式"
    if shown.is_symlink():
        raise ValueError("版式目录不能是链接")
    files = [shown / ("%02d_%s.jpg" % (row["id"], fmt_file(row["start"]))) for row in rows]
    if set(shown.glob("[0-9]*_*.jpg")) - set(files):
        raise ValueError("版式编号或时段已变，请用 --edition 新建")
    png = target / "版式总览.png"
    protect([png] + files, args.replace)
    by_id = {s["id"]: s for s in data["shots"]}
    v = data["video"]
    cells = []
    esc = html.escape
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for item, file in zip(rows, files):
            a, b = interval(v, item)
            source = by_id.get(item.get("cover"), item)
            when = item.get("cover_at")
            if when is None:
                when = analyze(v["path"], source["start"], source["end"], v["fps"])["cover_at"]
            if not a <= when < b:
                raise ValueError("封面超出主段，请复核第 %s 项" % item["id"])
            grab(v["path"], when, work / file.name, width=1280, bounds=(a, b))
            if not (work / file.name).is_file():
                raise ValueError("未解出封面 %.4f" % when)
            label = item.get("name") or source.get("action") or "未命名版式"
            action = item.get("action") if item.get("name") else "查看画面并复核动作"
            tier = item.get("tier", "待复核")
            tone = {"优先": "best", "常用": "normal"}.get(tier, "other")
            related = [s for s in item.get("sources", []) if s["kind"] == "变体"]
            nsrc = len(item.get("sources", []))
            note = f"　关联 {nsrc}" if nsrc else ""
            if related:
                note += f"（含 {len(related)} 个变体）"
            cells.append(
                f'<article><img src="{esc(file.name)}"><div class="row"><b>{item["id"]:02d}</b>'
                f'<strong>{esc(label)}</strong><em class="{tone}">{esc(tier)}</em></div>'
                f'<div class="action">{esc(action)}</div>'
                f'<div class="time">{clock(a)} – {clock(b)}{note}</div></article>')
        rhythms = data.get("rhythms", [])
        links = {x.get("name"): x["id"] for x in rows}
        extras = []
        for r in rhythms:
            ref = " / ".join(f'{links[n]:02d}' for n in r.get("links", []))
            extras.append(f'<footer><b>剪辑节奏</b><strong>{esc(r["name"])}</strong>'
                          f'<span>{clock(r["start"])} – {clock(r["end"])}</span>'
                          f'<span>{esc(r["action"])}</span><small>{ref}</small></footer>')
        title = esc(data.get("title", base.name))
        order = esc(data.get("order", "图下标主段时码"))
        amounts = [s["kind"] for row in rows for s in row.get("sources", [])]
        kinds = "　".join(f"{amounts.count(k)} {k}" for k in ("变体", "回放", "预告", "重复") if k in amounts)
        count = sum(len(row.get("sources", [])) for row in rows)
        total = sum(row.get("tier") == "优先" for row in rows)
        width = max(1250, cols * 520 + 74)
        card_w = (width - 96 - 24 * (cols-1)) / cols
        card_h = math.ceil(card_w * 9 / 16) + 127
        height = 182 + math.ceil(len(cells)/cols) * (card_h + 24) + len(extras)*92 + 26
        doc = f"""<!doctype html><meta charset="utf-8"><title>{title}</title><style>
*{{box-sizing:border-box}} body{{margin:0;padding:0 48px;background:#10151d;color:#f5f6f8;font:20px -apple-system,'PingFang SC',sans-serif}}
p{{margin:9px 0 0;color:#a5b5ca;font-size:18px}}.stats{{text-align:right}}header,footer,.row{{display:flex;align-items:center}}header{{height:182px;justify-content:space-between}}
h1{{font-size:39px;letter-spacing:1px;line-height:1.2;margin:10px 0 0}}
aside{{display:flex;gap:38px;align-items:baseline;font-size:20px;color:#bbc5ce}}
aside strong{{font-size:38px;color:#f5f7fc;margin-right:8px}}
small{{font-size:17px;letter-spacing:2px;color:#69d6c3;font-weight:600}}
main{{display:grid;grid-template-columns:repeat({cols},1fr);gap:24px;padding-bottom:24px}}
article{{min-width:0;height:{card_h}px;overflow:hidden;background:#1d242e;border-radius:12px}}
img{{width:100%;display:block;aspect-ratio:16/9;object-fit:contain;background:#090b0f}}
.row{{margin:12px 16px 0;gap:12px;height:36px}}b{{color:#76dfca;font:600 23px ui-monospace,Menlo,monospace}}
strong{{font-size:25px;font-weight:600}}em{{margin-left:auto;font:500 16px -apple-system,'PingFang SC',sans-serif;padding:3px 10px;border-radius:6px}}
.best{{color:#80e9d2;background:#173c3a}}.normal{{color:#b3caff;background:#293750}}.other{{color:#d6c9b7;background:#413930}}
.action,.time{{margin:4px 16px 0;line-height:28px;color:#d0d9e6;font-size:20px}}
.time,footer span{{font-variant-numeric:tabular-nums;color:#9caec4;font-size:17px}}
footer{{height:92px;gap:30px;border-top:1px solid #344351}}footer strong{{font-size:22px}}footer small{{margin-left:auto}}
</style><header><div><small>分镜版式总览　 /　{clock(v['duration'])}</small><h1>{title}</h1><p>{order}</p></div>
<div class="stats"><aside><div><strong>{len(rows)}</strong>主版式</div><div><strong>{total}</strong>优先复用</div>
<div><strong>{count}</strong>关联片段</div></aside><p>{kinds}</p></div></header><main>{''.join(cells)}</main>{''.join(extras)}"""
        page = work / "index.html"
        page.write_text(doc, encoding="utf-8")
        if not screenshot(page, work / png.name, width, height):
            raise RuntimeError("需要本机 Chrome 或 Edge 生成 PNG，未写入图片")
        shown.mkdir(parents=True, exist_ok=True)
        for dst in files + [png]:
            with dst.open("wb" if args.replace else "xb") as f:
                f.write((work / dst.name).read_bytes())
    print("%s · 主版式 %d · 关联片段 %d · 剪辑节奏 %d" % (png, len(rows), count, len(extras)))
