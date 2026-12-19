"""V5 只给基础版式编号。具体排法各自保有区域、来源和代表帧。"""
from typing import NamedTuple
import unicodedata


class Arrangement(NamedTuple):
    number: int
    base: dict
    letter: str
    row: dict

    @property
    def code(self):
        return f"{self.number:02d}{self.letter}"


def _key(name):
    if not isinstance(name, str) or not name.strip() or name.strip() in {"待填", "待定", "—"}:
        raise ValueError("基础版式名称、结构和排法名均须明确")
    return "".join(unicodedata.normalize("NFKC", name).casefold().split())


def groups(data):
    """按总览顺序返回每组排法。V4 及更早版本保留原编号。"""
    rows = data["layouts"]
    if "bases" not in data:
        if data.get("dedup_rule") == "V5":
            raise ValueError("V5 缺少基础版式 bases")
        return [[Arrangement(row.get("id", i), row, "", row)] for i, row in enumerate(rows, 1)]
    bases = data["bases"]
    if not isinstance(bases, list) or not bases:
        raise ValueError("bases 应逐项列出基础版式")
    available = {row["name"]: row for row in rows}
    if len(available) != len(rows):
        raise ValueError("排法名称重复")
    names, result = set(), []
    for number, base in enumerate(bases, 1):
        key = _key(base["name"])
        if key in names:
            raise ValueError("基础版式重复 " + base["name"])
        names.add(key)
        _key(base["core"])
        members = base["variants"]
        if not isinstance(members, list) or not 1 <= len(members) <= 26:
            raise ValueError("每个基础版式需按顺序列出 1–26 种排法，第一种为主图")
        series = []
        for i, name in enumerate(members):
            _key(name)
            if name not in available:
                raise ValueError("排法不存在或重复归组 " + name)
            series.append(Arrangement(number, base, chr(ord("A")+i), available.pop(name)))
        result.append(series)
    if available:
        raise ValueError("排法尚未归组 " + "、".join(available))
    return result


def matching(data, layout=None, variant=None):
    if variant is not None:
        if layout is None or "bases" not in data:
            raise ValueError("--variant 需配合 V5 的 --layout 使用")
        variant = variant.strip().upper()
        if len(variant) != 1 or not "A" <= variant <= "Z":
            raise ValueError("--variant 填排法字母，如 B")
    result = [a for group in groups(data) for a in group
              if (layout is None or a.number == layout) and (variant is None or a.letter == variant)]
    if variant is not None and not result:
        raise ValueError(f"找不到排法 {layout:02d}{variant}")
    return result


def identity(data, row):
    return next(a for a in matching(data) if a.row["id"] == row["id"])


def link_layers(data, maps, refs):
    """由真实片段生成反向索引，不把一组排法的动作或材质相互套用。"""
    by_row = {a.row["id"]: a for a in matching(data)}
    for layer in maps.values():
        for code, obj in layer.items():
            obj["layouts"] = sorted({by_row[i].number for i, _ in refs[code]})
            obj["examples"] = [eid for _, eid in refs[code]]
            if "bases" in data:
                obj["variants"] = sorted({by_row[i].code for i, _ in refs[code]})
