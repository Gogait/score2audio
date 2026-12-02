"""识谱节奏与小节对齐修复（仅用于 OMR 输出的 MusicXML）

homr 用单一全局时间游标同时推进左右手（两个谱表），这在真实扫描件上会造成四类
典型节奏错误，直接导致音频"时快时慢 + 静默卡顿"：

  1. 虚假三连音：指法数字 "3" 被误认成三连音 [3/2]，12 个十六分音符缩成 2 拍，
     演奏快 1.5 倍并在小节末留 1 拍空白。还原 [3/2] 后正好 4 拍。
  2. 双手串行/脱节：漏掉一个 chord 标记会让左右手先后播放（小节膨胀到 5/6/8 拍），
     或一只手时值少算把另一只手也拖偏、撞出虚假多声部。按谱表拆开校验，能独立凑整
     的谱表按自身时值排布，不再被另一只手拖偏。
  3. 符杠少/多认一条（时值减半）：连续若干音符被读成 32 分（0.125）而非 16 分（0.25），
     或 16 分读成 8 分，使本声部缺口 Δ 恰好等于 k × d_min（代数恒等）。翻倍这些
     最短音后正好填满小节，彻底消除"前半段快一倍 + 后半段静默"。
  4. 音阶首音少算一半 / 多余短休止：如 15 个十六分音符（3.75 拍，首音应为八分）
     或小节头多出一个 1/16 休止（4.25 拍），只在能精确对齐到拍号时才修。

所有规则均为通用乐理约束，只在"修改后严格恢复到小节拍号"时触发，不碰原本就正常的小节。
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from fractions import Fraction
from xml.etree import ElementTree as ET


# 时值（拍）→ (MusicXML <type>, 附点数)
_DUR_TYPE_MAP: dict[Fraction, tuple[str, int]] = {
    Fraction(4, 1): ("whole", 0),
    Fraction(3, 1): ("half", 1),
    Fraction(2, 1): ("half", 0),
    Fraction(3, 2): ("quarter", 1),
    Fraction(1, 1): ("quarter", 0),
    Fraction(3, 4): ("eighth", 1),
    Fraction(1, 2): ("eighth", 0),
    Fraction(3, 8): ("16th", 1),
    Fraction(1, 4): ("16th", 0),
    Fraction(3, 16): ("32nd", 1),
    Fraction(1, 8): ("32nd", 0),
    Fraction(1, 16): ("64th", 0),
}


@dataclass
class _Item:
    """一个谱表上的单个发声事件（单音、同拍同长和弦、或休止）及其前置倚音。"""
    staff: str
    voice: str
    orig_start: Fraction
    start: Fraction
    dur: Fraction
    is_rest: bool
    tuplet: tuple[int, int] | None  # (actual, normal) or None
    notes: list[ET.Element]         # 主音 + chord 音
    graces: list[ET.Element] = field(default_factory=list)


def _lcm(a: int, b: int) -> int:
    return abs(a * b) // math.gcd(a, b) if a and b else max(a, b, 1)


def _text(el, tag: str, default=None):
    child = el.find(tag)
    return child.text if child is not None and child.text is not None else default


def _snap_frac(val: Fraction) -> Fraction:
    return val


def _update_note_type_and_dots(note_el: ET.Element, dur_beats: Fraction) -> None:
    """把修改过时值的音符的 <type> 和 <dot> 同步更新，方便 MuseScore 正确显示。"""
    info = _DUR_TYPE_MAP.get(dur_beats)
    if info is None:
        return
    type_name, n_dots = info
    t_el = note_el.find("type")
    if t_el is not None:
        t_el.text = type_name
    for d in list(note_el.findall("dot")):
        note_el.remove(d)
    if n_dots:
        # 插在 <type> 之后（或末尾）
        children = list(note_el)
        ins = len(children)
        for idx, ch in enumerate(children):
            if ch.tag == "type":
                ins = idx + 1
                break
        for k in range(n_dots):
            note_el.insert(ins + k, ET.Element("dot"))


def _strip_tuplet_xml(note_el: ET.Element) -> None:
    tm = note_el.find("time-modification")
    if tm is not None:
        note_el.remove(tm)
    notations = note_el.find("notations")
    if notations is not None:
        for tup in list(notations.findall("tuplet")):
            notations.remove(tup)


def _guess_nominal(part: ET.Element) -> Fraction:
    """找乐谱的默认小节拍数（优先用 <time>，否则用小节长度众数）。"""
    t = part.find(".//attributes/time")
    if t is not None:
        b, bt = _text(t, "beats"), _text(t, "beat-type")
        if b and bt:
            try:
                return Fraction(int(b) * 4, int(bt))
            except (ValueError, ZeroDivisionError):
                pass
    counts: dict[Fraction, int] = {}
    div = 1
    for m in part.findall("measure"):
        d = m.find("attributes/divisions")
        if d is not None and d.text:
            div = int(d.text)
        pos = 0
        max_pos = 0
        for el in m:
            if el.tag == "backup":
                pos -= int(_text(el, "duration", 0))
            elif el.tag == "forward":
                pos += int(_text(el, "duration", 0))
                max_pos = max(max_pos, pos)
            elif el.tag == "note" and el.find("grace") is None and el.find("chord") is None:
                pos += int(_text(el, "duration", 0))
                max_pos = max(max_pos, pos)
        if max_pos > 0:
            beats = Fraction(round(max_pos * 4 / div), 4)
            counts[beats] = counts.get(beats, 0) + 1
    return max(counts.items(), key=lambda kv: kv[1])[0] if counts else Fraction(4, 1)


def _parse_measure(measure: ET.Element, div: int):
    """解析一个小节为结构元素 + 按谱表归组的 _Item 列表。"""
    prints: list[ET.Element] = []
    init_attrs: list[ET.Element] = []
    mid_events: list[tuple[Fraction, ET.Element]] = []  # (orig_start, attributes|direction)
    barlines: list[ET.Element] = []
    by_staff: dict[str, list[_Item]] = {}
    pending_graces: dict[str, list[ET.Element]] = {}
    trailing_graces: dict[str, list[ET.Element]] = {}

    pos = 0
    seen_note = False
    last_item: dict[tuple[str, Fraction, Fraction], _Item] = {}

    for el in list(measure):
        if el.tag == "print":
            prints.append(el)
        elif el.tag == "barline":
            barlines.append(el)
        elif el.tag == "attributes":
            d = el.find("divisions")
            if d is not None and d.text:
                div = int(d.text)
            if not seen_note and pos == 0:
                init_attrs.append(el)
            else:
                mid_events.append((Fraction(pos, div), el))
        elif el.tag == "direction":
            mid_events.append((Fraction(pos, div), el))
        elif el.tag == "backup":
            pos -= int(_text(el, "duration", 0))
        elif el.tag == "forward":
            pos += int(_text(el, "duration", 0))
        elif el.tag == "note":
            seen_note = True
            st = _text(el, "staff", "1")
            vo = _text(el, "voice", "1" if st == "1" else "5")
            if el.find("grace") is not None:
                pending_graces.setdefault(st, []).append(el)
                continue
            dur_raw = int(_text(el, "duration", 0))
            is_chord = el.find("chord") is not None
            start_raw = pos - dur_raw if is_chord else pos
            if not is_chord:
                pos += dur_raw
            if dur_raw <= 0:
                continue
            start_f = Fraction(start_raw, div)
            dur_f = Fraction(dur_raw, div)
            is_rest = el.find("rest") is not None
            tm = el.find("time-modification")
            tup = None
            if tm is not None:
                a = _text(tm, "actual-notes")
                n = _text(tm, "normal-notes")
                if a and n:
                    try:
                        ai, ni = int(a), int(n)
                        if ai > 0 and ni > 0 and ai != ni:
                            tup = (ai, ni)
                    except ValueError:
                        pass

            key = (st, start_f, dur_f)
            if is_chord and key in last_item and not is_rest and not last_item[key].is_rest:
                last_item[key].notes.append(el)
            else:
                gr = pending_graces.pop(st, [])
                it = _Item(
                    staff=st, voice=vo,
                    orig_start=start_f, start=start_f, dur=dur_f,
                    is_rest=is_rest, tuplet=tup,
                    notes=[el], graces=gr,
                )
                by_staff.setdefault(st, []).append(it)
                last_item[key] = it

    # 留在小节末尾、后面没有实音的倚音（如长颤音收尾）
    for st, grs in pending_graces.items():
        if grs:
            trailing_graces[st] = grs

    return div, prints, init_attrs, mid_events, barlines, by_staff, trailing_graces


def _is_single_layer(items: list[_Item], nominal: Fraction) -> bool:
    """判断一个谱表是否是单一节奏流（含同拍同长和弦，但不含真正的多声部复调）。"""
    if not items:
        return True
    # 同一 orig_start 上出现多个不同时值的事件 → 真正多声部（如交叉谱表分解和弦）
    seen_starts: set[Fraction] = set()
    for it in items:
        if it.orig_start in seen_starts:
            return False
        seen_starts.add(it.orig_start)

    # 若存在重叠，再检查是不是“真正交错的多声部”（总和远大于拍号而原终点正好贴拍号）
    ordered = sorted(items, key=lambda x: x.orig_start)
    has_overlap = any(
        ordered[i + 1].orig_start < ordered[i].orig_start + ordered[i].dur
        for i in range(len(ordered) - 1)
    )
    if has_overlap:
        seq_sum = sum((it.dur for it in ordered), Fraction(0))
        orig_end = max(it.orig_start + it.dur for it in ordered)
        if seq_sum > nominal + Fraction(1, 4) and orig_end <= nominal + Fraction(1, 16):
            return False
    return True


def _repack_sequential(items: list[_Item]) -> bool:
    """按顺序从 0 开始首尾相接排布，并统一到本谱表主 voice。返回是否有变化。"""
    changed = False
    primary_voice = items[0].voice if items else "1"
    cur = Fraction(0)
    for it in items:
        if it.start != cur:
            it.start = cur
            changed = True
        if it.voice != primary_voice:
            it.voice = primary_voice
            for nel in it.notes:
                v_el = nel.find("voice")
                if v_el is not None:
                    v_el.text = primary_voice
            changed = True
        cur += it.dur
    return changed


def _drop_shadow_rest_voices(items: list[_Item], nominal: Fraction) -> bool:
    """去掉被另一谱表误投影过来的纯休止副声部。

    只在同时满足以下两条时删除，避免误删真正的空拍休止符（例如左手的第 2 拍休止
    因上游游标偏移落到了 V6）：
      1. 保留它会导致本谱表总时值超过小节拍号；
      2. 该纯休止声部的每个休止区间，都在本谱表其它实音声部的覆盖范围内。
    """
    by_voice: dict[str, list[_Item]] = {}
    for it in items:
        by_voice.setdefault(it.voice, []).append(it)
    if len(by_voice) <= 1:
        return False
    total_sum = sum((it.dur for it in items), Fraction(0))
    if total_sum <= nominal + Fraction(1, 16):
        return False
    note_spans = [(it.orig_start, it.orig_start + it.dur) for it in items if not it.is_rest]
    if not note_spans:
        return False

    def covered(a: Fraction, b: Fraction) -> bool:
        # 休止区间内有实音起点落入（且不是空洞）
        hits = sum(1 for s, e in note_spans if s < b and e > a)
        return hits >= 2

    drop_voices = [
        v for v, lst in by_voice.items()
        if all(it.is_rest for it in lst)
        and all(covered(it.orig_start, it.orig_start + it.dur) for it in lst)
    ]
    if not drop_voices:
        return False
    drop_set = set(drop_voices)
    items[:] = [it for it in items if it.voice not in drop_set]
    return True


def _fix_spurious_tuplets(items: list[_Item], nominal: Fraction) -> bool:
    """检测并还原被指法 '3' 误判出来的虚假三连音。"""
    tup_items = [it for it in items if it.tuplet is not None]
    if not tup_items:
        return False

    # 1. 按 voice 核对：单声部还原后正好等于小节拍号
    by_voice: dict[str, list[_Item]] = {}
    for it in items:
        by_voice.setdefault(it.voice, []).append(it)

    fixed_any = False
    for vo, v_items in by_voice.items():
        v_tups = [it for it in v_items if it.tuplet is not None]
        if not v_tups:
            continue
        cur_sum = sum((it.dur for it in v_items), Fraction(0))
        restored_sum = sum(
            (it.dur * Fraction(it.tuplet[0], it.tuplet[1]) if it.tuplet else it.dur
             for it in v_items),
            Fraction(0),
        )
        if abs(cur_sum - nominal) > Fraction(1, 8) and abs(restored_sum - nominal) <= Fraction(1, 16):
            for it in v_tups:
                a, n = it.tuplet
                it.dur = it.dur * Fraction(a, n)
                it.tuplet = None
                for nel in it.notes:
                    _strip_tuplet_xml(nel)
                    _update_note_type_and_dots(nel, it.dur)
            fixed_any = True

    if fixed_any:
        return True

    # 2. 跨 voice 拆分的三连音（如首音略长导致前几个三连音落进 V2，后几个在 V1）：
    #    看整谱表最早起拍到最晚终拍，若当前明显偏短而把所有三连音还原后正好凑满拍号，也还原。
    ordered = sorted(items, key=lambda x: x.orig_start)
    orig_end = max(it.orig_start + it.dur for it in ordered)
    if orig_end < nominal - Fraction(1, 4):
        tups_sorted = sorted(tup_items, key=lambda x: x.orig_start)
        first_tup_start = tups_sorted[0].orig_start
        restored_tup_total = sum(
            (it.dur * Fraction(it.tuplet[0], it.tuplet[1]) for it in tups_sorted),
            Fraction(0),
        )
        if abs(first_tup_start + restored_tup_total - nominal) <= Fraction(1, 16):
            cur = first_tup_start
            for it in tups_sorted:
                a, n = it.tuplet
                it.dur = it.dur * Fraction(a, n)
                it.tuplet = None
                it.start = cur
                cur += it.dur
                for nel in it.notes:
                    _strip_tuplet_xml(nel)
                    _update_note_type_and_dots(nel, it.dur)
            return True

    return False


def _fix_single_layer_staff(
    items: list[_Item],
    other_items: list[_Item],
    nominal: Fraction,
    is_first_measure: bool,
    all_short_pickup: bool,
) -> tuple[bool, list[str]]:
    """对单声部谱表执行脱节重排 + 符杠减半修复 + 多余短休止清理。"""
    if not items:
        return False, []

    notes_log: list[str] = []
    changed = False

    # 1. 虚假三连音还原
    if _fix_spurious_tuplets(items, nominal):
        changed = True
        notes_log.append("还原虚假三连音")

    items.sort(key=lambda x: x.orig_start)
    seq_sum = sum((it.dur for it in items), Fraction(0))
    orig_start = items[0].orig_start
    orig_end = max(it.orig_start + it.dur for it in items)

    # 2. 如果时值总和已经正好等于拍号，检查是否被另一只手拖偏了位置
    if seq_sum == nominal:
        if orig_start != 0 or orig_end != nominal or _repack_sequential(items):
            _repack_sequential(items)
            changed = True
            notes_log.append("重排至满拍")
        return changed, notes_log

    # 3. 偏短（0 < seq_sum < nominal）
    if Fraction(0) < seq_sum < nominal:
        if is_first_measure and all_short_pickup:
            return changed, notes_log

        deficit = nominal - seq_sum
        non_rests = [it for it in items if not it.is_rest]

        # 3a. 符杠多认一条（精确代数匹配）：所有最短实音（<=16分）翻倍正好补齐缺口
        if non_rests:
            d_min = min(it.dur for it in non_rests)
            if d_min <= Fraction(1, 4):
                short_notes = [it for it in non_rests if it.dur == d_min]
                if len(short_notes) * d_min == deficit:
                    for it in short_notes:
                        it.dur *= 2
                        for nel in it.notes:
                            _update_note_type_and_dots(nel, it.dur)
                    _repack_sequential(items)
                    changed = True
                    notes_log.append(f"{len(short_notes)}个{float(d_min):g}拍音翻倍补齐")
                    return changed, notes_log

        # 3b. 均匀音阶跑动首音少算一半（如 15 个 16 分 = 3.75 拍 → 首音应为 8 分 0.5 拍）
        if non_rests and len(items) >= 4:
            d_min = min(it.dur for it in non_rests)
            if deficit == d_min and d_min in (Fraction(1, 4), Fraction(1, 2)):
                same_cnt = sum(1 for it in items if it.dur == d_min)
                expected_uniform = int(nominal / d_min)
                # 另一只手在 1 - d_min（如 0.75）处有节拍锚点，或整小节恰好是 N-1 个同长音符
                other_shifted_beat2 = any(
                    o.orig_start == Fraction(1, 1) - d_min for o in other_items
                )
                if (same_cnt >= len(items) - 1 and not items[0].is_rest
                        and (other_shifted_beat2 or len(items) == expected_uniform - 1)):
                    items[0].dur *= 2
                    for nel in items[0].notes:
                        _update_note_type_and_dots(nel, items[0].dur)
                    _repack_sequential(items)
                    changed = True
                    notes_log.append(f"首音{float(d_min):g}→{float(items[0].dur):g}拍补齐")
                    return changed, notes_log

        # 3c. 虽仍偏短，但原本被另一只手挤出了小节边界（orig_end > nominal）
        if orig_end > nominal + Fraction(1, 16) and seq_sum <= nominal:
            if _repack_sequential(items):
                changed = True
                notes_log.append("修正跨手漂移")
        elif changed:
            _repack_sequential(items)
        return changed, notes_log

    # 4. 略微溢出（nominal < seq_sum <= nominal + 0.5）：检查是否多出/翻倍了一个短休止
    if nominal < seq_sum <= nominal + Fraction(1, 2):
        excess = seq_sum - nominal
        rests = [it for it in items if it.is_rest]
        # 优先看小节开头的休止，其次任意等长休止
        rests.sort(key=lambda r: (0 if r is items[0] else 1, r.orig_start))
        for r in rests:
            if r.dur == excess:
                items.remove(r)
                _repack_sequential(items)
                changed = True
                notes_log.append(f"删多余{float(excess):g}拍休止")
                return changed, notes_log
            if r.dur == 2 * excess:
                r.dur -= excess
                for nel in r.notes:
                    _update_note_type_and_dots(nel, r.dur)
                _repack_sequential(items)
                changed = True
                notes_log.append(f"休止{float(2*excess):g}→{float(r.dur):g}拍")
                return changed, notes_log

    # 5. 溢出且原本存在双手串行导致的空白/偏移（如 orig_start > 0 或 orig_end > seq_sum）
    if orig_end > seq_sum and orig_end > nominal + Fraction(1, 16):
        if _repack_sequential(items):
            changed = True
            notes_log.append("消除跨手串行偏移")

    return changed, notes_log


def _fix_multi_layer_staff(
    items: list[_Item],
    nominal: Fraction,
) -> tuple[bool, list[str]]:
    """对同谱表多声部（如交叉谱表琶音 M18/M19）执行虚假三连音还原与主声部符杠修复。"""
    if not items:
        return False, []

    notes_log: list[str] = []
    changed = False

    if _fix_spurious_tuplets(items, nominal):
        changed = True
        notes_log.append("多声部还原虚假三连音")

    by_voice: dict[str, list[_Item]] = {}
    for it in items:
        by_voice.setdefault(it.voice, []).append(it)
    for v_list in by_voice.values():
        v_list.sort(key=lambda x: x.orig_start)

    # 选事件数最多的声部为主节奏骨架
    primary_v = max(by_voice, key=lambda v: len(by_voice[v]))
    primary = by_voice[primary_v]

    # 若主声部发生过三连音还原，需按原起点→新起点同步映射其它声部
    orig_max_end = max(it.orig_start + it.dur for it in items)
    primary_sum = sum((it.dur for it in primary), Fraction(0))

    did_double = False
    if not changed and primary_sum < nominal - Fraction(1, 16) and orig_max_end < nominal - Fraction(1, 16):
        deficit = nominal - primary_sum
        non_rests = [it for it in primary if not it.is_rest]
        if non_rests:
            d_min = min(it.dur for it in non_rests)
            if d_min <= Fraction(1, 4):
                short_notes = [it for it in non_rests if it.dur == d_min]
                if len(short_notes) * d_min == deficit:
                    for it in short_notes:
                        it.dur *= 2
                        for nel in it.notes:
                            _update_note_type_and_dots(nel, it.dur)
                    did_double = True
                    changed = True
                    notes_log.append(f"多声部{len(short_notes)}个{float(d_min):g}拍音翻倍补齐")

    if changed or did_double:
        # 用主声部的原起点→新起点构造单调时间映射，保持副声部与主声部的精确对齐
        anchors: list[tuple[Fraction, Fraction]] = []
        cur = Fraction(0)
        for it in primary:
            anchors.append((it.orig_start, cur))
            it.start = cur
            cur += it.dur
        anchors.append((max(primary[-1].orig_start + primary[-1].dur, orig_max_end), cur))

        def warp(t: Fraction) -> Fraction:
            for old_t, new_t in anchors:
                if t == old_t:
                    return new_t
            # 线性插值到最近锚点区间
            for i in range(len(anchors) - 1):
                o0, n0 = anchors[i]
                o1, n1 = anchors[i + 1]
                if o0 <= t <= o1 and o1 > o0:
                    return n0 + (t - o0) * (n1 - n0) / (o1 - o0)
            return t

        for v, v_list in by_voice.items():
            if v == primary_v:
                continue
            for it in v_list:
                it.start = warp(it.orig_start)

    return changed, notes_log


def _rewrite_measure(
    measure: ET.Element,
    div: int,
    prints: list[ET.Element],
    init_attrs: list[ET.Element],
    mid_events: list[tuple[Fraction, ET.Element]],
    barlines: list[ET.Element],
    by_staff: dict[str, list[_Item]],
    trailing_graces: dict[str, list[ET.Element]],
) -> None:
    """把修复后的各谱表事件按合法 MusicXML 顺序写回 <measure>。"""
    for ch in list(measure):
        measure.remove(ch)

    for el in prints:
        measure.append(el)
    for el in init_attrs:
        measure.append(el)

    # 把 mid_events 归类：tempo/dynamics 放进第一谱表相应时间点，clef 放到对应谱表
    staff_mid: dict[str, list[tuple[Fraction, ET.Element]]] = {}
    for t_orig, el in mid_events:
        if el.tag == "attributes":
            clef = el.find("clef")
            st = clef.get("number") if clef is not None and clef.get("number") else "1"
            staff_mid.setdefault(st, []).append((t_orig, el))
        else:
            staff_mid.setdefault("1", []).append((t_orig, el))

    cursor = 0  # 当前 divisions 位置
    staves = sorted(by_staff.keys(), key=lambda s: int(s) if s.isdigit() else 99)

    for st in staves:
        items = by_staff[st]
        if not items:
            continue
        # 按 voice 拆层（若同一 voice 有重叠再拆子层）
        layers: dict[str, list[_Item]] = {}
        for it in items:
            layers.setdefault(it.voice, []).append(it)
        ordered_voices = sorted(layers.keys(), key=lambda v: int(v) if v.isdigit() else 99)

        pending_mid = sorted(staff_mid.get(st, []), key=lambda x: x[0])

        for vi, vo in enumerate(ordered_voices):
            v_items = sorted(layers[vo], key=lambda x: x.start)
            if cursor > 0:
                bk = ET.Element("backup")
                ET.SubElement(bk, "duration").text = str(cursor)
                measure.append(bk)
                cursor = 0

            for it in v_items:
                target = int(round(it.start * div))
                # 在到达该音之前插入对应时间点的 mid_events（仅在主层插入一次）
                if vi == 0 and pending_mid:
                    still = []
                    for tm, mel in pending_mid:
                        if int(round(tm * div)) <= target:
                            measure.append(mel)
                        else:
                            still.append((tm, mel))
                    pending_mid = still

                if target > cursor:
                    fw = ET.Element("forward")
                    ET.SubElement(fw, "duration").text = str(target - cursor)
                    measure.append(fw)
                    cursor = target
                elif target < cursor:
                    bk = ET.Element("backup")
                    ET.SubElement(bk, "duration").text = str(cursor - target)
                    measure.append(bk)
                    cursor = target

                for g in it.graces:
                    measure.append(g)

                dur_ticks = max(1, int(round(it.dur * div)))
                for ni, nel in enumerate(it.notes):
                    d_el = nel.find("duration")
                    if d_el is not None:
                        d_el.text = str(dur_ticks)
                    has_chord = nel.find("chord") is not None
                    if ni == 0 and has_chord:
                        nel.remove(nel.find("chord"))
                    elif ni > 0 and not has_chord:
                        nel.insert(0, ET.Element("chord"))
                    measure.append(nel)
                cursor += dur_ticks

            if vi == 0 and pending_mid:
                for _, mel in pending_mid:
                    measure.append(mel)
                pending_mid = []

            if vi == 0 and st in trailing_graces:
                for g in trailing_graces[st]:
                    measure.append(g)

    for el in barlines:
        measure.append(el)


def _scale_part_divisions(part: ET.Element, old_div: int, new_div: int) -> None:
    """当某小节修复后需要更精细的 divisions 时，统一放大全声部 divisions。"""
    if new_div == old_div:
        return
    ratio = new_div // old_div
    for m in part.findall("measure"):
        for d in m.findall("attributes/divisions"):
            if d.text and int(d.text) == old_div:
                d.text = str(new_div)
        for tag in ("duration",):
            for el in m.iter(tag):
                if el.text:
                    try:
                        el.text = str(int(el.text) * ratio)
                    except ValueError:
                        pass


def fix_rhythm(path: str, verbose: bool = True) -> list[str]:
    """就地修复 OMR MusicXML 中的节奏与小节对齐问题，返回修改日志。"""
    tree = ET.parse(path)
    root = tree.getroot()
    changes: list[str] = []

    for part in root.findall(".//part"):
        measures = part.findall("measure")
        if not measures:
            continue

        nominal = _guess_nominal(part)
        div = 1
        first_div_el = part.find(".//attributes/divisions")
        if first_div_el is not None and first_div_el.text:
            div = int(first_div_el.text)

        # 第一遍：分析并计算哪些小节需要重写，以及所需最小 divisions
        plan = []
        needed_div = div
        cur_div = div
        cur_nominal = nominal

        for mi, m in enumerate(measures):
            t_el = m.find("attributes/time")
            if t_el is not None:
                b, bt = _text(t_el, "beats"), _text(t_el, "beat-type")
                if b and bt:
                    try:
                        cur_nominal = Fraction(int(b) * 4, int(bt))
                    except (ValueError, ZeroDivisionError):
                        pass

            cur_div, prints, init_attrs, mid_events, barlines, by_staff, trailing_graces = (
                _parse_measure(m, cur_div)
            )
            if not by_staff:
                continue

            # 判断第 1 小节是不是真正的弱起小节（所有谱表都明显不足 5/8 小节）
            all_short_pickup = False
            if mi == 0:
                sums = [sum((it.dur for it in lst), Fraction(0)) for lst in by_staff.values() if lst]
                if sums and max(sums) <= cur_nominal * Fraction(5, 8):
                    all_short_pickup = True

            m_changed = False
            m_logs: list[str] = []
            staves = sorted(by_staff.keys())
            for st in staves:
                items = by_staff[st]
                other = [it for k, lst in by_staff.items() if k != st for it in lst]
                dropped = _drop_shadow_rest_voices(items, cur_nominal)
                if _is_single_layer(items, cur_nominal):
                    ch, lg = _fix_single_layer_staff(
                        items, other, cur_nominal, mi == 0, all_short_pickup
                    )
                else:
                    ch, lg = _fix_multi_layer_staff(items, cur_nominal)
                if dropped:
                    ch = True
                    lg = ["去多余伴随休止"] + lg
                if ch:
                    m_changed = True
                    m_logs.extend(f"S{st}:{x}" for x in lg)

            if m_changed:
                for lst in by_staff.values():
                    for it in lst:
                        needed_div = _lcm(needed_div, it.start.denominator)
                        needed_div = _lcm(needed_div, it.dur.denominator)
                plan.append((mi, m, prints, init_attrs, mid_events, barlines,
                             by_staff, trailing_graces, m_logs))

        if not plan:
            continue

        # 如需要更细的 divisions（例如补齐了 1/8 拍或三连音），先整体放大
        if needed_div != div and needed_div % div == 0:
            _scale_part_divisions(part, div, needed_div)
            div = needed_div

        rewritten = {p[0] for p in plan}
        for (mi, m, prints, init_attrs, mid_events, barlines,
             by_staff, trailing_graces, m_logs) in plan:
            _rewrite_measure(
                m, div, prints, init_attrs, mid_events, barlines, by_staff, trailing_graces
            )
            changes.append(f"第 {mi + 1} 小节节奏修复（{'，'.join(m_logs)}）")

    if changes:
        tree.write(path, encoding="utf-8", xml_declaration=True)
        if verbose:
            for c in changes:
                print(f"      节奏：{c}")
    return changes
