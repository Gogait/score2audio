"""简谱文本解析器

语法（贴近手写简谱，够用即可）：

  @title  小星星
  @tempo  96         # 每分钟四分音符数
  @meter  4/4
  @key    C          # 1 = C
  @octave 5          # 1 所在的八度（5 = 中央 C 上面那一组）
  @voice  RH         # 声部，可多个（RH/LH 各自从第 0 拍开始，最后合并）

  音符： 1 2 3 4 5 6 7 0
    - 升降：   #4   b7
    - 八度点： 1' 高八度  1'' 高两八度  1, 低八度  1,, 低两八度
    - 时值：   默认一拍
               1_  八分   1__ 十六分   1___ 三十二分
               1.  附点（1.5 拍）
               1-  延长一拍（共两拍）  1-- 共三拍
    - 和弦：   [1 3 5]  同时发声；时值写在括号外 [1 3 5]-  [1 3 5]_
    - 连音：   1~1  两个同音高的音合并

  | 是小节线，只做计拍校验，不影响时值。整行以 # 开头视为注释。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SEMITONES = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7, 6: 9, 7: 11}
KEY_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11,
          "bB": 10, "bE": 3, "bA": 8, "bD": 1, "bG": 6}

NOTE_RE = re.compile(
    r"^(?P<acc>[#b]?)(?P<deg>[0-7])(?P<oct>[',]*)(?P<dur>[-_]*)(?P<dot>\.?)$")
CHORD_RE = re.compile(r"^\[([^\]]*)\]([-_]*)(\.?)$")
TOKEN_RE = re.compile(r"\[[^\]]*\][-_\.]*|\||\S+")


@dataclass
class Note:
    start: float
    dur: float
    pitches: list[int]
    voice: str = "RH"


@dataclass
class Score:
    title: str = "untitled"
    tempo: int = 100
    meter: tuple[int, int] = (4, 4)
    key: str = "C"
    octave: int = 5
    notes: list[Note] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _dur_value(marks: str, dotted: bool) -> float:
    if marks.startswith("-"):
        base = 1.0 + len(marks)
    elif marks.startswith("_"):
        base = 1.0 / (2 ** len(marks))
    else:
        base = 1.0
    return base * (1.5 if dotted else 1.0)


def _midi_of(degree: int, acc: str, octmarks: str, key: str, octave: int) -> int:
    tonic = KEY_PC.get(key, 0)
    note = 12 * (octave + 1) + tonic + SEMITONES[degree]
    note += 12 * (octmarks.count("'") - octmarks.count(","))
    if acc == "#":
        note += 1
    elif acc == "b":
        note -= 1
    return note


def parse(text: str) -> Score:
    sc = Score()
    voice = "RH"
    beat = 0.0
    last: dict[str, Note] = {}

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue

        if line.startswith("@"):
            k, _, v = line[1:].partition(" ")
            k, v = k.strip().lower(), v.strip()
            if k == "title":
                sc.title = v
            elif k == "tempo":
                sc.tempo = int(float(v))
            elif k == "meter":
                a, b = v.split("/")
                sc.meter = (int(a), int(b))
            elif k == "key":
                sc.key = v
            elif k == "octave":
                sc.octave = int(v)
            elif k == "voice":
                voice = v or "RH"
                beat = 0.0
                last.pop(voice, None)
            continue

        line = line.split("//", 1)[0]
        bar_len = sc.meter[0] * 4 / sc.meter[1]

        for tok in TOKEN_RE.findall(line):
            if tok == "|":
                if beat > 0 and abs(beat / bar_len - round(beat / bar_len)) > 1e-6:
                    sc.warnings.append(
                        f"[{voice}] 第 {beat:.2f} 拍处小节时值不成整（拍号 {sc.meter[0]}/{sc.meter[1]}）")
                continue

            tie = tok.endswith("~")
            if tie:
                tok = tok[:-1]

            pitches: list[int] = []
            if tok.startswith("["):
                m = CHORD_RE.match(tok)
                if not m:
                    sc.warnings.append(f"无法解析和弦：{tok}")
                    continue
                inner, marks, dot = m.groups()
                dur = _dur_value(marks, bool(dot))
                for part in inner.split():
                    mm = NOTE_RE.match(part)
                    if not mm:
                        sc.warnings.append(f"和弦内无法解析：{part}")
                        continue
                    if mm.group("deg") == "0":
                        continue
                    pitches.append(_midi_of(int(mm.group("deg")), mm.group("acc"),
                                             mm.group("oct"), sc.key, sc.octave))
                pitches = sorted(set(pitches))
            else:
                m = NOTE_RE.match(tok)
                if not m:
                    sc.warnings.append(f"无法解析记号：{tok}")
                    continue
                dur = _dur_value(m.group("dur"), bool(m.group("dot")))
                if m.group("deg") != "0":
                    pitches = [_midi_of(int(m.group("deg")), m.group("acc"),
                                        m.group("oct"), sc.key, sc.octave)]

            prev = last.get(voice)
            if tie and prev is not None and prev.pitches == pitches:
                prev.dur += dur          # 连音线：并进上一个音
            else:
                n = Note(beat, dur, pitches, voice)
                sc.notes.append(n)
                last[voice] = n
            beat += dur

    return sc
