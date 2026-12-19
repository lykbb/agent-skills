#!/usr/bin/env python3
"""只读召回分镜卡候选。只解析本地卡头，不加载视频、正文、工程或模型。"""
import argparse
import csv
import json
import re
import unicodedata
from pathlib import Path

# 一组只算一次。只使用能指向具体画面任务的短语，避免单凭 AI、工具、演示命中。
CONCEPTS = (
    ("提示词", "输入框", "打字", "逐字输入", "输入要求", "输入指令", "输入一段", "输入一条", "输入问题",
     "输入这段", "键入", "敲入", "打进去", "敲进去", "输入提示", "prompt"),
    ("对比", "对照", "比较", "前后变化", "分屏", "差异", "改造前", "左右两边"),
    ("强调数字", "数字强调", "数字滚动", "计数器", "倒计时", "百分比", "增长率", "数据变化"),
    ("讲流程", "流程图", "分步骤", "依次展示", "步骤拆解", "处理流程", "时间线"),
    ("关键词高亮", "关键词反白", "重点标注", "划重点", "高亮关键词"),
    ("放大局部", "局部放大", "局部特写", "推近", "放大细节"),
    ("开场", "片头", "标题入场", "开头亮相"),
    ("过渡", "转场", "切换场景", "镜头衔接"),
)


def norm(s):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", s).casefold())


def header(path):
    """读取模板使用的简单标量、单行列表和分行列表，不执行 YAML 标签。"""
    fields = {}
    with path.open(encoding="utf-8-sig") as src:
        if src.readline(256).strip() != "---":
            return {}
        key = None
        for _ in range(100):
            line = src.readline(4096)
            if not line:
                break
            if line.strip() == "---":
                return fields
            if line.startswith((" ", "\t")) and line.strip().startswith("- ") and key:
                fields[key].append(line.strip()[2:].strip(" '\""))
            elif ":" in line and not line[0].isspace():
                key, value = line.split(":", 1)
                value = value.strip()
                if value.startswith("[") and value.endswith("]"):
                    fields[key] = [x.strip(" '\"") for x in next(csv.reader([value[1:-1]], skipinitialspace=True)) if x.strip()]
                else:
                    fields[key] = [value.strip("'\"")] if value else []
    return {}


def first(meta, key):
    return next(iter(meta.get(key, [])), "")


def card_files(root):
    for path in sorted(root.rglob("*.md")):
        if any(part.startswith((".", "_")) for part in path.relative_to(root).parts):
            continue
        if path.is_file() and path.resolve().is_relative_to(root):
            yield path


def match(path, meta, args):
    name = first(meta, "卡名") or path.stem
    group = first(meta, "分组") or path.parent.parent.name
    purpose = meta.get("用途标签", [])
    motion = meta.get("运动标签", [])
    terms = [name, group, *purpose, *motion]
    searchable = [norm(t) for t in terms if t.strip()]
    q = norm(" ".join([args.query, *args.intent]))
    m = norm(" ".join(args.motion))
    exact = [t for t in terms if len(norm(t)) >= 2 and norm(t) not in {"ai", "演示工具", "讲解操作步骤", "产品演示"}
             and norm(t) in q]
    alias = [words[0] for words in CONCEPTS
             if any(word in q for word in words) and any(word in term for term in searchable for word in words)]
    moves = [t for t in motion if len(norm(t)) >= 2 and norm(t) in m]
    if not exact and not alias and not moves:
        return None
    ref = first(meta, "参考时长秒")
    aspect = first(meta, "画幅")
    checks = []
    if args.aspect and aspect and aspect.replace("：", ":") != args.aspect.replace("：", ":"):
        checks.append("画幅不同，需重新排版")
    if args.seconds and re.fullmatch(r"\d+(\.\d+)?", ref) and args.seconds < float(ref):
        checks.append("目标短于参考，检查能否保留主动作和阅读停留")
    if not purpose or not motion:
        checks.append("卡头标签不全，复核正文")
    absent = [suffix for suffix in ("_参考.mp4", "_灰模.png", ".gif")
              if not path.with_name(path.stem + suffix).is_file()]
    if absent:
        checks.append("缺少 " + "、".join(absent))
    # 排序只用于缩小阅读范围。没有可解释的命中项，不凭画幅或时长补足名额。
    rank = (int(name in exact), len(set(exact) & set(purpose)), len(set(exact)),
            len(alias), len(moves), int(bool(args.aspect and args.aspect == aspect)))
    row = {"分镜卡": group + "/" + name, "路径": str(path), "直接命中": sorted(set(exact)),
           "相关概念": alias, "运动命中": moves, "用途标签": purpose, "运动标签": motion,
           "画幅": aspect, "参考时长秒": ref, "内容限制": first(meta, "内容限制"),
           "口播同步": first(meta, "口播同步"), "复核项": checks}
    return rank, row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--library", type=Path, required=True, help="要检索的分镜库目录")
    p.add_argument("--query", default="", help="一个镜头的口播或画面需求")
    p.add_argument("--intent", action="append", default=[], help="语义判断后的画面用途，可重复")
    p.add_argument("--motion", action="append", default=[], help="希望的运动标签，可重复")
    p.add_argument("--aspect", help="目标画幅，如 9:16")
    p.add_argument("--seconds", type=float, help="目标时长，用于适配提示")
    p.add_argument("--limit", type=int, default=10)
    args = p.parse_args()
    root = args.library.expanduser().resolve()
    if not root.is_dir():
        p.error("分镜库目录不可用：" + str(root))
    if not any(norm(x) for x in [args.query, *args.intent, *args.motion]):
        p.error("请提供 --query、--intent 或 --motion")
    if args.limit < 1 or (args.seconds is not None and not 0 < args.seconds < float("inf")):
        p.error("时长和候选数必须为正")
    results, skipped, count = [], [], 0
    for path in card_files(root):
        try:
            meta = header(path)
            if not meta or first(meta, "卡名") in ("", "{卡名}", "待填"):
                skipped.append(str(path))
                continue
            count += 1
            result = match(path, meta, args)
            if result:
                results.append(result)
        except (OSError, UnicodeError, csv.Error):
            skipped.append(str(path))
    results.sort(key=lambda x: x[0], reverse=True)
    print(json.dumps({"已读卡头": count, "跳过数": len(skipped), "跳过示例": skipped[:3],
                      "命中数": len(results), "候选": [row for _, row in results[:args.limit]]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
