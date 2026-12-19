"""分层索引。版式只描述固定区域，动作和样式从独立词表按 ID 引用。"""
from copy import deepcopy
import json
import re
import unicodedata
import layout_variants as arrangements

PARTS = {"motions": "动效.json", "styles": "风格.json"}


def norm(value):
    if not isinstance(value, str) or not value.strip() or value.strip() in {"待定", "待填", "—"}:
        raise ValueError("需要非空的区域名、关系和说明")
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()


def token(key, prefix):
    if not isinstance(key, str) or not re.fullmatch(prefix + r"[0-9]{2,}", key):
        raise ValueError(f"编号应为 {prefix} 加至少两位数字，实际 {key}")
    return key


def index(data, layer):
    rows = {}
    names = set()
    for item in data[layer]:
        key = token(item["id"], "M" if layer == "motions" else "F")
        name = norm(item["name"])
        if key in rows or name in names:
            raise ValueError("编号或同层名称重复 " + key)
        norm(item["rule"])
        rows[key] = item
        names.add(name)
    return rows


def records(layout):
    return [layout] + layout.get("sources", [])


def slot_signature(slots):
    """只比较稳定的信息区。区域名及其关系由复核人看图填写。"""
    if not isinstance(slots, dict) or not slots:
        raise ValueError("版式必须列出稳定区域及其相对位置")
    parts = frozenset((norm(k), norm(v)) for k, v in slots.items())
    if len({k for k, _ in parts}) != len(slots):
        raise ValueError("同一版式的区域名重复")
    return parts


def check_observation(take, expected, required=False):
    """预告、回放可以只有部分可见区域。完整变体需要共用整张灰模。"""
    kind, eid = take["kind"], take["take"]
    partial = kind in ("预告", "回放")
    if "observed_slots" not in take:
        if required and kind in ("变体", "重复"):
            raise ValueError(eid + " 需按稳定帧独立填写 observed_slots，再判断能否共用灰模")
        return
    actual = slot_signature(take["observed_slots"])
    if actual == expected or (partial and actual.issubset(expected)):
        return
    extra = sorted(k + " / " + v for k, v in actual - expected)
    missing = sorted(k + " / " + v for k, v in expected - actual)
    raise ValueError(f"{eid} 和主段的稳定区域不同。新增或变化 {extra}，缺少 {missing}。"
                     "核对命名与稳定帧，确有变化时先区分同版新排法与独立版式")


def validate(data):
    """验证引用与时间。允许同结构的内容、动效或风格变体，不允许它们再占一个编号。"""
    arrangements.groups(data)
    maps = {key: index(data, key) for key in PARTS}
    seen, takes, intervals = {}, {}, {}
    labels = set()
    refs = {k: [] for layer in maps.values() for k in layer}
    for i, row in enumerate(data["layouts"], 1):
        label = norm(row["name"])
        if label in labels:
            raise ValueError("版式名称重复 " + row["name"])
        labels.add(label)
        signature = slot_signature(row["slots"])
        if signature in seen:
            raise ValueError(row["name"] + " 与 " + seen[signature] + " 的固定区域相同。"
                             "复核分栏、层级和空间关系，若可共用灰模请合并，否则补全 slots")
        seen[signature] = row["name"]
        norm(row["intent"])
        if row.get("id", i) != i:
            raise ValueError("版式编号和顺序不一致")
        for take in records(row):
            if take is not row and ({"id", "name", "family", "slots", "intent", "value", "tier",
                                     "sources", "analysis", "runs"} & take.keys()):
                raise ValueError("片段不可覆盖所属版式的字段")
            eid = token(take["take"], "E")
            check_observation(take, signature, required=data.get("dedup_rule") in ("V4", "V5"))
            if eid in takes:
                raise ValueError("片段编号重复 " + eid)
            takes[eid] = take
            bounds = (take["start"], take["end"])
            if bounds in intervals:
                raise ValueError(f"区间 {bounds} 已归入 {intervals[bounds]}，请检查重复")
            intervals[bounds] = eid
            if not take["start"] < take["end"]:
                raise ValueError("片段时长必须为正")
            if take.get("cover_at") is not None and not take["start"] <= take["cover_at"] < take["end"]:
                raise ValueError("片段封面超出区间 " + eid)
            for layer, entries in maps.items():
                keys = take[layer[:-1] + "_ids"]
                if not isinstance(keys, list) or len(set(keys)) != len(keys):
                    raise ValueError("动效、风格均使用去重编号列表 " + eid)
                for key in keys:
                    if key not in entries:
                        raise ValueError(f"{eid} 引用了未知编号 {key}")
                    refs[key].append((i, eid))
            if take.get("kind") == "重复" and any(take[k[:-1]+"_ids"] != row[k[:-1]+"_ids"] for k in PARTS):
                raise ValueError("动作或风格不同，应记为变体 " + eid)
    for layer, rows in maps.items():
        for key, entry in rows.items():
            example = entry["example"]
            if example not in takes or key not in takes[example][layer[:-1] + "_ids"]:
                raise ValueError(f"{key} 的代表段 {example} 未反向引用该编号")
            shot = takes[example]
            if layer == "motions":
                norm(entry["phase"])
                times = entry["frames"]
                if len(times) != 3 or sorted(set(times)) != times:
                    raise ValueError(key + " 需要三个依次递增的动作时刻")
            else:
                times = [entry["at"]]
                if not 1 <= len(entry["points"]) <= 4:
                    raise ValueError("每种风格给出 1–4 个画面取色位置")
                for point in entry["points"]:
                    if len(point) != 2 or not all(type(x) is int and 0 <= x < limit for x, limit in
                            zip(point, (data["video"]["width"], data["video"]["height"]))):
                        raise ValueError("像素取色点超出画布 " + key)
            if not all(shot["start"] <= t < shot["end"] for t in times):
                raise ValueError(f"{key} 的观测时刻不在 {example} 内")
    return maps, takes, refs


def prepare(plan, video):
    spec = deepcopy(plan)
    if "bases" in spec:
        spec["dedup_rule"] = "V5"
    elif spec.get("dedup_rule") != "V4":
        raise ValueError("新计划须列出 bases。回读 V4 计划时须明确 dedup_rule 为 V4")
    for row in spec["layouts"]:
        variants = row.pop("takes")
        if not variants or variants[0].get("kind") != "主段" or any(
                t["kind"] == "主段" for t in variants[1:]):
            raise ValueError("每种排法的第一项是唯一主段")
        row["sources"] = variants[1:]
        for take in variants:
            if {"id", "name", "family", "slots", "tier", "value", "analysis", "sources"} & take.keys():
                raise ValueError("请将版式信息放在 takes 外")
            norm(take["note"])
            take.setdefault("layout", row["layout"])
            if take["layout"] != row["layout"]:
                raise ValueError("来源须指向同一基础结构")
            for k in ("action", "trigger", "finish"):
                norm(take[k])
        if (row.keys() & variants[0].keys()) - {"layout"}:
            raise ValueError("版式字段与示例字段冲突，时码、动效和风格只填在 takes")
        row.update(variants[0])
    spec["video"] = video
    validate(spec)
    return spec


def finish(data, plan, frame_rgb):
    data.pop("bases", None)
    if "bases" in plan:
        data["bases"] = plan["bases"]
    data.update(schema=3, dedup_rule=plan["dedup_rule"], motions=plan["motions"], styles=plan["styles"])
    maps, takes, refs = validate(data)
    arrangements.link_layers(data, maps, refs)
    v = data["video"]
    w, h = v["width"], v["height"]
    for kind, rows in maps.items():
        for key, obj in rows.items():
            if kind != "styles":
                continue
            rgb = frame_rgb(v["path"], obj["at"], w, h)
            colors = []
            for x, y in obj["points"]:
                idx = [3 * (b*w+a) for a in range(max(0,x-4),min(w,x+5))
                       for b in range(max(0,y-4),min(h,y+5))]
                mean = tuple(round(sum(rgb[j+i] for j in idx)/len(idx)) for i in range(3))
                colors.append("#%02X%02X%02X" % mean)
            obj["colors"] = colors
    return data


def save(directory, data):
    """三份可分别维护的索引。定义只出现一次，只有片段登记组合。"""
    payload = dict(data)
    for field, name in PARTS.items():
        rows = payload.pop(field)
        (directory / name).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    (directory / "shots.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def load(directory, data):
    if data.get("schema") != 3:
        return data
    for field, name in PARTS.items():
        data[field] = json.loads((directory / name).read_text(encoding="utf-8"))
    maps, _, refs = validate(data)
    arrangements.link_layers(data, maps, refs)
    return data


def select(data, layout, eid=None, variant=None):
    choices = arrangements.matching(data, layout, variant)
    if not choices:
        raise ValueError("未找到版式 " + str(layout))
    if not eid:
        return choices[0].row
    if data.get("schema") != 3:
        raise ValueError("只有分层索引支持指定片段")
    pair = next(((a.row, t) for a in choices for t in records(a.row) if t["take"] == eid), None)
    if not pair:
        raise ValueError(f"版式 {layout:02d}{variant or ''} 不包含 {eid}")
    parent, found = pair
    if found is parent:
        return parent
    common = {key: parent[key] for key in ("id", "name", "slots", "layout", "intent", "tier",
              "value", "family") if key in parent}
    return {**found, **common}


def export_plan(data):
    """输出便于再次维护的分层定义，剔除计算结果，重新 review 后取色和检查。"""
    if data.get("schema") != 3:
        raise ValueError("旧索引需先按固定区域复核")
    plan = {key: data[key] for key in ("schema", "title", "order", "omit", "rhythms")}
    plan["dedup_rule"] = data.get("dedup_rule", "V4")
    if "bases" in data:
        plan["bases"] = deepcopy(data["bases"])
    plan["layouts"] = []
    for item in data["layouts"]:
        row = {k:item[k] for k in ("name", "slots", "layout", "intent", "family", "value") if k in item}
        row["takes"] = [{k:v for k,v in part.items() if k not in
                        set(row) | {"id","shots","runs","analysis","tier","sources","cover_method","layout"}}
                        for part in records(item)]
        plan["layouts"].append(row)
    for key in PARTS:
        plan[key] = [{k:v for k,v in obj.items() if k not in {"examples","layouts","colors","variants"}} for obj in data[key]]
    return plan


def lookup(data, layout=None, motion=None, style=None, take=None, variant=None):
    if data.get("schema") != 3:
        raise ValueError("检索需要分层索引")
    maps = {k: index(data, k) for k in PARTS}
    for a in arrangements.matching(data, layout, variant):
        row = a.row
        for clip in records(row):
            if (motion and motion not in clip["motion_ids"]) or (style and style not in clip["style_ids"]):
                continue
            if take and take != clip["take"]:
                continue
            result = {"版式": "%02d %s" % (a.number, a.base["name"]), "片段": clip["take"],
                      "类型": clip["kind"], "秒": [clip["start"], clip["end"]], "说明": clip["note"]}
            if a.letter:
                result["排法"] = a.code + " " + row["name"]
                result["基础结构"] = a.base["core"]
            result["固定区域"] = row["slots"]
            if "observed_slots" in clip:
                result["片段区域"] = clip["observed_slots"]
            for field, label in (("motions", "动效"), ("styles", "风格")):
                result[label] = [key+" "+maps[field][key]["name"] for key in clip[field[:-1]+"_ids"]]
            yield result


def fields(row, data):
    def js(obj):
        return json.dumps(obj, ensure_ascii=False)
    empty = {"排列编号": '""', "排列名称": '""', "同版排法": "[]", "基础结构": '""', "基础说明": "", "来源标准": "旧索引",
             "片段类型": '""', "选段说明": "", "区域摘要": "", "版式编号": '""', "片段编号": '""', "区域关系": "[]", "动效引用": "[]",
             "风格引用": "[]", "动效标签": "[]", "风格标签": "[]",
             "版式结构": "", "动效规则": "", "参考风格": "", "关联片段": "[]"}
    if data.get("schema") != 3:
        return empty
    maps = {k: index(data, k) for k in PARTS}
    a = arrangements.identity(data, row)
    parent = a.row
    siblings = [x.code+" "+x.row["name"] for x in arrangements.matching(data, a.number)
                if x.code != a.code]
    info = dict(empty, 片段类型=js(row["kind"]), 选段说明=row["note"],
                区域摘要="　·　".join(k+"（"+v+"）" for k,v in parent["slots"].items()),
                来源标准=data.get("dedup_rule", "旧索引"), 基础结构=js(a.base.get("core", parent["layout"])),
                基础说明=a.base.get("core", parent["layout"]),
                排列编号=js(a.code if a.letter else ""), 排列名称=js(parent["name"]), 同版排法=js(siblings),
                版式编号=js("%02d" % a.number), 片段编号=js(row["take"]),
                版式结构=parent["layout"], 区域关系=js([k+" / "+v for k,v in parent["slots"].items()]),
                关联片段=js([t["take"] for t in records(parent) if t["take"] != row["take"]]))
    observed = row.get("observed_slots")
    if observed:
        region = "、".join(k+"（"+v+"）" for k,v in observed.items())
        info["选段说明"] += "。本段观察到的区域有" + region + "。"
    elif row["kind"] in ("预告", "回放"):
        info["选段说明"] += "。本段未逐项标记可见区域，请按参考帧核对，勿将完整版式视为本段实测。"
    for k, link, tags, notes in (("motions","动效引用","动效标签","动效规则"),
                                  ("styles","风格引用","风格标签","参考风格")):
        keys = row[k[:-1]+"_ids"]
        info[link] = js(keys)
        info[tags] = js([maps[k][code]["name"] for code in keys])
        if k == "motions" and not keys:
            static = row.get("action", "").strip("。 ") in {"静态保持", "静态", "静止", "静止保持", "定格"}
            info[tags] = js(["静态保持" if static else "未单列动效"])
            info[notes] = "静态保持，按所选段填写停留时长。" if static else "本段未单列动效，按画面核对是否有可见动作。"
            continue
        lines = []
        for code in keys:
            x = maps[k][code]
            evidence = ("，代表段 "+x["example"]+"，原片秒 "+js(x["frames"])) if k=="motions" else (
                "，代表段 "+x["example"]+"，原片 %.3f 秒，9×9 像素均值 " % x["at"]+
                "、".join(f"({a},{b}) {color}" for (a,b),color in zip(x["points"],x["colors"])))
            lines.append("- "+code+" "+x["name"]+"　"+x["rule"]+evidence)
        info[notes] = "\n".join(lines)
    return info
