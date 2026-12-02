"""MusicXML 读取（够用版）

只处理渲染音频需要的部分：音高、时值、和弦、休止、多声部、速度、力度、延音线合并、倚音。
Audiveris / oemer / homr / MuseScore 导出的 .musicxml / .mxl(需先解压) 一般都能读。

不做的事：踏板、反复记号（反复会被展开成一次线性播放）。
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree as ET

STEP_SEMI = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

# 力度记号 → MIDI 力度（与 marks.py 保持一致）
DYNAMIC_VEL = {
    "pppp": 12, "ppp": 24, "pp": 33, "p": 49, "mp": 64, "mf": 80,
    "f": 96, "ff": 112, "fff": 120, "ffff": 127,
    "fp": 78, "sf": 100, "sfz": 104, "fz": 100, "pf": 70,
}


@dataclass
class XNote:
    start: float   # 拍
    dur: float
    pitch: int | None      # None = 休止
    vel: int = 80


def _load_root(path: str) -> ET.Element:
    if path.lower().endswith(".mxl"):
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.endswith(".xml"))
            return ET.fromstring(z.read(name))
    return ET.parse(path).getroot()


def _text(el, tag: str, default=None):
    found = el.find(tag)
    return found.text if found is not None and found.text is not None else default


def _direction_velocity(el) -> int | None:
    """从 <direction> 里取力度。同时支持 <dynamics><p/> 和 <sound dynamics="0.39"/>。"""
    dyn = el.find("direction-type/dynamics")
    if dyn is not None:
        for child in dyn:
            if child.tag in DYNAMIC_VEL:
                return DYNAMIC_VEL[child.tag]
    snd = el.find("sound[@dynamics]")
    if snd is not None:
        try:
            v = float(snd.get("dynamics"))
        except (TypeError, ValueError):
            return None
        if v <= 1.0:
            v *= 127.0
        return max(1, min(127, int(round(v))))
    return None


@dataclass
class _RawNote:
    start: float
    dur: float
    pitch: int | None
    staff: str = "1"
    voice: str = "1"
    tie_start: bool = False
    tie_stop: bool = False
    graces: list[int] | None = None


@dataclass
class _RawMeasure:
    """一个小节的原始内容，时长都还以 beats 为单位、相对小节起点。"""
    notes: list[_RawNote]
    dyns: list[tuple[float, int]]
    total: float                 # 这一小节实际走了多少拍
    beats: float | None          # 本小节声明的长度（拍），没有就是 None


def _snap(x: float) -> float:
    """把紧贴十六分音符网格的值吸附上去。

    识谱出来的时值经常是 0.23 / 0.74 这种，差一点点；不吸附的话
    小节里会攒出 3.62 拍这种怪长度。三连音（1/3）离网格远，不受影响。
    """
    grid = round(x * 4.0) / 4.0
    return grid if abs(x - grid) < 0.04 else x


def _tie_flags(el) -> tuple[bool, bool]:
    """同时兼容 <tie type=...> 与 <notations><tied type=.../>。"""
    start = False
    stop = False
    for t in el.findall("tie"):
        tp = t.get("type")
        if tp == "start":
            start = True
        elif tp == "stop":
            stop = True
    for t in el.findall("notations/tied"):
        tp = t.get("type")
        if tp == "start":
            start = True
        elif tp == "stop":
            stop = True
    return start, stop


def _pitch_from_el(el) -> int | None:
    p = el.find("pitch")
    if p is None:
        return None
    step = _text(p, "step", "C")
    alter = int(float(_text(p, "alter", 0)))
    octave = int(_text(p, "octave", 4))
    return 12 * (octave + 1) + STEP_SEMI.get(step, 0) + alter


def _read_measures(part) -> list[_RawMeasure]:
    """把一个 <part> 拆成逐小节的原始记录，不做任何跨小节的累积。"""
    out: list[_RawMeasure] = []
    divisions = 1.0
    beats_decl: float | None = None

    for measure in part.findall("measure"):
        pos = 0.0          # 绝对位置（divisions）
        max_pos = 0.0      # 多声部时取走到的最大位置
        raw_notes: list[_RawNote] = []
        raw_dyns: list[tuple[float, int]] = []
        pending_graces: dict[tuple[str, str], list[int]] = {}
        measure_beats = beats_decl

        for el in measure:
            if el.tag == "attributes":
                d = el.find("divisions")
                if d is not None and d.text:
                    divisions = float(d.text)
                t = el.find("time")
                if t is not None:
                    b = t.find("beats")
                    bt = t.find("beat-type")
                    if b is not None and bt is not None and b.text and bt.text:
                        try:
                            measure_beats = float(b.text) * 4.0 / float(bt.text)
                        except (TypeError, ValueError, ZeroDivisionError):
                            pass
            elif el.tag == "backup":
                pos -= float(_text(el, "duration", 0))
            elif el.tag == "forward":
                pos += float(_text(el, "duration", 0))
                max_pos = max(max_pos, pos)
            elif el.tag == "direction":
                vel_new = _direction_velocity(el)
                if vel_new is not None:
                    raw_dyns.append((pos / divisions, vel_new))
            elif el.tag == "note":
                st = _text(el, "staff", "1")
                vo = _text(el, "voice", "1")
                if el.find("grace") is not None:
                    gp = _pitch_from_el(el)
                    if gp is not None:
                        pending_graces.setdefault((st, vo), []).append(gp)
                    continue
                dur_raw = float(_text(el, "duration", 0))
                is_chord = el.find("chord") is not None
                start = (pos - dur_raw if is_chord else pos) / divisions
                pitch: int | None = None
                if el.find("rest") is None:
                    pitch = _pitch_from_el(el)
                    if pitch is None:
                        if not is_chord:
                            pos += dur_raw
                            max_pos = max(max_pos, pos)
                        continue
                if not is_chord:
                    pos += dur_raw
                    max_pos = max(max_pos, pos)
                if dur_raw <= 0:
                    continue
                tie_start, tie_stop = _tie_flags(el)
                graces = None
                if pitch is not None and not is_chord and (st, vo) in pending_graces:
                    graces = pending_graces.pop((st, vo))
                raw_notes.append(_RawNote(
                    _snap(start), _snap(dur_raw / divisions), pitch,
                    staff=st, voice=vo,
                    tie_start=tie_start, tie_stop=tie_stop,
                    graces=graces,
                ))

        if measure_beats is not None:
            beats_decl = measure_beats
        out.append(_RawMeasure(raw_notes, raw_dyns, max_pos / divisions, measure_beats))
    return out


def _guess_meter(per_part: list[list[_RawMeasure]]) -> float:
    """谱面没写拍号时，用各小节长度的众数当拍数。"""
    counts: dict[float, int] = {}
    for rows in per_part:
        for i, rm in enumerate(rows):
            total = round(rm.total * 4) / 4
            if total <= 0:
                continue
            if i == 0 and len(rows) > 2 and total < min(
                    (round(r.total * 4) / 4) for r in rows[1:] if r.total > 0):
                continue                      # 弱起小节不参与投票
            counts[total] = counts.get(total, 0) + 1
    if not counts:
        return 4.0
    return max(counts.items(), key=lambda kv: kv[1])[0]


def read_musicxml(path: str) -> tuple[list[XNote], int, tuple[int, int]]:
    root = _load_root(path)

    # 速度：只取谱面上的**第一个**速度标记，后面的变速一律忽略。
    # 以前先找 <sound tempo> 再找 <metronome>，等于让后面出现的小节
    # 节拍器记号覆盖开头的速度，整首曲子会被带偏。
    tempo = 100
    for el in root.iter():
        if el.tag == "sound":
            v = el.get("tempo")
            if v:
                try:
                    tempo = int(float(v))
                    break
                except (TypeError, ValueError):
                    pass
        elif el.tag == "per-minute" and el.text:
            try:
                tempo = int(float(el.text))
                break
            except (TypeError, ValueError):
                pass

    declared: float | None = None
    declared_pair = (4, 4)
    beats = root.find(".//time/beats")
    beat_type = root.find(".//time/beat-type")
    if beats is not None and beat_type is not None:
        try:
            declared_pair = (int(beats.text), int(beat_type.text))
            declared = declared_pair[0] * 4.0 / declared_pair[1]
        except (TypeError, ValueError, ZeroDivisionError):
            declared = None

    per_part = [_read_measures(part) for part in root.findall(".//part")]
    meter_beats = declared or _guess_meter(per_part)

    notes: list[XNote] = []
    grace_marks: set[int] = set()
    dyn_events: list[tuple[float, int]] = []

    for rows in per_part:
        measure_start = 0.0
        open_ties: dict[tuple[str, int], XNote] = {}
        for idx, rm in enumerate(rows):
            nominal = rm.beats or meter_beats
            scale = 1.0
            advance = nominal

            ratio = rm.total / nominal if nominal else 1.0
            if rm.total <= 0:
                advance = nominal                      # 空小节（全休止）照常走
            elif ratio >= 1.7 and abs(ratio - round(ratio)) < 0.15:
                # 识别时把两三小节并成了一节：按并了几节往前走，别压缩
                advance = round(ratio) * nominal
            elif rm.total > nominal * 1.05:
                # 只是多出来一点：压回去，小节线才不漂
                scale = nominal / rm.total
            elif rm.total < nominal * 0.95:
                if idx == 0 and rm.total <= nominal * 0.65:
                    advance = rm.total                 # 弱起小节（明显短于半小节多），按实际长度走
                else:
                    advance = nominal                  # 变短了：留空，不硬拉长

            for rn in rm.notes:
                abs_start = measure_start + rn.start * scale
                abs_dur = rn.dur * scale

                # 延音线合并：延续上一个同音高音符的时值，不重新击键
                if rn.pitch is not None and rn.tie_stop:
                    key = (rn.staff, rn.pitch)
                    prev = open_ties.get(key)
                    if prev is not None and abs((prev.start + prev.dur) - abs_start) <= 0.15:
                        prev.dur = max(prev.dur, abs_start + abs_dur - prev.start)
                        if not rn.tie_start:
                            open_ties.pop(key, None)
                        continue
                    open_ties.pop(key, None)

                # 倚音：从主音开头借一小段极短时值（不改变整小节节奏）
                if rn.pitch is not None and rn.graces:
                    n_g = len(rn.graces)
                    g_dur = min(0.10, abs_dur * 0.25 / n_g)
                    if g_dur >= 0.03 and abs_dur - n_g * g_dur >= 0.08:
                        for k, gp in enumerate(rn.graces):
                            gx = XNote(abs_start + k * g_dur, g_dur, gp)
                            notes.append(gx)
                            grace_marks.add(id(gx))
                        abs_start += n_g * g_dur
                        abs_dur -= n_g * g_dur

                xn = XNote(abs_start, abs_dur, rn.pitch)
                notes.append(xn)
                if rn.pitch is not None and rn.tie_start:
                    open_ties[(rn.staff, rn.pitch)] = xn

            for pos, vel in rm.dyns:
                dyn_events.append((measure_start + pos * scale, vel))

            measure_start += advance

    # 力度：每个音取“它之前最近的一个力度标记”，默认 mf 偏下（80）
    if dyn_events:
        dyn_events.sort()
        vel = 80
        j = 0
        for n in sorted(notes, key=lambda x: x.start):
            while j < len(dyn_events) and dyn_events[j][0] <= n.start + 1e-6:
                vel = dyn_events[j][1]
                j += 1
            n.vel = max(25, vel - 8) if id(n) in grace_marks else vel
    elif grace_marks:
        for n in notes:
            if id(n) in grace_marks:
                n.vel = max(25, n.vel - 8)

    if declared:
        m_beats, m_type = declared_pair
    else:
        # 没声明拍号就用推断值；4 拍一律写 4/4，其余按四分音符记
        m_beats = 4 if abs(meter_beats - 4.0) < 1e-6 else max(1, int(round(meter_beats)))
        m_type = 4
    return notes, tempo, (m_beats, m_type)
