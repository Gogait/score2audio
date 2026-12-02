"""识谱音高与八度纠正（只对 OMR 结果用）

包含三类保守、可解释的通用修复：
  1. 逐音 / 局部八度跳变校正（Viterbi 动态规划）：
     homr (TrOMR) 在高音谱表上方加线（E6~B6）附近经常发生局部 "+12 半音" 误判——
     往往只影响同一小节里的部分音（例如莫扎特第 3 小节把 A5 G5 读成 A6 G6 但 C6 是对的，
     第 14/16 小节 D6 是对的但后面的 B5 G5 A5 被读成了 B6 G6 A6）。
     老版按"整小节中位数"整体下移，会把原本正确的 C6/D6 也一起拉低八度，且抓不到
     孤立的单音跳变。改为 Viterbi 结合"超高音区先验 + 旋律音程连续性"，逐音求最优
     八度状态 {0, -12}，既修掉成片/单音虚高，又保住真正的高音（如 C6/D6/F6）。
  2. 单声部伴奏里的极不协和幽灵重音清理：
     谱号切换或指法贴近符头时，模型偶发在全单音分解和弦里多出一个相差大七度/小二度的
     幽灵和弦音（如第 1 小节左手 C4+B4 与右手 C5 撞出小二度）。只在 6 音以上的纯单音
     伴奏流里、且仅有一处小二度/大七度双音时剔除离群音。
  3. 左手谱号错位检查与自然音阶移位（默认仅报警，--fix-register 启用）：
     把高音谱号误读按真正的 12 级自然音阶下移（E4→G2、F4→A2），修正以前用 -21//12=-2
     误移两个八度（-24 半音）的 bug。
"""

from __future__ import annotations

import statistics
from xml.etree import ElementTree as ET

STEP_SEMI = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
DIATONIC = ("C", "D", "E", "F", "G", "A", "B")

# ---------------------------------------------------------------- 工具函数

def _pitch_of(note) -> int | None:
    p = note.find("pitch")
    if p is None:
        return None
    step = p.findtext("step") or "C"
    octave = int(p.findtext("octave") or 4)
    alter = int(float(p.findtext("alter") or 0))
    return 12 * (octave + 1) + STEP_SEMI.get(step, 0) + alter


def _pitch_name(note) -> str:
    p = note.find("pitch")
    if p is None:
        return "?"
    step = p.findtext("step") or "C"
    octave = p.findtext("octave") or "4"
    alter = int(float(p.findtext("alter") or 0))
    acc = "#" if alter == 1 else ("b" if alter == -1 else "")
    return f"{step}{acc}{octave}"


def _shift_octave(note, delta_oct: int) -> None:
    """只改 <octave>，保证音名与临时升降号完全不变。"""
    p = note.find("pitch")
    if p is None:
        return
    o = p.find("octave")
    if o is not None and o.text:
        o.text = str(int(o.text) + delta_oct)


def _shift_diatonic(note, delta_steps: int) -> None:
    """按自然音阶步数移位（高音谱号→低音谱号为 -12 级：E4→G2, F4→A2, G4→B2）。"""
    p = note.find("pitch")
    if p is None:
        return
    s_el = p.find("step")
    o_el = p.find("octave")
    if s_el is None or o_el is None or not s_el.text or not o_el.text:
        return
    try:
        idx = DIATONIC.index(s_el.text) + 7 * int(o_el.text) + delta_steps
    except ValueError:
        return
    new_oct, new_step_i = divmod(idx, 7)
    s_el.text = DIATONIC[new_step_i]
    o_el.text = str(new_oct)


def _staff_of(note, default: str) -> str:
    s = note.find("staff")
    return s.text if s is not None and s.text else default


# ---------------------------------------------------------------- 谱号错位
# 高音谱号（G2，一线 E4）与低音谱号（F4，一线 G2）在五线谱上相差 12 个自然音级
# （约 20~21 个半音）。
CLEF_SHIFT = 21
CLEF_DIATONIC_SHIFT = 12
MIN_HAND_GAP = 12
TARGET_GAP = 13


def fix_staff_register(path: str, apply: bool = False, verbose: bool = True) -> list[str]:
    """找出"左手被读成高音谱号"的小节。默认只报告不改，确认要改传 apply=True。"""
    tree = ET.parse(path)
    root = tree.getroot()
    changes: list[str] = []

    for part in root.findall(".//part"):
        for mi, measure in enumerate(part.findall("measure"), start=1):
            by_staff: dict[str, list[int]] = {}
            for n in measure.findall("note"):
                p = _pitch_of(n)
                if p is None:
                    continue
                by_staff.setdefault(_staff_of(n, "1"), []).append(p)
            if len(by_staff) < 2:
                continue
            upper, lower = by_staff.get("1"), by_staff.get("2")
            if not upper or not lower or len(lower) < 2:
                continue
            up_med = statistics.median(upper)
            low_med = statistics.median(lower)
            if up_med - low_med >= MIN_HAND_GAP:
                continue
            if up_med - (low_med - CLEF_SHIFT) < TARGET_GAP:
                continue
            if apply:
                for n in measure.findall("note"):
                    if _pitch_of(n) is None or _staff_of(n, "1") != "2":
                        continue
                    _shift_diatonic(n, -CLEF_DIATONIC_SHIFT)
            changes.append(
                f"第 {mi} 小节左手按低音谱号下移"
                f"（原音区 {int(low_med)} 与右手 {int(up_med)} 挤在一起，多半是把低音谱号读成了高音谱号）"
            )

    if changes and apply:
        tree.write(path, encoding="utf-8", xml_declaration=True)
        if verbose:
            for c in changes:
                print(f"      校正：{c}")
    return changes


# ---------------------------------------------------------------- Viterbi 逐音八度纠正

def _viterbi_octave_shifts(
    events: list[tuple[int, float, int]],
    global_med: float,
) -> list[int]:
    """对单谱表旋律序列求最优八度偏移（0 或 -1）。

    events: [(measure_idx, abs_beat, representative_pitch), ...]
    安全约束：
      - 原始音高 >= max(88, global_med + 10)（E6 及以上）才主动开放 -1 状态；
      - 84~87（C6~D#6）只在**同一小节内存在 >= 88 的超高音**时才开放 -1 状态
        （防止正常的高音 C6/D6 在跨谱表琶音或大跳里被误降，同时能连贯修掉整小节
        被抬高到 6 八度的乐句，如 G6 E6 C6 D6 → G5 E5 C5 D5）。
    """
    n = len(events)
    if n == 0:
        return []

    cand_high = max(88, int(round(global_med)) + 10)
    cand_mid = max(84, int(round(global_med)) + 8)
    reg_limit = max(87.0, global_med + 11.0)

    # 哪些小节内出现了 >= cand_high（E6+）的音
    high_measures = {mi for mi, _b, p in events if p >= cand_high}

    def allowed_states(mi: int, pitch: int) -> tuple[int, ...]:
        if pitch >= cand_high:
            return (0, -1)
        if pitch >= cand_mid and mi in high_measures:
            return (0, -1)
        return (0,)

    def emit_cost(pitch: int, st: int) -> float:
        q = pitch + 12 * st
        reg = 1.5 * max(0.0, q - reg_limit)
        if st == 0:
            return reg
        base = 2.0 if pitch >= 88 else 3.0
        return base + reg

    def trans_cost(p_prev: int, s_prev: int, p_cur: int, s_cur: int, gap_beats: float) -> float:
        q0 = p_prev + 12 * s_prev
        q1 = p_cur + 12 * s_cur
        dist = abs(q1 - q0)
        leap = dist + 1.5 * max(0.0, dist - 7.0)
        if gap_beats >= 3.0:
            leap = 0.0       # 隔了一小节以上的大休止属于新乐句，不做跨句旋律牵引
        elif gap_beats > 1.5:
            leap *= 0.35
        switch = 1.5 if (s_cur != s_prev and gap_beats < 3.0) else 0.0
        return leap + switch

    dp: list[dict[int, float]] = []
    back: list[dict[int, int]] = []

    mi0, _b0, p0 = events[0]
    dp.append({s: emit_cost(p0, s) for s in allowed_states(mi0, p0)})
    back.append({})

    for i in range(1, n):
        p_prev = events[i - 1][2]
        mi_cur, _b_cur, p_cur = events[i]
        gap = max(0.0, events[i][1] - events[i - 1][1])
        cur_dp: dict[int, float] = {}
        cur_bk: dict[int, int] = {}
        for s_cur in allowed_states(mi_cur, p_cur):
            em = emit_cost(p_cur, s_cur)
            best_val = float("inf")
            best_prev = 0
            for s_prev, prev_val in dp[i - 1].items():
                val = prev_val + trans_cost(p_prev, s_prev, p_cur, s_cur, gap) + em
                if val < best_val:
                    best_val = val
                    best_prev = s_prev
            cur_dp[s_cur] = best_val
            cur_bk[s_cur] = best_prev
        dp.append(cur_dp)
        back.append(cur_bk)

    best_last = min(dp[-1], key=dp[-1].get)
    states = [0] * n
    states[-1] = best_last
    for i in range(n - 1, 0, -1):
        states[i - 1] = back[i][states[i]]
    return states


def _collect_staff_events(part) -> dict[str, list[tuple[int, float, list[ET.Element], list[int]]]]:
    """按谱表收集按时间排序的音符事件（同拍和弦打包为一个事件）。"""
    per_staff: dict[str, list[tuple[int, float, list[ET.Element], list[int]]]] = {}
    div = 1.0
    m_start = 0.0

    for mi, measure in enumerate(part.findall("measure")):
        d_el = measure.find("attributes/divisions")
        if d_el is not None and d_el.text:
            div = float(d_el.text)
        pos = 0.0
        max_pos = 0.0
        # 本小节内按 (staff, tick) 归组，保持出现顺序
        groups: dict[tuple[str, int], tuple[list[ET.Element], list[int]]] = {}
        order: list[tuple[str, int]] = []

        for el in measure:
            if el.tag == "backup":
                pos -= float(el.findtext("duration") or 0)
            elif el.tag == "forward":
                pos += float(el.findtext("duration") or 0)
                max_pos = max(max_pos, pos)
            elif el.tag == "note":
                is_grace = el.find("grace") is not None
                dur = 0.0 if is_grace else float(el.findtext("duration") or 0)
                is_chord = el.find("chord") is not None
                start = pos - dur if is_chord else pos
                if not is_chord and not is_grace:
                    pos += dur
                    max_pos = max(max_pos, pos)
                pitch = _pitch_of(el)
                if pitch is None:
                    continue
                st = _staff_of(el, "1")
                # 倚音给独立负偏移键，不与主音混在同一和弦里，但紧挨着主音参与旋律连续性
                tick_key = int(round(start * 100)) - (1 if is_grace else 0)
                key = (st, tick_key)
                if key not in groups:
                    groups[key] = ([], [])
                    order.append(key)
                groups[key][0].append(el)
                groups[key][1].append(pitch)

        for st, tick_key in sorted(order, key=lambda k: (k[0], k[1])):
            els, pitches = groups[(st, tick_key)]
            abs_beat = m_start + (tick_key / 100.0) / div
            per_staff.setdefault(st, []).append((mi, abs_beat, els, pitches))

        m_start += max(max_pos / div, 4.0) if max_pos > 0 else 4.0

    return per_staff


def fix_octaves(path: str, verbose: bool = True) -> list[str]:
    """就地改写 MusicXML，逐音修复超高八度误判。返回每条改动的说明。"""
    tree = ET.parse(path)
    root = tree.getroot()
    changes: list[str] = []

    for part in root.findall(".//part"):
        per_staff = _collect_staff_events(part)
        for st, evs in per_staff.items():
            all_pitches = [p for _, _, _, ps in evs for p in ps]
            if len(all_pitches) < 20:
                continue
            global_med = statistics.median(all_pitches)
            # 只对正常处于中高音区的谱表做虚高八度修正（防止极高音独奏谱误伤）
            if global_med > 80:
                continue

            # 用和弦最高音作为代表音高跑 Viterbi
            seq = [(mi, beat, max(ps)) for mi, beat, _, ps in evs]
            shifts = _viterbi_octave_shifts(seq, global_med)

            by_measure: dict[int, list[str]] = {}
            for (mi, _beat, els, _ps), sh in zip(evs, shifts):
                if sh == 0:
                    continue
                for nel in els:
                    p = _pitch_of(nel)
                    # 和弦里只下移真正偏高的音（>=80），避免拉低同拍正常的低声部
                    if p is not None and p >= 80:
                        before = _pitch_name(nel)
                        _shift_octave(nel, sh)
                        after = _pitch_name(nel)
                        by_measure.setdefault(mi, []).append(f"{before}→{after}")

            for mi in sorted(by_measure):
                moved = by_measure[mi]
                sample = " ".join(moved[:6]) + (" …" if len(moved) > 6 else "")
                changes.append(
                    f"谱表 {st} 第 {mi + 1} 小节下调 {len(moved)} 个虚高八度音（{sample}）"
                )

    if changes:
        tree.write(path, encoding="utf-8", xml_declaration=True)
        if verbose:
            for c in changes:
                print(f"      校正：{c}")
    return changes


# ---------------------------------------------------------------- 幽灵重音清理

def fix_ghost_notes(path: str, verbose: bool = True) -> list[str]:
    """剔除单音伴奏流里因谱号/指法粘连产生的极不协和（小二度/大七度）孤立幽灵重音。"""
    tree = ET.parse(path)
    root = tree.getroot()
    changes: list[str] = []

    for part in root.findall(".//part"):
        div = 1.0
        for mi, measure in enumerate(part.findall("measure"), start=1):
            d_el = measure.find("attributes/divisions")
            if d_el is not None and d_el.text:
                div = float(d_el.text)
            pos = 0.0
            # 按 (staff, start_tick) 收集本小节所有实音
            onsets: dict[tuple[str, int], list[tuple[ET.Element, int, float]]] = {}
            for el in measure:
                if el.tag == "backup":
                    pos -= float(el.findtext("duration") or 0)
                elif el.tag == "forward":
                    pos += float(el.findtext("duration") or 0)
                elif el.tag == "note":
                    if el.find("grace") is not None:
                        continue
                    dur = float(el.findtext("duration") or 0)
                    is_chord = el.find("chord") is not None
                    start = pos - dur if is_chord else pos
                    if not is_chord:
                        pos += dur
                    p = _pitch_of(el)
                    if p is None:
                        continue
                    st = _staff_of(el, "1")
                    tick = int(round(start))
                    onsets.setdefault((st, tick), []).append((el, p, dur / div))

            for st in ("1", "2"):
                st_items = [(t, ns) for (s, t), ns in onsets.items() if s == st]
                if len(st_items) < 6:
                    continue
                # 必须是快速单音织体（所有时值 <= 0.5 拍，且全小节仅有一处 2 音和弦）
                if any(d > 0.5 + 1e-6 for _, ns in st_items for _, _, d in ns):
                    continue
                chords = [(t, ns) for t, ns in st_items if len(ns) == 2]
                if len(chords) != 1 or any(len(ns) > 2 for _, ns in st_items):
                    continue

                ct, pair = chords[0]
                (el0, p0, _), (el1, p1, _) = pair
                interval = abs(p1 - p0) % 12
                if interval not in (1, 11):
                    continue  # 只删小二度 / 大七度的明显幽灵撞音

                # 用本小节其余音高出现频次 + 音区距离 + 与另一谱表的半音冲突来判别哪一个是幽灵音
                other_pitches = [p for t, ns in st_items if t != ct for _, p, _ in ns]
                if not other_pitches:
                    continue
                med = statistics.median(other_pitches)
                other_st = "2" if st == "1" else "1"
                cross_pitches = [p for _, p, _ in onsets.get((other_st, ct), [])]

                def ghost_score(p: int) -> tuple[int, int, float]:
                    # 分数越高越像幽灵音：未在同小节复现 > 与另一只手撞小二度 > 离本声部中位数更远
                    not_seen = 0 if p in other_pitches else 1
                    clash = 1 if any(abs(p - cp) % 12 in (1, 11) for cp in cross_pitches) else 0
                    return (not_seen, clash, abs(p - med))

                s0, s1 = ghost_score(p0), ghost_score(p1)
                if s0 == s1:
                    continue
                drop_el, keep_el = (el0, el1) if s0 > s1 else (el1, el0)
                drop_name = _pitch_name(drop_el)
                keep_name = _pitch_name(keep_el)

                # 如果删掉的是主音而保留的是 <chord/>，要把 <chord/> 标去掉以免破坏前一个音
                if drop_el.find("chord") is None and keep_el.find("chord") is not None:
                    keep_el.remove(keep_el.find("chord"))
                measure.remove(drop_el)
                changes.append(
                    f"谱表 {st} 第 {mi} 小节剔除幽灵撞音 {drop_name}（保留 {keep_name}）"
                )

    if changes:
        tree.write(path, encoding="utf-8", xml_declaration=True)
        if verbose:
            for c in changes:
                print(f"      校正：{c}")
    return changes
