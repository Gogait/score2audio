"""谱面附加标记识别：力度记号（p/mf/f…）与速度标记（Allegro / ♩=75）

homr 只认音高和节奏，这个脚本补上它不做的两件事。纯图像分析 + OCR，
不依赖 homr 的内部结构，可单独跑：

  .venv-omr/Scripts/python.exe src/analyze_marks.py 谱面.png --json marks.json

思路：
  1. 找谱线 → 5 线一组 → 相邻两组配成大谱表（system）
  2. 找小节线 → 得到每个 system 里各小节的水平范围（用于把 x 换算成小节/拍）
  3. 在「谱表上方 / 两谱表之间 / 低音谱表下方」三个空白带里找连通域，
     横向粘连成词，逐个 OCR，只接受力度记号白名单里的结果
  4. 页面上方区域单独 OCR，抓速度术语与 ♩=N / N BPM

输出 JSON：
  {"tempo": {"bpm": 132, "text": "Allegro", "source": "metronome"|"term"},
   "dynamics": [{"text":"mp","vel":64,"measure":3,"beat":0.0,"x":1768,"y":247,
                 "system":0,"score":0.92}, ...],
   "systems": [{"measures": 5, "barlines": [...]}, ...],
   "warnings": [...]}
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from marks import DYNAMICS, DYNAMIC_VEL          # noqa: E402  纯标准库，两边共用一张表

# OCR 对斜体字母的常见误读（左→右）。顺序有讲究：先长后短。
OCR_FIXES = [
    ("rnf", "mf"), ("np", "mp"), ("rn", "m"), ("nn", "m"),
    ("1f", "f"), ("lf", "f"), ("if", "f"), ("fi", "f"),
    ("pp", "pp"), ("qq", "pp"), ("ss", "sf"), ("sz", "sf"),
]

# 速度术语 → BPM。
# 一律取**乐谱传统里的标准值**，不要取"区间中点"。
# 以前 allegro 写 130，结果莫扎特谱上明明印着 ♩=120，数字没认出来时
# 就回落到 130，整曲快了 8%。Allegro 的惯例值就是 120。
TEMPO_TERMS = {
    "grave": 44, "largo": 50, "larghetto": 60, "lento": 54, "adagio": 66,
    "adagietto": 72, "andante": 76, "andantino": 84, "moderato": 96,
    "allegretto": 108, "allegro": 120, "vivace": 144, "vivo": 144,
    "presto": 168, "prestissimo": 200,
    # 中文/意文常见写法
    "maestoso": 88, "marcia": 100, "tempo di marcia": 100,
    "tempo di valse": 150, "tempo di menuetto": 120,
}

# 节拍器数字的"合法值"。老式衬线字体里 1/2/0 经常被 OCR 认成 l/8/e，
# 认出来的串要在这些标准值里找最像的那个，而不是照单全收。
TEMPO_STANDARD = (
    40, 44, 48, 52, 56, 60, 63, 66, 69, 72, 76, 80, 84, 88, 92, 96,
    100, 104, 108, 112, 116, 120, 126, 132, 138, 144, 152, 160, 168,
    176, 184, 192, 200,
)

# 老式字体下 OCR 的易混字符 → 它可能代表的数字（第一位是原字符）
_DIGIT_LOOKALIKE = {
    "0": "0oOeQD", "1": "1lI|Jit", "2": "2sS8Zz", "3": "3B",
    "4": "4A#", "5": "5Ss", "6": "6Gb", "7": "7T?", "8": "8B",
    "9": "9gq",
}

# 节拍器记号里那个音符符号值几个四分音符。
# OCR 认不出 ♩ 时经常给 J / d / b / 4 / 】 一类字符，一并收下。
NOTE_VALUE = {
    "𝅘𝅥𝅯": 0.25, "𝅘𝅥𝅮": 0.5, "𝅘𝅥": 1.0, "𝅗𝅥": 2.0,
    "♪": 0.5, "♫": 0.5, "♩": 1.0, "𝄽": 0.5,
    "j": 1.0, "d": 1.0, "b": 1.0, "q": 1.0, "o": 1.0, "g": 1.0,
    "4": 1.0, "】": 1.0, "』": 1.0, "j.": 1.5,
}
# 修饰词对速度的影响
TEMPO_MODIFIERS = {
    "molto": 1.08, "assai": 1.08, "con moto": 1.06, "mosso": 1.06,
    "meno": 0.90, "poco": 0.96, "non troppo": 0.92, "moderato": 0.95,
}


def _log(msg: str) -> None:
    print(f"[marks] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 谱表结构

def _staff_lines(binary: np.ndarray) -> list[int]:
    """返回五线谱横线的 y 坐标（按出现顺序）。"""
    h, w = binary.shape
    rows = binary.sum(1)
    cand = np.where(rows > 0.45 * w)[0]
    if len(cand) == 0:
        return []
    groups: list[list[int]] = [[int(cand[0])]]
    for y in cand[1:]:
        if y - groups[-1][-1] <= 3:
            groups[-1].append(int(y))
        else:
            groups.append([int(y)])
    # 一根谱线可能占 2~3 像素行，取组首即可；异常粗的（>8 行）当它是别的东西
    return [g[0] for g in groups if len(g) <= 8]


def _staffs_and_systems(binary: np.ndarray) -> list[list[list[int]]]:
    """把横线按 5 条一组切成谱表，再把相邻谱表配成大谱表 system。

    扫描件上谱线常被连音线/文字压断，行投影会少一根；这里按线距把缺的补回来，
    否则整个 system 会错位（真实踩过的坑）。
    """
    lines = _staff_lines(binary)
    if len(lines) < 5:
        return []
    space = float(np.median(np.diff(lines)))
    if space <= 4:
        return []

    # 补断线：只有间距正好是 2 个行距（缺了一条线）才补。
    # 以前允许 2~4 倍，结果把大谱表上下两行之间的空档（约 3.6 个行距）
    # 也当成"缺线"，插了 3 条假线把两个谱表缝成一个，下半谱表直接丢失。
    filled: list[int] = [lines[0]]
    for y in lines[1:]:
        gap = y - filled[-1]
        k = int(round(gap / space))
        if k == 2 and abs(gap - 2 * space) < 0.45 * space:
            filled.append(int(round(y - space)))
        filled.append(y)

    staffs: list[list[int]] = []
    cur: list[int] = []
    for y in filled:
        if cur and y - cur[-1] > 1.8 * space:      # 断开了
            if len(cur) >= 4:
                staffs.append(cur[:5])
            cur = []
        cur.append(y)
    if len(cur) >= 4:
        staffs.append(cur[:5])

    systems: list[list[list[int]]] = []
    for st in staffs:
        # 大谱表上下两行之间通常 3.5~6 个行距（遇跨谱表琶音可略宽）；换 system 会远得多（8 个以上）。
        # 钢琴大谱表固定两行（len < 2），避免把下一行的谱表吸进来。
        gap = st[0] - systems[-1][-1][-1] if systems else 1e9
        if systems and gap < 6.5 * space and len(systems[-1]) < 2:
            systems[-1].append(st)                 # 同一大谱表的第二行
        else:
            systems.append([st])
    return [s for s in systems if all(len(st) == 5 for st in s)]


def _barlines(binary: np.ndarray, system: list[list[int]], space: float = 10.0) -> list[int]:
    """system 内所有上下贯通的竖线 x 坐标（含起始竖线）。

    判据：每一行谱表里都竖着贯通 90% 以上，**并且**两行谱表之间的空隙里也有墨迹。
    第二条是关键——符干、括号、连音线都进不了谱表间隙，只有小节线穿过去。
    """
    w = binary.shape[1]
    ok = np.ones(w, dtype=bool)
    for staff in system:
        seg = binary[staff[0]:staff[-1] + 1, :]
        if seg.shape[0] == 0:
            return []
        ok &= (seg.sum(0) / seg.shape[0]) > 0.90
    for a, b in zip(system[:-1], system[1:]):
        seg = binary[a[-1] + 3:b[0] - 3, :]
        if seg.shape[0] > 6:
            ok &= (seg.sum(0) / seg.shape[0]) > 0.45

    cand = np.where(ok)[0]
    if len(cand) == 0:
        return []
    groups: list[list[int]] = [[int(cand[0])]]
    for x in cand[1:]:
        if x - groups[-1][-1] <= 3:
            groups[-1].append(int(x))
        else:
            groups.append([int(x)])
    raw = [int(np.mean(g)) for g in groups]
    # 合并过近的竖线（如行首花括号与起始小节线、复纵线），避免多计出一条窄假小节
    min_gap = max(18.0, 3.8 * space)
    merged: list[int] = []
    for x in raw:
        if merged and x - merged[-1] < min_gap:
            # 行首处保留偏右那条（真实小节线，丢掉左边的花括号竖线）
            if len(merged) == 1 and merged[0] < 0.12 * w:
                merged[-1] = x
        else:
            merged.append(x)
    return merged


# ---------------------------------------------------------------- 文字块

def _bands(system: list[list[int]], space: float, img_height: int) -> list[tuple[int, int]]:
    """三个可能放力度记号的空白带：(y0, y1)。"""
    top = system[0][0]
    bot = system[-1][-1]
    out = [(max(int(top - 2.6 * space), 0), int(top - 2))]
    if len(system) >= 2:
        out.append((system[0][-1] + 3, system[1][0] - 3))
    out.append((bot + 3, min(int(bot + 2.6 * space), img_height)))
    return out


def _word_boxes(binary: np.ndarray, system: list[list[int]], space: float) -> list[tuple[int, int, int, int]]:
    """空白带里的文字块（已按水平邻接粘成词）。"""
    boxes: list[tuple[int, int, int, int]] = []
    h_img = binary.shape[0]
    for y0, y1 in _bands(system, space, h_img):
        y1 = min(y1, h_img)
        if y1 - y0 < 12:
            continue
        sub = binary[y0:y1, :]
        n, _, stats, _ = cv2.connectedComponentsWithStats(sub.astype(np.uint8), 8)
        parts: list[tuple[int, int, int, int]] = []
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            if h < 0.8 * space or h > 2.9 * space:
                continue          # 太小是噪点，太大是连音线/谱线残留
            if area < 25 or w > 4.5 * space:
                continue
            parts.append((int(x), int(y) + y0, int(w), int(h)))
        # 按 x 排序后横向粘连
        parts.sort()
        cur: list[tuple[int, int, int, int]] = []
        for p in parts:
            if not cur:
                cur = [p]
                continue
            cx0, cy0, cw, ch = cur[0][0], min(q[1] for q in cur), 0, 0
            cx1 = max(q[0] + q[2] for q in cur)
            cy1 = max(q[1] + q[3] for q in cur)
            same_row = min(cy1, p[1] + p[3]) - max(cy0, p[1]) > 0.40 * min(cy1 - cy0, p[3])
            close = p[0] - cx1 < 1.1 * space     # 斜体字母之间空隙可达一个行距
            if same_row and close:
                cur.append(p)
            else:
                boxes.append((cx0, cy0, cx1 - cx0, cy1 - cy0))
                cur = [p]
        if cur:
            x0 = cur[0][0]; y0_ = min(q[1] for q in cur)
            x1 = max(q[0] + q[2] for q in cur); y1_ = max(q[1] + q[3] for q in cur)
            boxes.append((x0, y0_, x1 - x0, y1_ - y0_))
    # 去掉过宽的（多半是歌词/文字说明）
    return [b for b in boxes if b[2] <= 6.0 * space and b[2] >= 0.25 * space]


def _ocr(engine, gray: np.ndarray, box: tuple[int, int, int, int]):
    x, y, w, h = box
    pad = max(3, int(0.25 * h))
    x0 = max(x - pad, 0); y0 = max(y - pad, 0)
    x1 = min(x + w + pad, gray.shape[1]); y1 = min(y + h + pad, gray.shape[0])
    crop = gray[y0:y1, x0:x1]
    if crop.size == 0:
        return "", 0.0
    scale = max(2.0, 90.0 / max(h, 1))
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    try:
        res = engine(crop, use_det=False, use_cls=False, use_rec=True)
    except Exception:                                  # noqa: BLE001
        return "", 0.0
    txts = res.txts or ()
    scores = res.scores or ()
    if not txts:
        return "", 0.0
    return str(txts[0]).strip(), float(scores[0]) if len(scores) else 0.0


def _fix_dynamic(text: str) -> str:
    letters = re.sub(r"[^A-Za-z]", "", text)
    # 排掉全大写曲式缩写（如 SS. = Seitensatz、PT / HS），只有斜体小写 ss 才可能是误读的 sf
    if letters in ("SS", "ST", "PT", "HS", "DS", "MT"):
        return ""
    t = letters.lower()
    for a, b in OCR_FIXES:
        if t == a or (len(t) <= 4 and a in t and len(a) >= 2):
            t = t.replace(a, b)
    return t


# ---------------------------------------------------------------- 速度

_METRONOME_RE = re.compile(r"[=＝]\s*(\d{2,3})")
# 等号后面那一串"数字"：允许混进 l/I/o/e/s 这类老式字体的误认字符
_METRONOME_LOOSE_RE = re.compile(r"[=＝]\s*([0-9lIoOeEsSgGqQBDZz|]{2,4})")
_BPM_RE = re.compile(r"(\d{2,3})\s*(?:bpm|BPM)")


def _digit_candidates(token: str) -> list[int]:
    """把 '18e' / '1s0' / 'l20' 这类串展开成可能的数字列表。

    对每个字符，反查它可能对应的数字；组合数控制在 3×3×3 以内。
    返回所有 2~3 位、落在 30~300 的候选。
    """
    token = token.strip()
    if not token:
        return []
    # 每个位置给出可能的数字集合
    per_pos: list[set[str]] = []
    for ch in token:
        opts = {ch} if ch.isdigit() else set()
        for digit, looks in _DIGIT_LOOKALIKE.items():
            if ch in looks:
                opts.add(digit)
        if not opts:
            return []                      # 有字符无从下手，放弃
        per_pos.append(opts)

    out: set[int] = set()
    # 逐位笛卡尔积，但限制规模
    combos: list[str] = [""]
    for opts in per_pos:
        combos = [c + d for c in combos for d in opts][:64]
    for c in combos:
        if 2 <= len(c) <= 3:
            v = int(c)
            if 30 <= v <= 300:
                out.add(v)
    return sorted(out)


def _pick_bpm(token: str, prior: int | None) -> int | None:
    """在老式字体的一堆可能读法里挑一个最可信的 BPM。

    优先挑"标准速度值"；有多个就挑离术语先验最近的；都没有就放弃。
    """
    cands = _digit_candidates(token)
    if not cands:
        return None
    standard = [c for c in cands if c in TEMPO_STANDARD]
    pool = standard or ([] if prior else cands)
    if not pool:
        return None
    if prior:
        return min(pool, key=lambda c: (abs(c - prior), c))
    # 没有先验时偏好以 0 结尾的（120 / 100 / 60 这类写法的概率远高于 127）
    return min(pool, key=lambda c: (c % 10 != 0, c))


def _note_value_before(text: str, idx: int) -> float:
    """看 '=' 前面那个字符是几分音符，返回它相当于几个四分音符。

    ♪=120 这种写法很常见，指八分音符 120，换算成四分音符是 60。
    以前不看这个，直接把 120 当四分音符速度，比谱面快一倍。
    """
    head = text[max(0, idx - 4):idx]
    found = False
    val = 1.0
    for ch in reversed(head):
        if ch in NOTE_VALUE:
            val = NOTE_VALUE[ch]
            found = True
            break
        low = ch.lower()
        if low in NOTE_VALUE:
            val = NOTE_VALUE[low]
            found = True
            break
    # 只有真看到音符符号，附点才算数（否则 "M.M. = 100" 会被当成附点）
    if found and "." in head:
        val *= 1.5
    return val


def _tempo_from_term(low: str) -> int | None:
    for term, bpm in TEMPO_TERMS.items():
        if re.search(rf"\b{term}\b", low):
            factor = 1.0
            for mod, f in TEMPO_MODIFIERS.items():
                if mod in low and mod != term:
                    factor *= f
            return int(round(bpm * factor / 2) * 2)
    return None


def _parse_tempo_text(text: str) -> tuple[int | None, str]:
    """从一行 OCR 文字里猜速度，返回 (四分音符 BPM, 依据)。

    数字和术语都有的时候要交叉验证：老式字体的数字经常认错，
    两者差了 25% 以上就信术语（术语不会认错，数字会）。
    """
    raw = text.strip()
    low = raw.lower()

    term_bpm = _tempo_from_term(low)

    # 数字本身就是阿拉伯数字时，可信度较高；但如果它不是一个"标准速度值"、
    # 又和术语差了 25% 以上，那多半还是老式字体认错了（120 认成 182 这种）。
    m = _METRONOME_RE.search(raw) or _BPM_RE.search(raw)
    if m:
        v = int(m.group(1))
        if 24 <= v <= 208:
            num_bpm = int(round(v * _note_value_before(raw, m.start(1)) / 2) * 2)
            # ♩ 被认成 ♪（或反过来）：按八分音符换算出来的值如果和术语差得离谱，
            # 而数字本身跟术语对得上，那就是符号读错了，数字是对的。
            # 例：Andante (♪=60) 按八分算成 30，可 Andante 不可能是 30。
            if (term_bpm and abs(num_bpm - term_bpm) / term_bpm > 0.45
                    and abs(v - term_bpm) < abs(num_bpm - term_bpm)):
                return int(round(v / 2) * 2), "metronome"
            if (v in TEMPO_STANDARD or num_bpm in TEMPO_STANDARD
                    or not term_bpm
                    or abs(num_bpm - term_bpm) / term_bpm <= 0.25):
                return num_bpm, "metronome"

    # 只有"从一堆易混字符里猜出来"的数字才需要和术语交叉验证。
    m = _METRONOME_LOOSE_RE.search(raw)
    if m:
        picked = _pick_bpm(m.group(1), term_bpm)
        if picked:
            num_bpm = int(round(picked * _note_value_before(raw, m.start(1)) / 2) * 2)
            if term_bpm and abs(num_bpm - term_bpm) / term_bpm > 0.25:
                # 猜出来的数字和术语打架 → 信术语，数字是认错的
                return term_bpm, "term"
            return num_bpm, "metronome"

    if term_bpm:
        return term_bpm, "term"
    return None, ""


def _reread_box(engine, gray: np.ndarray, box, y_offset: int, scale: float,
                zoom: float = 4.0):
    """把某一块放大重认一次。

    节拍器记号里的数字最容易糊：这张莫扎特谱 OCR 出来是 `d= 18e`（原样是 120）。
    放大到 4 倍再认，经常就对了。
    """
    try:
        pts = np.array(box, dtype=float).reshape(-1, 2)
        x0 = int(pts[:, 0].min() / scale)
        x1 = int(pts[:, 0].max() / scale)
        y0 = int(pts[:, 1].min() / scale) + y_offset
        y1 = int(pts[:, 1].max() / scale) + y_offset
    except Exception:                                # noqa: BLE001
        return ""
    pad = 4
    h, w = gray.shape
    x0 = max(0, x0 - pad); x1 = min(w, x1 + pad)
    y0 = max(0, y0 - pad); y1 = min(h, y1 + pad)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return ""
    crop = gray[y0:y1, x0:x1]
    crop = cv2.resize(crop, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
    try:
        res = engine(crop, use_det=False, use_cls=False, use_rec=True)
    except Exception:                                # noqa: BLE001
        return ""
    txts = res.txts or ()
    return str(txts[0]).strip() if txts else ""


def _system_texts(engine, gray: np.ndarray, systems):
    """每行谱表上方那一条都 OCR 一遍。

    速度标记不只在页首：曲子中途换速度、或者第一行谱本身就在页面上方，
    都可能落在别的行上面。以前只扫页头，这类一律读不到。

    注意：必须显式传 use_det=True。rapidocr 的这几个开关是"粘"在引擎上的，
    找力度时用过一次 use_det=False，之后所有调用都会退化成"只识别不检测"，
    拿不到框、也拿不到整行文字——这曾经让速度标记一直读不出来。
    """
    out = []
    for i, system in enumerate(systems):
        top = int(system[0][0])                      # 本行最上面那条谱线
        prev_bottom = int(systems[i - 1][-1][-1]) if i > 0 else 0
        y0 = max(0, prev_bottom + 2)
        y1 = max(y0, top - 2)
        if y1 - y0 < 12:                             # 行间距太小，没地方写字
            continue
        crop = gray[y0:y1, :]
        if crop.shape[0] < 12:
            continue
        scale = 2.0
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        try:
            res = engine(crop, use_det=True, use_cls=True, use_rec=True)
        except Exception:                            # noqa: BLE001
            continue
        boxes = res.boxes if res.boxes is not None else []
        for idx, (t, s) in enumerate(zip(res.txts or (), res.scores or ())):
            if not t or not str(t).strip():
                continue
            text = str(t).strip()
            # 带等号或数字的行，很可能是速度标记，放大再认一遍
            if "=" in text or "＝" in text or _METRONOME_RE.search(text):
                again = _reread_box(engine, gray, boxes[idx], y0, scale) if idx < len(boxes) else ""
                if again:
                    good_new, _ = _parse_tempo_text(again)
                    good_old, _ = _parse_tempo_text(text)
                    # 新的能给出节拍器数值，或者旧的根本解析不出来，就用新的
                    if good_new and (not good_old or "=" in again or "＝" in again):
                        text = again
            out.append((i, text, float(s)))
    return out



# ---------------------------------------------------------------- 主流程

def analyze(image_path: str) -> dict:
    gray = cv2.imread(image_path, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise SystemExit(f"读不到图片：{image_path}")
    binary = (gray < 128).astype(np.uint8)

    systems = _staffs_and_systems(binary)
    if not systems:
        return {"tempo": None, "dynamics": [], "systems": [], "warnings": ["没找到谱线"]}
    lines = _staff_lines(binary)
    space = float(np.median(np.diff(lines))) if len(lines) > 1 else 10.0

    from rapidocr import RapidOCR            # 延迟导入：只跑本脚本时才需要
    engine = RapidOCR()

    warnings: list[str] = []
    bars_per_system = []
    for sysi, system in enumerate(systems):
        bl = _barlines(binary, system, space)
        bars_per_system.append(bl)

    dyn: list[dict] = []
    for sysi, system in enumerate(systems):
        bl = bars_per_system[sysi]
        for box in _word_boxes(binary, system, space):
            x, y, w, h = box
            text, score = _ocr(engine, gray, box)
            cand = _fix_dynamic(text)
            if cand not in DYNAMICS or score < 0.45:
                continue
            # 位置 → 小节 / 拍
            xc = x + w / 2.0
            measure, beat_frac = None, 0.0
            if len(bl) >= 2:
                if xc < bl[0]:
                    # 行首起始竖线未检出时，落在最左侧第一条小节线之前的记号属于第 1 小节开头
                    measure = 1
                    beat_frac = 0.0
                else:
                    for k in range(len(bl) - 1):
                        if bl[k] <= xc < bl[k + 1]:
                            measure = k + 1
                            beat_frac = (xc - bl[k]) / max(bl[k + 1] - bl[k], 1)
                            break
                    if measure is None:
                        measure = len(bl) - 1
                        beat_frac = 1.0
            dyn.append({
                "text": cand, "vel": DYNAMIC_VEL[cand], "ocr": text, "score": round(score, 2),
                "x": int(xc), "y": int(y), "system": sysi,
                "measure_in_system": measure, "beat_frac": round(beat_frac, 3),
            })

    # 速度：只认谱面上的**第一个**标记，后面的一律不看。
    # 全曲恒速——中途变速这版不做，读了反而会让某些段落忽快忽慢。
    tempo = None
    for sysi, text, score in _system_texts(engine, gray, systems):
        bpm, src = _parse_tempo_text(text)
        if bpm:
            tempo = {"bpm": bpm, "text": text, "source": src,
                     "score": round(score, 2), "system": sysi + 1}
            break
    tempo_marks = [tempo] if tempo else []

    if not dyn:
        warnings.append("没找到力度记号")
    if tempo is None:
        warnings.append("没找到速度标记")

    return {
        "image": os.path.basename(image_path),
        "space": round(space, 1),
        "systems": [{"barlines": bl, "measures": max(len(bl) - 1, 0)} for bl in bars_per_system],
        "dynamics": dyn,
        "tempo": tempo,
        "tempo_marks": tempo_marks,
        "warnings": warnings,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--json", default="", help="结果写到这个文件（不填则打印到 stdout）")
    args = ap.parse_args()

    res = analyze(args.image)
    blob = json.dumps(res, ensure_ascii=False, indent=2)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            f.write(blob + "\n")
        t = res["tempo"]
        _log(f"速度 {'无' if not t else str(t['bpm']) + ' BPM'}；力度 {len(res['dynamics'])} 处；"
             f"{len(res['systems'])} 个 system")
    else:
        print(blob)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
