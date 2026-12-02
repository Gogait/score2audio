"""把多页识别出的 MusicXML 拼成一份（纯标准库）

场景：一份 PDF 有好几页乐谱，homr 一次只能吃一张图，于是每页各出一份
MusicXML，这里按顺序把小节接起来，交给渲染。

拼法：以第一页为骨架（保留 work/identification/part-list），后续页只取
它 <part> 里的 <measure>，依次追加。MusicXML 的时间顺序就是 measure 的
先后顺序，所以直接 append 即可。

两个坑：
  1. 每页的 divisions 可能不同（homr 按页独立计算）。不同就把后续页的
     duration 按比例换算到首页的 divisions，并删掉该页的 divisions 声明，
     否则时值会整体错位。
  2. 后续页第一个 measure 里的 key / time / clef 保留——谱号中途换是正常的，
     播放器会照做。只有 divisions 必须统一。
"""

from __future__ import annotations

import copy
import os
from xml.etree import ElementTree as ET

_TIME_TAGS = {"duration", "backup", "forward"}


def _first_divisions(part) -> int | None:
    for m in part.findall("measure"):
        d = m.find("attributes/divisions")
        if d is not None and d.text:
            try:
                return int(d.text)
            except ValueError:
                return None
    return None


def _scale_durations(measure, num: int, den: int) -> None:
    """把 measure 里所有时值乘 num/den（den→num 单位换算）。"""
    if num == den:
        return
    for tag in _TIME_TAGS:
        for el in measure.iter(tag):
            if el.text is None:
                continue
            try:
                v = int(el.text)
            except ValueError:
                continue
            el.text = str(max(1, round(v * num / den)))


def _drop_divisions(measure) -> None:
    """删掉后续页的 divisions 声明（已在别处换算过），保留 key/time/clef。"""
    for attrs in measure.findall("attributes"):
        for d in attrs.findall("divisions"):
            attrs.remove(d)


def _find_part(root, part_id: str | None, index: int):
    parts = root.findall("part")
    if part_id:
        for p in parts:
            if p.get("id") == part_id:
                return p
    return parts[index] if index < len(parts) else None


def merge(paths: list[str], out_path: str) -> dict:
    """合并若干 MusicXML，写 out_path，返回统计信息。"""
    paths = [p for p in paths if p and os.path.exists(p)]
    if not paths:
        raise ValueError("没有可合并的 MusicXML")
    if len(paths) == 1:
        if os.path.abspath(paths[0]) != os.path.abspath(out_path):
            with open(paths[0], "rb") as src, open(out_path, "wb") as dst:
                dst.write(src.read())
        return {"pages": 1, "measures": len(ET.parse(out_path).getroot().findall(".//measure"))}

    base = copy.deepcopy(ET.parse(paths[0]).getroot())
    notes: list[str] = []

    base_parts = base.findall("part")
    if not base_parts:
        raise ValueError("第一页 MusicXML 里没有 part")
    base_div = _first_divisions(base_parts[0])

    for idx, path in enumerate(paths[1:], start=2):
        root = ET.parse(path).getroot()
        for pi, src_part in enumerate(root.findall("part")):
            dst_part = _find_part(base, src_part.get("id"), pi)
            if dst_part is None:
                continue
            div = _first_divisions(src_part)
            measures = src_part.findall("measure")
            for mi, m in enumerate(measures):
                m = copy.deepcopy(m)
                # 只处理本页第一次出现的 attributes，避免误伤中途变谱号
                if base_div and div and div != base_div:
                    _scale_durations(m, base_div, div)
                    if mi == 0:
                        _drop_divisions(m)
                dst_part.append(m)
            if base_div and div and div != base_div:
                notes.append(f"第 {idx} 页 divisions={div}，已换算为 {base_div}")

    # 全曲小节重新编号，MuseScore 里看起来才连续
    for part in base.findall("part"):
        for n, m in enumerate(part.findall("measure"), start=1):
            m.set("number", str(n))

    ET.ElementTree(base).write(out_path, encoding="utf-8", xml_declaration=True)
    return {
        "pages": len(paths),
        "measures": len(base_parts[0].findall("measure")),
        "notes": notes,
    }
