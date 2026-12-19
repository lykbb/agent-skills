"""基础版式、排法、动效和风格共用一套编号。仅提取原片帧，不产生或改动视频。"""
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import copyfileobj
from math import ceil
from layer_catalog import records, validate
from layout_variants import groups


def clock(t):
    m, s = divmod(round(t * 100), 6000)
    return "%02d:%02d.%02d" % (m, s // 100, s % 100)


def refs(row):
    if row.get("variants"):
        return "排法 " + " / ".join(row["variants"])
    return "版式 " + " / ".join("%02d" % i for i in row["layouts"])


def image_tag(path):
    return '<img src="' + escape(path.name) + '">'


def heading(code, name, meta):
    return (f'<h2><i>{escape(code)}</i><strong>{escape(name)}</strong>'
            f'<small>{escape(meta)}</small></h2>')


def layout_cell(series, img, maps):
    a = series[0]
    item = a.row
    clips = [t for entry in series for t in records(entry.row)]
    rel = []
    for group, title in (("motions", "动效"), ("styles", "风格")):
        prop = group[:-1] + "_ids"
        keys = list(dict.fromkeys(key for t in clips for key in t[prop]))
        # 首段优先，绝不把其他来源的风格称为本帧的风格。
        names = "、".join(maps[group][key]["name"] for key in keys[:2]) or "未单列"
        if len(keys) > 2:
            names += f" 等 {len(keys)} 种"
        rel.append(f'<div class="line"><b>{title}</b>{escape(names)}</div>')
    back = f'{item["take"]}　/　{clock(item["cover_at"])}　　{item["intent"]}'
    count = f"{len(clips)} 段"
    if len(series) > 1:
        count = f"{len(series)} 种排法 · " + count
        back = a.code + "　" + back
    header = heading(f"{a.number:02d}", a.base["name"], count)
    core = a.base.get("core", item["layout"])
    return (f'<article>{image_tag(img)}<section>{header}<p>{escape(core)}</p>'
            + "".join(rel) + f'<div class="origin">{escape(back)}</div></section></article>')


def variant_rows(series, frames, width):
    """每行只放一个基础版式。长组均分成多行，避免把不同组拼到一起。"""
    first = series[0]
    n = ceil(len(series) / ceil(len(series) / 4))
    for start in range(0, len(series), n):
        chunk = series[start:start+n]
        cols = max(2, len(chunk))
        h = round((width - 24*(cols-1)) / cols * 9/16)
        label = heading(f"{first.number:02d}", first.base["name"], first.base["core"])
        cells = []
        for a in chunk:
            row = a.row
            info = f'{row["take"]}　{clock(row["cover_at"])}'
            title = heading(a.code, row["name"], info)
            img = image_tag(frames[a.code])
            cells.append(f'<article>{img}<section>{title}<p>{escape(row["layout"])}</p></section></article>')
        style = f'grid-template-columns:repeat({cols},minmax(0,1fr));--frame:{h}px'
        yield (h+192, f'<div>{label}<div class="peers" style="{style}">{"".join(cells)}</div></div>')


def motion_cell(row, frames):
    label = heading(row["id"], row["name"], row["phase"] + "　·　" + refs(row))
    strip = "".join(f'<div>{image_tag(p)}<time>{clock(t)}</time></div>'
                    for t, p in zip(row["frames"], frames))
    return (f'<article><section>{label}<div class="strip">{strip}</div>'
            f'<p>{escape(row["rule"])}</p></section></article>')


def style_cell(row, img):
    label = heading(row["id"], row["name"], refs(row))
    colors = "".join(f'<span><u style="background:{escape(c)}"></u>{escape(c)}</span>'
                     for c in row["colors"])
    return (f'<article>{image_tag(img)}<section>{label}<p>{escape(row["rule"])}</p>'
            f'<div class="colors">{colors}</div><div class="origin">'
            f'{escape(row["example"])}　/　{clock(row["at"])}</div></section></article>')


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"PingFang SC","Noto Sans CJK SC",sans-serif;background:#f1f2ef;
color:#1c282c;padding:46px 52px 32px;-webkit-font-smoothing:antialiased}
header,aside,footer,h2,.colors,.strip,.line,.stats{display:flex;align-items:center}
header,aside,footer{justify-content:space-between}
header{height:94px;padding-bottom:21px;border-bottom:2px solid #263638}
h1{font-size:50px;letter-spacing:1px;font-weight:650;white-space:nowrap}
h1 em{font-style:normal;color:#536064;font-size:26px;font-weight:500;
margin-left:32px;letter-spacing:0}
.stats{gap:40px;font-size:22px;color:#667273}
.stats span{display:flex;align-items:center;gap:11px;white-space:nowrap}
.stats strong{font:600 34px "Helvetica Neue",sans-serif}
.stats .active{color:var(--ink);font-weight:650}
aside{height:75px;color:#475658;font-size:22px}
aside b{color:var(--ink);font-size:20px;font-weight:600;letter-spacing:1px}
main{display:grid;gap:24px}
article{background:white;border-radius:14px;overflow:hidden;box-shadow:0 1px 3px #20282716}
article>img{display:block;width:100%;height:297px;object-fit:contain;background:#101316}
section{padding:20px 23px}
h2{height:41px;line-height:41px;gap:15px;white-space:nowrap}
h2 strong{font-size:29px;letter-spacing:.3px}
h2 small{font-size:19px;color:#5e6c70;font-weight:500;margin-left:auto}
i{font:600 23px/36px "Helvetica Neue",sans-serif;min-width:49px;text-align:center;
padding:0 10px;border-radius:7px;background:var(--tint);color:var(--ink)}
p,.line{font-size:21px;line-height:32px;color:#485559}
p{margin:10px 0 14px}
.line{height:34px;font-size:20px;color:#303d40}
.line b{min-width:61px;color:#68767a;font-size:18px;font-weight:500}
.origin{border-top:1px solid #e1e6e5;margin-top:16px;padding-top:13px;color:#536468;
font:500 18px/24px "Helvetica Neue","PingFang SC",sans-serif;white-space:pre}
.strip{margin-top:14px;gap:5px}
.strip div{flex:1;text-align:center}
.strip img{width:100%;height:127px;object-fit:contain;display:block;background:#101316}
time{display:block;margin-top:6px;color:#536468;font:17px/24px Menlo,monospace}
.motion section{padding:16px 18px}
.motion p{margin:7px 0 0}
.motion h2 small{font-size:18px}
.style p{font-size:20px;margin-bottom:10px}
.colors{gap:20px;flex-wrap:wrap}
.colors span{display:flex;align-items:center;gap:9px;font:18px/27px Menlo,monospace}
.colors u{width:29px;height:27px;border:1px solid #18262522;border-radius:6px}
.style .origin{margin-top:12px;padding-top:10px}
footer{height:78px;color:#536468;font-size:19px}
footer span{font:500 18px "Helvetica Neue",sans-serif;letter-spacing:1px}
.empty{font-size:24px;padding:28px}
.variant main>div>h2{height:68px}
.variant main>div>h2 small{margin-left:10px;font-size:22px}
.peers{display:grid;gap:24px}
.peers article>img{height:var(--frame)}
.peers section{padding:16px 20px}
.peers p{margin:8px 0 0}
.peers small{font-variant-numeric:tabular-nums}
"""
# 超过一行的长标题、说明按需缩字；超长内容须由复核人改写，避免截断。
FIT = """
for(const el of document.querySelectorAll('h2 strong, h2 small, p, .line, .origin, h1 em, aside span')){
 el.style.whiteSpace='nowrap';
 let size=parseFloat(getComputedStyle(el).fontSize);
 const box=el.matches('h2 strong,h2 small,h1 em,aside span')?el.parentElement:el;
 while(box.scrollWidth>box.clientWidth+1 && size>14){el.style.fontSize=(--size)+'px'}
}
"""


def make_page(work, screenshot, data, spec, cells):
    kind, name, cols, cw, ch, color, tint, hint, note = spec
    width = 104 + cols*cw + (cols-1)*24
    nrows = max(1, ceil(len(cells)/cols))
    if kind == "variant":
        heights = [h for h, _ in cells]
        cells = [body for _, body in cells]
        grid_height = sum(heights)
    else:
        grid_height = nrows*ch
    height = 46+94+75+grid_height+(nrows-1)*24+78+10
    if height > 16000 or width > 16000:
        raise ValueError("总览过大，请调整列数或分批复核")
    counts = [(len(data.get("bases", data["layouts"])), "版式")]
    if "bases" in data:
        counts.append((len(data["layouts"]), "排法"))
    counts.extend([(len(data["motions"]), "动效"), (len(data["styles"]), "风格")])
    stats = "".join('<span class="%s"><strong>%02d</strong>%s</span>' %
                    ("active" if name.startswith(label) or (kind=="variant" and label=="排法") else "", count, label)
                    for count, label in counts)
    clips = sum(len(records(s)) for s in data["layouts"])
    title = escape(data["title"])
    grid = f'grid-template-columns:repeat({cols},{cw}px);grid-auto-rows:{ch}px'
    if kind == "variant":
        grid = "grid-template-columns:minmax(0,1fr);grid-template-rows:" + " ".join(f"{h}px" for h in heights)
    page = work / (kind + ".html")
    content = "".join(cells) or '<div class="empty">本片未单列此类条目</div>'
    page.write_text(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<style>{CSS}</style><body class="{kind}" style="--ink:{color};--tint:{tint}">
<header><h1>{name}<em>{title}</em></h1><div class="stats">{stats}</div></header>
<aside><span>{hint}</span><b>{clips} 个来源片段　/　原片 {clock(data["video"]["duration"])}</b></aside>
<main style="{grid}">{content}</main>
<footer>{note}<span>{kind.upper()}</span></footer><script>{FIT}</script></body></html>""",
                    encoding="utf-8")
    png = work / (name+".png")
    if not screenshot(page, png, width, height):
        raise RuntimeError("无头浏览器未能输出 " + name)
    return png


def render(args, out, data, protect, grab, screenshot, fmt_file):
    maps, takes, _ = validate(data)
    rows = groups(data)
    multiple = [g for g in rows if len(g) > 1]
    if not rows or not 1 <= args.cols <= 8:
        raise ValueError("至少一张版式，列数 1 至 8")
    target = out
    if args.edition:
        if args.edition in (".","..") or Path(args.edition).name != args.edition:
            raise ValueError("版本名不能含路径")
        target = out / args.edition
        if target.is_symlink() or target.exists():
            raise ValueError("请换未使用的版本名")
    shown = target / "版式"
    extras = target / "变体"
    paths = {}
    for series in rows:
        for entry in series:
            primary = entry is series[0]
            code = f"{entry.number:02d}" if primary else entry.code
            name = f'{code}_{fmt_file(entry.row["start"])}.jpg'
            paths[entry.code] = (shown if primary else extras) / name
    files = list(paths.values())
    for folder in (shown, extras):
        if folder.is_symlink():
            raise ValueError("版式和变体目录不能是链接")
        if set(folder.glob("[0-9]*_*.jpg")) - set(files):
            raise ValueError("原编号或时码已变，请另建版本")
    layout_hint = ("每个基础版式只选一张主图。有多种排法时，可按编号查变体总览。"
                   if multiple else "每个版式只展示一次。只换文案、动效或风格时共用排法。")
    specs = [
        ("layout","版式总览",max(2,min(args.cols,len(rows))) if args.cols>1 else 1,528,553,
         "#006853","#dcf2eb",layout_hint,
         "底行标出代表片段、封面时刻和用途。动效与风格汇总同版式的所有片段，实际搭配按片段查询。"),
        ("motion","动效总览",3,712,299,"#2d56ab","#e5ecff",
         "从左到右看动作变化。每组三帧取自同一个片段，右上角标出可回查的编号。",
         "画面下方为原片分秒，三帧按动作选取，间隔随动作而变化。"),
        ("style","风格总览",4,528,515 if all(len(r["points"])<=3 for r in data["styles"]) else 553,
         "#96431f","#fbebde","看背景、材质、字体和用色。每种风格选一帧，右上角标出关联编号。",
         "色块取自画面指定位置周围 9 × 9 像素的均值。样本含光影与压缩影响，仅作原片参考。")]
    if multiple:
        specs.append(("variant","变体总览",1,2184,0,"#006853","#dcf2eb",
                      f"只展开有多种排法的 {len(multiple)} 个基础版式，共 {sum(map(len, multiple))} 种排法。每组 A 为主图。",
                      "数字对应版式总览，字母区分排法。右侧为代表片段编号和原片时刻。"))
    pngs = [target / (s[1]+".png") for s in specs]
    protect(files+pngs, args.replace)
    with TemporaryDirectory() as d:
        work = Path(d)
        def capture(filename, at, clip, width):
            dest = work / filename
            grab(data["video"]["path"], at, dest, width=width, bounds=(clip["start"], clip["end"]))
            if not dest.is_file() or not dest.stat().st_size:
                raise ValueError("未能获取画面 " + filename)
            return dest
        grids = [[] for _ in specs]
        for series in rows:
            frames = {a.code: capture(paths[a.code].name, a.row["cover_at"], a.row, 1280)
                      for a in series}
            grids[0].append(layout_cell(series, frames[series[0].code], maps))
            if len(series) > 1:
                grids[3].extend(variant_rows(series, frames, specs[3][3]))
        for m in data["motions"]:
            frames = [capture(m["id"]+"_"+str(i)+".jpg", t, takes[m["example"]], 480)
                      for i,t in enumerate(m["frames"])]
            grids[1].append(motion_cell(m, frames))
        for f in data["styles"]:
            sample = capture(f["id"]+".jpg", f["at"], takes[f["example"]], 800)
            grids[2].append(style_cell(f, sample))
        for spec, cells in zip(specs, grids):
            make_page(work, screenshot, data, spec, cells)
        shown.mkdir(parents=True, exist_ok=True)
        if multiple:
            extras.mkdir(parents=True, exist_ok=True)
        for p in files+pngs:
            with (work / p.name).open("rb") as source, p.open("wb" if args.replace else "xb") as dest:
                copyfileobj(source, dest)
    print("已输出", len(rows), "个版式，", len(files), "种排法，", len(pngs), "张总览", target)
