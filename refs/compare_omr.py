"""两个 OMR 结果的逐小节对比

用法：python compare_omr.py a.musicxml b.musicxml [--json out.json]

对齐方式：按小节号对齐，每小节内部按音高排序后比较（不做逐音对齐——
两个引擎的音符切分粒度经常不同，逐音对齐会放大误差）。
输出每小节的：音符数、音高集合的 Jaccard 相似度、音区中位数差。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import xml.etree.ElementTree as ET

STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def read(path: str) -> list[list[tuple[int, float]]]:
    """返回 [小节][(pitch, dur_beats), ...]"""
    root = ET.parse(path).getroot()
    div = 1.0
    d = root.find(".//divisions")
    if d is not None and d.text:
        div = float(d.text)
    out = []
    for measure in root.findall(".//part/measure") or root.findall(".//measure"):
        notes = []
        for n in measure.findall("note"):
            p = n.find("pitch")
            if p is None:
                continue
            dur = n.findtext("duration")
            notes.append((
                int(p.findtext("octave") or 4) * 12 + STEP.get(p.findtext("step") or "C", 0)
                + int(float(p.findtext("alter") or 0)),
                (float(dur) / div) if dur else 0.0,
            ))
        out.append(notes)
    return out


def jaccard(a: list[int], b: list[int]) -> float:
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return 1.0
    return len(sa & sb) / len(sa | sb)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    A, B = read(args.a), read(args.b)
    n = max(len(A), len(B))
    rows = []
    print(f"小节数：A={len(A)}  B={len(B)}")
    print(f"{'小节':>4} {'A音数':>5} {'B音数':>5} {'重合度':>6} {'A音区':>6} {'B音区':>6}  备注")
    for i in range(n):
        a = A[i] if i < len(A) else []
        b = B[i] if i < len(B) else []
        pa = [x[0] for x in a]
        pb = [x[0] for x in b]
        j = jaccard(pa, pb)
        ma = int(statistics.median(pa)) if pa else 0
        mb = int(statistics.median(pb)) if pb else 0
        flag = ""
        if not a or not b:
            flag = "有一边是空的"
        elif j < 0.5:
            flag = "差异大"
        elif abs(ma - mb) >= 7:
            flag = f"音区差 {ma - mb:+d}"
        print(f"{i + 1:>4} {len(a):>5} {len(b):>5} {j:>6.2f} {ma:>6} {mb:>6}  {flag}")
        rows.append({"measure": i + 1, "notes_a": len(a), "notes_b": len(b),
                     "jaccard": round(j, 3), "median_a": ma, "median_b": mb, "flag": flag})

    total_a = [p for m in A for p, _ in m]
    total_b = [p for m in B for p, _ in m]
    print(f"\n总音符：A={len(total_a)}  B={len(total_b)}")
    print(f"整体重合度：{jaccard(total_a, total_b):.2f}")
    if total_a:
        print(f"A 音域 {min(total_a)}~{max(total_a)}  中位 {int(statistics.median(total_a))}")
    if total_b:
        print(f"B 音域 {min(total_b)}~{max(total_b)}  中位 {int(statistics.median(total_b))}")
    good = sum(1 for r in rows if not r["flag"])
    print(f"基本一致的小节：{good}/{n}")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
