"""把力度/速度标记写进 MusicXML（纯标准库，两个 venv 都能跑）

analyze_marks.py 只负责“看见”标记，这里负责把它变成 MusicXML 里的
<direction>，让 MuseScore 能显示、让 musicxml_io 能读、让采样器按力度分层。

坐标换算说明：
  图片上的小节数（我们按小节线数的）和 homr 输出的小节数不一定相等——
  扫瞄件上被压断的小节线会让 homr 把两小节并成一节。所以这里按“全曲拍数比例”
  定位：dynamic 在纸面上的相对位置 → 全曲时间轴上的位置 → 落到最近的小节/拍。
  数量不一致时会返回 warning，提示可能偏 1~2 小节。
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

# 力度记号 → MIDI 力度。sfizz 的 Salamander 音色分力度层，这会影响音色而不只是音量
DYNAMIC_VEL = {
    "pppp": 12, "ppp": 24, "pp": 33, "p": 49, "mp": 64, "mf": 80,
    "f": 96, "ff": 112, "fff": 120, "ffff": 127,
    "fp": 78, "sf": 100, "sfz": 104, "fz": 100, "pf": 70,
}
DYNAMICS = set(DYNAMIC_VEL)

VEL_TO_DYNAMIC = [
    (12, "pppp"), (24, "ppp"), (33, "pp"), (49, "p"), (64, "mp"),
    (80, "mf"), (96, "f"), (112, "ff"), (120, "fff"),
]


def _measure_advance(measure, divisions: float, default_beats: float) -> tuple[float, float]:
    """返回 (本小节时长（拍）, divisions)。与 musicxml_io 的累加口径保持一致。"""
    pos = 0.0
    max_pos = 0.0
    div_el = measure.find("attributes/divisions")
    if div_el is not None and div_el.text:
        divisions = float(div_el.text)
    for el in measure:
        if el.tag == "attributes":
            d = el.find("divisions")
            if d is not None and d.text:
                divisions = float(d.text)
        elif el.tag == "backup":
            dur = el.find("duration")
            pos -= float(dur.text) if dur is not None and dur.text else 0.0
        elif el.tag == "forward":
            dur = el.find("duration")
            pos += float(dur.text) if dur is not None and dur.text else 0.0
            max_pos = max(max_pos, pos)
        elif el.tag == "note":
            dur = el.find("duration")
            dur_raw = float(dur.text) if dur is not None and dur.text else 0.0
            if el.find("chord") is None:
                pos += dur_raw
                max_pos = max(max_pos, pos)
    if max_pos <= 0:
        return default_beats, divisions
    beats = max_pos / divisions
    if beats > 2 * default_beats:
        return default_beats, divisions
    return beats, divisions


def _note_onsets(measure, divisions: float) -> list[tuple[float, int]]:
    """小节内每个 note 元素的起始位置（拍）与元素下标。"""
    out: list[tuple[float, int]] = []
    pos = 0.0
    for idx, el in enumerate(list(measure)):
        if el.tag == "backup":
            dur = el.find("duration")
            pos -= float(dur.text) if dur is not None and dur.text else 0.0
        elif el.tag == "forward":
            dur = el.find("duration")
            pos += float(dur.text) if dur is not None and dur.text else 0.0
        elif el.tag == "note":
            dur = el.find("duration")
            dur_raw = float(dur.text) if dur is not None and dur.text else 0.0
            is_chord = el.find("chord") is not None
            out.append(((pos - dur_raw if is_chord else pos) / divisions, idx))
            if not is_chord:
                pos += dur_raw
    return out


def _direction_dynamic(name: str, vel: int) -> ET.Element:
    d = ET.Element("direction", {"placement": "below"})
    dt = ET.SubElement(d, "direction-type")
    dyn = ET.SubElement(dt, "dynamics")
    ET.SubElement(dyn, name)
    ET.SubElement(d, "sound", {"dynamics": f"{vel / 127:.2f}"})
    return d


def _direction_tempo(bpm: int) -> ET.Element:
    d = ET.Element("direction", {"placement": "above"})
    dt = ET.SubElement(d, "direction-type")
    met = ET.SubElement(dt, "metronome")
    ET.SubElement(met, "beat-unit").text = "quarter"
    ET.SubElement(met, "per-minute").text = str(bpm)
    ET.SubElement(d, "sound", {"tempo": str(bpm)})
    return d


def inject(xml_path: str, marks: dict, xml_systems: list[int] | None = None,
           out_path: str | None = None) -> dict:
    """把 marks 里的速度、力度写进 MusicXML，返回统计与提示。

    xml_systems：homr 每行的（识别出的）小节数。给了就按行对齐，比全曲比例准。
    """
    tree = ET.parse(xml_path)
    root = tree.getroot()
    warnings: list[str] = []

    beats_per_measure = 4.0
    time_el = root.find(".//time")
    if time_el is not None:
        b = time_el.find("beats")
        bt = time_el.find("beat-type")
        try:
            beats_per_measure = int(b.text) * 4.0 / int(bt.text)
        except (AttributeError, TypeError, ValueError, ZeroDivisionError):
            pass

    parts = root.findall(".//part")
    if not parts:
        return {"warnings": ["MusicXML 里没有 part"]}
    part = parts[0]
    measures = part.findall("measure")

    # 每个小节的起点（拍）与 divisions，口径同 musicxml_io
    starts: list[float] = []
    divs: list[float] = []
    cur = 0.0
    divisions = 1.0
    for m in measures:
        adv, divisions = _measure_advance(m, divisions, beats_per_measure)
        starts.append(cur)
        divs.append(divisions)
        cur += adv
    total_beats = cur if cur > 0 else beats_per_measure * len(measures)

    # --- 速度：只写在小节 1 开头
    tempo = marks.get("tempo") or {}
    bpm = tempo.get("bpm")
    if bpm and measures:
        m0 = measures[0]
        # 放在 attributes 之后、第一个 note 之前
        idx = 0
        for i, el in enumerate(list(m0)):
            if el.tag == "attributes":
                idx = i + 1
        m0.insert(idx, _direction_tempo(int(bpm)))

    # --- 力度：按纸面相对位置映射到时间轴
    our_systems = marks.get("systems") or []
    our_counts = [s.get("measures", 0) for s in our_systems]
    our_measures = sum(our_counts)
    dyn = marks.get("dynamics") or []
    placed = 0
    if dyn and our_measures <= 0:
        warnings.append("没数出纸面上的小节数，力度位置无法定位，已跳过")
        dyn = []

    per_system_ok = (
        xml_systems is not None
        and len(xml_systems) == len(our_counts)
        and all(c > 0 for c in xml_systems)
        and all(c > 0 for c in our_counts)
    )
    beats_per_xml_measure = total_beats / max(len(measures), 1)

    cum_before = []
    acc = 0
    for c in our_counts:
        cum_before.append(acc)
        acc += c
    xml_cum = []
    acc = 0
    for c in (xml_systems or []):
        xml_cum.append(acc)
        acc += c

    for item in dyn:
        name = item["text"]
        vel = DYNAMIC_VEL.get(name, 80)
        sysi = item.get("system", 0)
        mi = item.get("measure_in_system") or 1
        frac = item.get("beat_frac") or 0.0
        if sysi >= len(cum_before):
            continue

        if per_system_ok:
            # 行内相对位置（0..1）→ homr 同一行的小节坐标
            local_frac = ((mi - 1) + frac) / our_counts[sysi]
            measure_pos = xml_cum[sysi] + local_frac * xml_systems[sysi]
        else:
            measure_pos = (cum_before[sysi] + (mi - 1) + frac) / our_measures * len(measures)

        pos_beat = measure_pos * beats_per_xml_measure
        pos_beat = min(max(pos_beat, 0.0), max(total_beats - 0.01, 0.0))

        # 落到哪个小节
        k = len(measures) - 1
        for i, st in enumerate(starts):
            nxt = starts[i + 1] if i + 1 < len(starts) else total_beats
            if st <= pos_beat < nxt:
                k = i
                break
        local = pos_beat - starts[k]

        # 小节头部的力度记号：谱号/调号把它挤到了右边，实际是“从这小节开头起”
        if local < 0.35 * beats_per_measure:
            local = 0.0

        # 贴到最近的音符起点上（避免落在休止符中间）
        m = measures[k]
        onsets = _note_onsets(m, divs[k])
        insert_at = len(list(m))
        if onsets:
            nearest = min(onsets, key=lambda o: abs(o[0] - local))
            insert_at = nearest[1]
        m.insert(insert_at, _direction_dynamic(name, vel))
        placed += 1

    if dyn and placed and not per_system_ok and our_measures != len(measures):
        warnings.append(
            f"纸面 {our_measures} 小节 / 识别结果 {len(measures)} 小节不一致，"
            f"力度位置按全曲比例换算，可能偏 1~2 小节"
        )
    elif dyn and placed and per_system_ok:
        gaps = [f"{a}→{b}" for a, b in zip(our_counts, xml_systems) if a != b]
        if gaps:
            warnings.append(
                "识别时少/多了小节（纸面→结果：" + "，".join(gaps) +
                "），力度在那一行内按比例分摊"
            )

    if out_path is None:
        out_path = xml_path
    tree.write(out_path, encoding="UTF-8", xml_declaration=True)
    return {"tempo": bpm, "dynamics": placed, "warnings": warnings}
