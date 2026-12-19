"""把可选的连接与遮罩表应用到 1280×720 的分镜灰模和红框对位图。"""
import re

_HEADER = ["类型", "起点元素", "终点元素", "路径或范围", "说明"]
_SECTION = re.compile(r"^##[ \t]+连接与遮罩[ \t]*\r?$", re.M)
_BOX = re.compile(r"<div class=e style='[^']*'></div>")


def _rows(md):
    sections = _SECTION.split(md)
    if len(sections) == 1:
        return
    if len(sections) != 2:
        raise ValueError("「连接与遮罩」只能出现一次")
    body = re.split(r"^#{1,2}[ \t]+", sections[1], maxsplit=1, flags=re.M)[0]
    rows = [[field.strip() for field in line.strip()[1:].removesuffix("|").split("|")]
            for line in body.splitlines() if line.strip().startswith("|")]
    if not rows:
        if body.strip() not in ("", "无"):
            raise ValueError("「连接与遮罩」请使用表格或填无")
        return
    if (len(rows) < 2 or rows[0] != _HEADER or len(rows[1]) != len(_HEADER)
            or not all(re.fullmatch(r":?-+:?", s) for s in rows[1])):
        raise ValueError("「连接与遮罩」表头和分隔行应为 " + " | ".join(_HEADER))
    for i, row in enumerate(rows[2:], 1):
        if len(row) != len(_HEADER):
            raise ValueError(f"连接与遮罩第 {i} 行应有五列")
        yield row


def _percentages(value, count):
    parts = value.split(",")
    if len(parts) != count or any(not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", x) for x in parts):
        raise ValueError(f"需要 {count} 个用逗号分隔的百分数")
    numbers = tuple(map(float, parts))
    if max(numbers) > 100:
        raise ValueError("百分数须在 0 到 100 之间")
    return numbers


def _parse(md, boxes):
    links, masks = [], {}
    names = [e["name"] for e in boxes]
    for i, (kind, start, end, path, _) in enumerate(_rows(md), 1):
        try:
            if kind not in ("直线", "曲线", "箭头", "曲线箭头", "遮罩"):
                raise ValueError("未知类型 " + kind)
            for name in ([start] if kind == "遮罩" else [start, end]):
                if names.count(name) != 1:
                    raise ValueError("应引用唯一的非背景元素 " + name)
            if kind == "遮罩":
                if end != "—" or start in masks:
                    raise ValueError("每个元素最多一个遮罩，终点填 —")
                x, y, w, h = _percentages(path, 4)
                if w <= 0 or h <= 0 or x + w > 100 or y + h > 100:
                    raise ValueError("遮罩须在画布内且宽高为正")
                box = boxes[names.index(start)]
                if (min(x + w, box["x"] + box["w"]) <= max(x, box["x"])
                        or min(y + h, box["y"] + box["h"]) <= max(y, box["y"])):
                    raise ValueError("遮罩与目标元素不相交")
                masks[start] = (x, y, w, h)
                continue
            points = [_percentages(pair, 2) for pair in path.split()]
            curved = kind.startswith("曲线")
            if len(points) != (4 if curved else 2) or len(set(points)) == 1:
                raise ValueError("直线用两点，三次曲线用四点，点不能全部重合")
            coords = [f"{x * 12.8:.3f},{y * 7.2:.3f}" for x, y in points]
            cmd = "C" if curved else "L"
            arrow = ' marker-end="url(#tip)"' if kind.endswith("箭头") else ""
            links.append(f'<path d="M{coords[0]} {cmd}{" ".join(coords[1:])}"{arrow}/>')
        except ValueError as exc:
            raise ValueError(f"连接与遮罩第 {i} 行，{exc}") from exc
    return links, masks


def decorate(page, md, els, overlay=False):
    """传入空字符串只做校验。路径置于节点后方，遮罩只裁目标图形，保留标签。"""
    boxes = [e for e in els if e["shape"] != "背景"]
    links, masks = _parse(md, boxes)
    if not page or not (links or masks):
        return page
    color = "#ff453a" if overlay else "#5d5d58"
    if masks:
        # sketch_page 按元素顺序输出 class=e 的图形。用全屏容器保持原坐标系。
        if len(_BOX.findall(page)) != len(boxes):
            raise ValueError("灰模元素数与遮罩表不匹配")
        ordered = iter(boxes)

        def clip(match):
            mask = masks.get(next(ordered)["name"])
            if not mask:
                return match[0]
            x, y, w, h = mask
            inset = f"{y}% {100-x-w:.6f}% {100-y-h:.6f}% {x}%"
            return (f'<div style="position:absolute;inset:0;clip-path:inset({inset})">{match[0]}</div>'
                    f'<div style="position:absolute;left:{x}%;top:{y}%;width:{w}%;height:{h}%;'
                    f'border:1px dashed {color}"></div>')

        page = _BOX.sub(clip, page)
    if links:
        svg = (f'<svg viewBox="0 0 1280 720" style="position:absolute;inset:0;width:100%;height:100%" '
               f'fill="none" stroke="{color}" stroke-width="2.5" stroke-linecap="round">'
               '<defs><marker id="tip" markerUnits="userSpaceOnUse" markerWidth="14" markerHeight="14" '
               'refX="13" refY="7" orient="auto">'
               f'<path d="M0 0 L13 7 L0 14 Z" fill="{color}" stroke="none"/></marker></defs>'
               + "".join(links) + "</svg>")
        if "</style>" not in page:
            raise ValueError("无法在灰模页定位连接线图层")
        page = page.replace("</style>", "</style>" + svg, 1)
    return page
