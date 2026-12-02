"""时间轴修补：把识谱漏音造成的"静默缝隙"补上延音。

识谱（homr 这类模型）经常把一个小节的内容在离小节线还有半拍、一拍的时候
就写完了，听感上就是"走到这里突然卡一下"。谱面上这种空白绝大多数不是休止符，
而是漏掉的音；直接留白很难听，补延音至少让乐句连起来，听不出断口。

只处理"全场完全无声"的短缝（默认 0.18~1.6 拍）：
  - 更短的多半是正常的换音瞬间，补了反而糊；
  - 更长的多半是真的休止，补了会拖泥带水。
"""

from __future__ import annotations

import bisect

EPS = 1e-6

DEFAULT_MIN_GAP = 0.18     # 短于这个不补（正常换音）
DEFAULT_MAX_GAP = 1.6      # 长于这个不补（大概率是真休止）
DEFAULT_HOLD = 0.05        # 补到离下一个音这么近就停，留一口"换气"
MIN_EXTEND_DUR = 0.18      # 只延长这么长以上的音，免得把装饰音拉成主音


def coverage_gaps(items) -> list[tuple[float, float]]:
    """返回所有"全场无声"的区间 [(起, 止), ...]。items 需有 .start / .dur。"""
    span = sorted((it.start, it.start + it.dur) for it in items if it.dur > 0)
    if not span:
        return []
    gaps: list[tuple[float, float]] = []
    end = span[0][1]
    for s, e in span[1:]:
        if s > end + EPS:
            gaps.append((end, s))
        if e > end:
            end = e
    return gaps


def fill_silences(items, max_gap: float = DEFAULT_MAX_GAP,
                  min_gap: float = DEFAULT_MIN_GAP,
                  hold: float = DEFAULT_HOLD,
                  verbose: bool = True) -> list[str]:
    """把短静默缝隙用前一个音的延音填掉，就地修改 items，返回做了什么。

    items 里的元素只要有 .start 和 .dur 两个可写属性即可
    （musicxml_io.XNote 和 midi_io.Event 都满足）。
    """
    filled: list[str] = []
    for a, b in coverage_gaps(items):
        length = b - a
        if length < min_gap or length > max_gap:
            continue
        # 缝隙开始那一刻"还在响"的音：结束时间正好贴着 a
        ending = [it for it in items if abs(it.start + it.dur - a) <= 1e-3]
        holders = [it for it in ending if it.dur >= MIN_EXTEND_DUR]
        if not holders:
            # 只有装饰音停在缝隙边上：宁可把它撑住，也别留一大段空白
            holders = ending
        if not holders:
            continue
        add = length - hold
        if add <= 0:
            continue
        for it in holders:
            it.dur += add
        filled.append(f"{a:.2f}→{b:.2f} 拍补了 {add:.2f} 拍（{len(holders)} 个音）")
    if verbose and filled:
        print(f"[timing] 补静默缝隙 {len(filled)} 处", flush=True)
    return filled


def tighten_gaps(items, max_gap: float = DEFAULT_MAX_GAP,
                 min_gap: float = DEFAULT_MIN_GAP,
                 hold: float = 0.0,
                 verbose: bool = True) -> list[str]:
    """把静默缝隙整段删掉：不动任何音符的时值，只把后面的音整体提前。

    比 fill_silences 温和得多——音符的时值、力度、彼此的相对节奏全都不变，
    只是"死掉的那段空白"没有了，下一句直接接上来。
    听感上等于把一句中间的换气掐掉，而不是把一个十六分音硬拉成长音。
    """
    gaps = [(a, b) for a, b in coverage_gaps(items)
            if min_gap <= b - a <= max_gap]
    if not gaps or not items:
        return []

    anchors = [a for a, _ in gaps]
    cum: list[float] = []
    total = 0.0
    for a, b in gaps:
        total += (b - a) - hold
        cum.append(total)

    for it in items:
        # 有多少段缝隙完全在这个音之前
        k = bisect.bisect_left(anchors, it.start - 1e-9)
        if k:
            it.start -= cum[k - 1]

    done = [f"{a:.2f}→{b:.2f} 拍（删掉 {b - a - hold:.2f} 拍）" for a, b in gaps]
    if verbose:
        print(f"[timing] 收紧静默缝隙 {len(done)} 处，总共提前 {total:.2f} 拍", flush=True)
    return done
