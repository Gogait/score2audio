"""识别质量体检：说清楚这一次识别，哪些小节不可信。

OMR 没有"对/错"的开关，只能给证据。这里不重新识别，只把已经拿到的东西
（homr 的 MusicXML、可选的 marks.json）算成几条客观指标：

1. 每小节左右手各有几个音 —— 整只手一个音都没有的小节，一定是漏了
2. 每小节实际时值 vs 拍号 —— 差得多说明小节线被漏检，音符挤进了别的小节
3. 全场静默缝隙 —— 识谱漏音最直接的痕迹（与 timing_fix 同一口径）
4. 小节数交叉校验 —— homr 解码出来的 vs 图像上按小节线数出来的

输出是一个 dict，`format_report()` 负责变成给人看的几行。不改任何文件。
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

import musicxml_io
import timing_fix


def _q(tag: str) -> str:
    return tag.split("}")[-1]


def _staff_stats(part) -> list[dict[int, tuple[int, float]]]:
    """每个小节各谱表的 (实音数, 含休止覆盖拍数)。"""
    out: list[dict[int, tuple[int, float]]] = []
    div = 1.0
    for measure in part:
        if _q(measure.tag) != "measure":
            continue
        d_el = measure.find("attributes/divisions")
        if d_el is not None and d_el.text:
            try:
                div = float(d_el.text)
            except ValueError:
                pass
        counts: dict[int, int] = {}
        covered: dict[int, float] = {}
        for el in measure:
            if _q(el.tag) != "note":
                continue
            if el.find("grace") is not None:
                continue
            st = 1
            se = el.find("staff")
            if se is not None and se.text:
                try:
                    st = int(se.text)
                except ValueError:
                    st = 1
            dur_el = el.find("duration")
            dur = 0.0
            if dur_el is not None and dur_el.text:
                try:
                    dur = float(dur_el.text) / div
                except ValueError:
                    dur = 0.0
            if el.find("chord") is None:
                covered[st] = covered.get(st, 0.0) + dur
            if el.find("rest") is None and el.find("pitch") is not None:
                counts[st] = counts.get(st, 0) + 1
        merged: dict[int, tuple[int, float]] = {}
        for st in set(counts) | set(covered):
            merged[st] = (counts.get(st, 0), covered.get(st, 0.0))
        out.append(merged)
    return out


def inspect(xml_path: str, marks: dict | None = None) -> dict:
    """体检一份识别结果，返回指标字典。"""
    root = musicxml_io._load_root(xml_path)
    parts = root.findall(".//part")
    if not parts:
        return {"ok": False, "reason": "没有 <part>"}

    staff = _staff_stats(parts[0])
    raw = musicxml_io._read_measures(parts[0])
    n = min(len(staff), len(raw))

    missing_voice: list[dict] = []
    odd_beats: list[dict] = []
    for i in range(n):
        c = staff[i]
        nominal = raw[i].beats or 4.0
        total_notes = sum(v[0] for v in c.values())
        # 某只手 0 个音、且连半小节以上的休止符都没写（说明真漏了，不是正常整小节休止）
        if total_notes >= 3 and len(c) >= 1:
            for st in (1, 2):
                n_cnt, cov = c.get(st, (0, 0.0))
                if n_cnt == 0 and cov < nominal * 0.5:
                    missing_voice.append({"measure": i + 1, "staff": st})
        diff = raw[i].total - nominal
        if abs(diff) > 0.75:
            odd_beats.append({"measure": i + 1, "beats": round(raw[i].total, 2),
                              "nominal": nominal})

    # 静默缝隙：和渲染时看的完全是一个口径
    notes, tempo, meter = musicxml_io.read_musicxml(xml_path)
    sounding = [x for x in notes if x.pitch is not None]
    gaps = [(round(a, 2), round(b, 2), round(b - a, 2))
            for a, b in timing_fix.coverage_gaps(sounding)
            if b - a >= 0.2]

    bars_on_page = None
    if marks:
        try:
            bars_on_page = sum(int(s.get("measures") or 0) for s in marks["systems"])
        except (KeyError, TypeError, ValueError):
            bars_on_page = None

    score = 100
    score -= 5 * len(missing_voice)
    score -= 2 * len(odd_beats)
    score -= 3 * len([g for g in gaps if g[2] >= 0.5])
    score = max(0, min(100, score))

    if score >= 85:
        verdict = "可听"
    elif score >= 65:
        verdict = "草稿级，重要的地方要校一遍"
    else:
        verdict = "漏得比较多，建议按下面的清单人工核对"

    return {
        "ok": True,
        "measures": n,
        "notes": len(sounding),
        "missing_voice": missing_voice,
        "odd_beats": odd_beats,
        "gaps": gaps,
        "bars_on_page": bars_on_page,
        "score": score,
        "verdict": verdict,
    }


def format_report(info: dict) -> list[str]:
    """把 inspect() 的结果变成几行中文。"""
    if not info.get("ok"):
        return [f"体检：跳过（{info.get('reason', '未知原因')}）"]

    out = [f"体检    : 可信度 {info['score']}/100 —— {info['verdict']}",
           f"          {info['measures']} 小节 / {info['notes']} 个音"]

    mv = info.get("missing_voice") or []
    if mv:
        grouped: dict[str, list[str]] = {}
        for m in mv:
            hand = "右手" if m["staff"] == 1 else "左手"
            grouped.setdefault(hand, []).append(str(m["measure"]))
        parts = [f"{hand}第 {'、'.join(nums)} 小节一个音都没有"
                 for hand, nums in grouped.items()]
        out.append(f"          漏声部：{'；'.join(parts)}")

    ob = info.get("odd_beats") or []
    if ob:
        nums = "、".join(f"{m['measure']}({m['beats']:g}/{m['nominal']:g}拍)"
                        for m in ob)
        out.append(f"          小节时值不整：{nums}")

    gp = info.get("gaps") or []
    if gp:
        worst = max(gp, key=lambda g: g[2])
        out.append(f"          静默缝隙 {len(gp)} 处，最长 {worst[2]:g} 拍"
                   f"（第 {_measure_of(worst[0], info)} 小节附近）")

    bp = info.get("bars_on_page")
    if bp and bp != info["measures"]:
        worse = "少" if bp > info["measures"] else "多"
        out.append(f"          小节数校验：图像上数出 {bp} 小节，识别结果 "
                   f"{info['measures']} 小节（{worse} {abs(bp - info['measures'])} 个）。"
                   f"两边都可能不准，只作提示")

    return out


def _measure_of(beat: float, info: dict) -> int:
    """把全曲拍位粗算回小节号（按 4 拍一小节），只用于提示。"""
    return int(beat // 4) + 1
