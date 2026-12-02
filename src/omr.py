"""谱面（图片 / PDF）→ MusicXML → 音频

homr 识别 + 力度/速度补充 + sfizz 采样渲染。

用法：
  .venv/Scripts/python.exe src/omr.py 谱面.png -o out/曲子 --mp3
  .venv/Scripts/python.exe src/omr.py 谱子.pdf -o out/曲子 --mp3            # 全部页
  .venv/Scripts/python.exe src/omr.py 谱子.pdf --pages 1-3 -o out/曲子 --mp3
  .venv/Scripts/python.exe src/omr.py 谱面.png --tempo 75 --mp3             # 手动速度
  .venv/Scripts/python.exe src/omr.py 谱面.png --no-marks                   # 不认力度/速度

工作方式：
  1. 输入是 PDF 就先逐页渲染成 PNG（pdf_pages.py，PyMuPDF，300 DPI）
  2. 每页调 .venv-omr 里的 homr 做光学识别，得到该页的 MusicXML
  3. 每页调 analyze_marks.py 找力度记号与速度标记（homr 不管这两样），
     再用 marks.py 写进该页 MusicXML 的 <direction>
  4. 多页时用 musicxml_merge.py 按顺序拼成一份
  5. 调 score2audio.py 渲染成 mid/wav(/mp3)

homr 是独立环境（Python 3.11），和本项目的 .venv 互不干扰。首次运行 homr 会自动
下载模型权重到 .venv-omr/Lib/site-packages/homr/ 下，之后全离线可用（权重属 homr
项目，AGPL-3.0，不随本仓库分发）。

给界面（gui/）用的约定：stdout 里以 `@@P <0-1> <文字>` 开头的行是进度，
界面会解析掉不显示；其余行原样显示。加 --json-out 会额外写一份结果 JSON。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

OMR_PY = os.path.join(ROOT, ".venv-omr", "Scripts", "python.exe")
PY = sys.executable

# 用 `python -m homr.main` 而不是 Scripts\homr.exe：那个 exe 是 pip 生成的
# 启动器，里面把 venv 内 python.exe 的**绝对路径**写死了，项目目录一改名
# 就失效。走 -m 只依赖 OMR_PY 这个相对项目的位置，配合 portable.py 修
# pyvenv.cfg，整个文件夹搬到哪都能跑。
HOMR_CMD = [OMR_PY, "-m", "homr.main"]

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp")

# 谱面上没有速度标记时的兜底速度。75 与最初那版成品一致，避免同一首曲子
# 换个版本突然快慢不一样；要改就改这里或用 --tempo。
FALLBACK_TEMPO = 75

# 进度分段：识谱占大头，标记和渲染前后各一段
W_RENDER_PDF = (0.00, 0.04)
W_OMR = (0.04, 0.62)
W_MARKS = (0.62, 0.76)
W_AUDIO = (0.76, 1.00)

_progress_span = W_OMR


def emit(frac: float, text: str) -> None:
    """人类可读的一行 + 机器可读的进度行（界面会吃掉 @@P 那行）。"""
    print(f"@@P {max(0.0, min(1.0, frac)):.3f} {text}", flush=True)
    print(text, flush=True)


def emit_progress_only(frac: float) -> None:
    """只报进度、不打文字——用于转发子进程的 @@P 行，免得同一句话打两遍。"""
    print(f"@@P {max(0.0, min(1.0, frac)):.3f}", flush=True)


def stage(span: tuple[float, float], local: float, text: str) -> None:
    lo, hi = span
    emit(lo + (hi - lo) * max(0.0, min(1.0, local)), text)


# --------------------------------------------------------------------------- #
# 输入准备
# --------------------------------------------------------------------------- #

def kind_of(path: str) -> str:
    low = path.lower()
    if low.endswith(".pdf"):
        return "pdf"
    if low.endswith(IMAGE_EXT):
        return "image"
    if low.endswith((".mid", ".midi")):
        return "midi"
    if low.endswith((".xml", ".musicxml", ".mxl")):
        return "musicxml"
    if low.endswith((".txt", ".jp", ".jianpu")):
        return "jianpu"
    return "unknown"


def _omr_py_or_die() -> str:
    if not os.path.exists(OMR_PY):
        raise SystemExit(
            f"找不到识谱环境：{OMR_PY}\n"
            "先按 README.md §6.2 装一次（.venv-omr 环境），只需装一次。"
        )
    return OMR_PY


def pdf_page_count(pdf: str) -> int:
    r = subprocess.run([_omr_py_or_die(), os.path.join(HERE, "pdf_pages.py"), pdf, "--count"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        return int((r.stdout or "0").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise SystemExit(f"读不出 PDF 页数：\n{r.stdout}\n{r.stderr}")


def render_pdf(pdf: str, workdir: str, pages: str, prefix: str) -> list[str]:
    stage(W_RENDER_PDF, 0.1, "拆页：把 PDF 转成图片……")
    r = subprocess.run([_omr_py_or_die(), os.path.join(HERE, "pdf_pages.py"), pdf,
                        "--outdir", workdir, "--pages", pages, "--prefix", prefix],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit(f"PDF 拆页失败：\n{r.stderr or r.stdout}")
    paths = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip().endswith(".png")]
    paths = [p for p in paths if os.path.exists(p)]
    if not paths:
        raise SystemExit("PDF 拆页后没拿到图片")
    stage(W_RENDER_PDF, 1.0, f"      共 {len(paths)} 页 → {os.path.basename(paths[0])} …")
    return paths


def ascii_name(name: str, fallback: str = "score") -> str:
    """OpenCV 在 Windows 上读不了中文路径（cv2.imread 直接失败），
    所以进 homr 之前一律换成纯 ASCII 文件名。返回不含扩展名的主名。"""
    stem = os.path.splitext(name)[0]
    safe = "".join(c for c in stem if c.isascii() and (c.isalnum() or c in "-_"))
    return safe or fallback


def prepare_pages(src: str, workdir: str, pages: str) -> list[str]:
    if kind_of(src) == "pdf":
        stem = os.path.splitext(os.path.basename(src))[0]
        return render_pdf(src, workdir, pages, ascii_name(stem, "doc") + "_pg")
    if kind_of(src) != "image":
        raise SystemExit(f"不是谱面图片：{src}")
    # homr 把 xml 写在**图片所在目录**，不是 cwd。图片若在别处，先拷一份到
    # workdir，免得中间产物撒到用户的文件夹里。
    if os.path.normcase(os.path.dirname(src)) == os.path.normcase(workdir):
        # 就在 workdir 里，但如果名字不是 ASCII，还是要换名（cv2 读不了）
        if os.path.basename(src).isascii():
            return [src]
    import shutil
    ext = os.path.splitext(src)[1].lower() or ".png"
    dst = os.path.join(workdir, ascii_name(os.path.basename(src)) + ext)
    if os.path.normcase(os.path.abspath(src)) != os.path.normcase(os.path.abspath(dst)):
        shutil.copy2(src, dst)
    return [dst]


# --------------------------------------------------------------------------- #
# 识谱
# --------------------------------------------------------------------------- #

def run_homr(image: str, workdir: str, tempo: int, idx: int = 1, total: int = 1) -> str:
    """跑 homr，返回生成的 MusicXML 路径。日志写文件，控制台只留摘要。"""
    cmd = HOMR_CMD + [image]
    if tempo:
        cmd += ["--output-tempo", str(tempo)]
    stem = os.path.splitext(os.path.basename(image))[0]
    log_path = os.path.join(workdir, stem + ".homr.log")
    t0 = time.time()
    tag = f"（第 {idx}/{total} 页）" if total > 1 else ""
    stage(W_OMR, (idx - 1) / max(total, 1) + 0.01,
          f"[1/3] 识谱中{tag}：{os.path.basename(image)}")
    with open(log_path, "w", encoding="utf-8", errors="replace") as log:
        r = subprocess.run(cmd, cwd=workdir, stdout=log, stderr=subprocess.STDOUT, check=False)
    if r.returncode != 0:
        tail = ""
        try:
            with open(log_path, encoding="utf-8", errors="replace") as f:
                tail = "".join(f.readlines()[-15:])
        except OSError:
            pass
        raise SystemExit(f"homr 失败（exit {r.returncode}）：\n{tail}")

    xml = os.path.join(os.path.dirname(image), stem + ".musicxml")
    if not os.path.exists(xml):
        cands = glob.glob(os.path.join(os.path.dirname(image), "*.musicxml"))
        if not cands:
            raise SystemExit("homr 跑完但没找到 musicxml")
        xml = max(cands, key=os.path.getmtime)
    stage(W_OMR, idx / max(total, 1),
          f"      第 {idx} 页识别耗时 {time.time() - t0:.1f} 秒")
    return xml


def homr_systems(log_path: str) -> list[int] | None:
    """从 homr 日志的 token 流里数出每行有多少小节。

    homr 的符号流里有 newline（换行=换 system）和 barline 两种记号，
    按 newline 切段、数 barline 就是每行小节数。这不是公开接口，
    版本升级可能失效，所以失败时返回 None，上层退回按比例估算。
    """
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    i = text.find("Writing XML")
    if i < 0:
        return None
    seg = text[i:i + 2_000_000]
    j = seg.find("]]")
    if j > 0:
        seg = seg[:j]
    tokens = re.findall(r"\b(newline|barline|bolddoublebarline|doublebarline)\b", seg)
    if not tokens:
        return None
    counts: list[int] = []
    cur = 0
    for t in tokens:
        if t == "newline":
            counts.append(cur)
            cur = 0
        else:
            cur += 1
    counts.append(cur)
    while counts and counts[-1] == 0:
        counts.pop()
    return counts or None


def run_marks(image: str, workdir: str) -> dict | None:
    """找力度/速度标记。失败不影响主流程，返回 None。"""
    if not os.path.exists(OMR_PY):
        print("      跳过：找不到 .venv-omr 的 python")
        return None
    stem = os.path.splitext(os.path.basename(image))[0]
    out = os.path.join(workdir, stem + ".marks.json")
    t0 = time.time()
    r = subprocess.run([OMR_PY, os.path.join(HERE, "analyze_marks.py"), image, "--json", out],
                       cwd=workdir, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if r.returncode != 0 or not os.path.exists(out):
        print("      没认出来（不影响出音频，力度按中等、速度用默认值）")
        return None
    try:
        with open(out, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    print(f"      标记分析耗时 {time.time() - t0:.1f} 秒")
    return data


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="谱面图片（png/jpg/bmp/tif/webp）或 PDF")
    ap.add_argument("-o", "--out", default="out/omr")
    ap.add_argument("--mp3", action="store_true")
    ap.add_argument("--tempo", type=int, default=0,
                    help="速度 BPM；不填则用谱面上的速度标记，都没有就用默认值")
    ap.add_argument("--pages", default="all",
                    help="PDF 只处理部分页：all / 1 / 1-3 / 1,3,5（默认全部）")
    ap.add_argument("--workdir", default="", help="中间产物放哪，默认与输入同目录")
    ap.add_argument("--json-out", default="", help="把结果写成 JSON（给界面用）")
    ap.add_argument("--no-marks", action="store_true", help="不识别力度和速度标记")
    ap.add_argument("--no-rhythm-fix", action="store_true",
                    help="不自动修复虚假三连音、双手脱节与符杠少认等节奏偏差")
    ap.add_argument("--no-octave-fix", action="store_true",
                    help="不修正虚高八度与幽灵撞音等音高偏差")
    ap.add_argument("--fix-register", action="store_true",
                    help="左手音区与右手重叠时，按低音谱号下移左手（谱号读错）。默认只报警不改")
    ap.add_argument("--engine", choices=("auto", "sampler", "synth"), default="auto")
    ap.add_argument("--timing", choices=("off", "fill", "tighten"), default="off",
                    help="识谱漏音留下的静默缝隙：off 原样（默认）、"
                         "fill 用延音填掉、tighten 把空白删掉让后面提前")
    ap.add_argument("--xml-only", action="store_true", help="只识别，不渲染音频")
    args = ap.parse_args()

    if not os.path.exists(args.input):
        print(f"找不到文件：{args.input}")
        return 1

    src = os.path.abspath(args.input)
    kind = kind_of(src)
    if kind not in ("pdf", "image"):
        print(f"这个文件不是谱面图片或 PDF：{os.path.basename(src)}")
        return 2

    # 项目可能被整体搬过位置（换盘、改名、拷到别的机器），venv 里写死的
    # base Python 路径会失效，这里静默修一下 .venv-omr。
    import portable
    portable.ensure(verbose=False)

    t_start = time.time()
    workdir = os.path.abspath(args.workdir) if args.workdir else os.path.dirname(src)
    try:
        os.makedirs(workdir, exist_ok=True)
        probe = os.path.join(workdir, ".write_test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
    except OSError:
        # 只读目录（只读盘、Program Files）里写不进去，
        # 退回项目自己的 cache/，别让整次识别因为一个日志文件崩掉
        import hashlib
        tag = hashlib.sha1(src.encode("utf-8")).hexdigest()[:10]
        workdir = os.path.join(ROOT, "cache", "ro-" + tag)
        os.makedirs(workdir, exist_ok=True)
        print(f"      提示：原目录写不进去，中间产物改放 {workdir}")

    pages = prepare_pages(src, workdir, args.pages)
    total = len(pages)
    if kind == "pdf":
        print(f"      PDF 共处理 {total} 页")

    tempo = args.tempo
    xmls: list[str] = []
    dyn_total = 0
    dyn_names: list[str] = []
    warnings: list[str] = []
    got_tempo = 0
    tempo_source = ""

    rhythm_fixes: list[str] = []
    octave_fixes: list[str] = []
    page_marks: dict | None = None      # 第一页的力度/速度识别原数据，体检要用
    for i, image in enumerate(pages, start=1):
        xml = run_homr(image, workdir, tempo, idx=i, total=total)
        xmls.append(xml)

        if not args.no_rhythm_fix:
            import rhythm_fix
            try:
                rf = rhythm_fix.fix_rhythm(xml)
            except Exception as exc:                      # noqa: BLE001
                warnings.append(f"第 {i} 页节奏修复失败：{exc}")
                rf = []
            if rf:
                rhythm_fixes += [f"第 {i} 页 " + c if total > 1 else c for c in rf]

        if not args.no_octave_fix:
            import note_fix
            try:
                gf = note_fix.fix_ghost_notes(xml)
            except Exception as exc:                      # noqa: BLE001
                warnings.append(f"第 {i} 页幽灵音清理失败：{exc}")
                gf = []
            try:
                fixed = note_fix.fix_octaves(xml)
            except Exception as exc:                      # noqa: BLE001
                warnings.append(f"第 {i} 页八度校正失败：{exc}")
                fixed = []
            all_nf = gf + fixed
            if all_nf:
                octave_fixes += [f"第 {i} 页 " + c if total > 1 else c for c in all_nf]

            try:
                reg = note_fix.fix_staff_register(
                    xml, apply=args.fix_register, verbose=args.fix_register)
            except Exception as exc:                      # noqa: BLE001
                reg = []
                warnings.append(f"第 {i} 页左手音区检查失败：{exc}")
            if reg:
                tag = "" if total == 1 else f"第 {i} 页 "
                if args.fix_register:
                    warnings.append(tag + f"左手已下调 {len(reg)} 小节（谱号读错）")
                else:
                    nums = re.findall(r"第 (\d+) 小节", " ".join(reg))
                    bars = "、".join(nums)
                    warnings.append(
                        tag + f"第 {bars} 小节左手和右手挤在同一个音区，多半是把低音谱号读成了高音谱号；"
                        f"确认后可用 --fix-register 自动下调 21 个半音")

        if not args.no_marks:
            stage(W_MARKS, (i - 0.6) / max(total, 1),
                  f"[2/3] 找力度/速度标记（第 {i} 页）……")
            data = run_marks(image, workdir)
            if data:
                if i == 1:
                    page_marks = data
                # 速度只认第一页：本工具不做变速，后面页的标记忽略掉
                if i > 1:
                    data["tempo"] = None
                elif args.tempo:
                    data["tempo"] = {"bpm": args.tempo, "text": "命令行", "source": "cli"}

                import marks
                stem = os.path.splitext(os.path.basename(image))[0]
                sys_counts = homr_systems(os.path.join(workdir, stem + ".homr.log"))
                try:
                    res = marks.inject(xml, data, xml_systems=sys_counts)
                except Exception as exc:                      # noqa: BLE001
                    warnings.append(f"第 {i} 页力度注入失败：{exc}")
                    res = {}
                dyn_total += int(res.get("dynamics") or 0)
                dyn_names += [d["text"] for d in (data.get("dynamics") or [])]
                warnings += res.get("warnings") or []
                t = (data.get("tempo") or {})
                if t.get("bpm") and not got_tempo:
                    got_tempo = int(t["bpm"])
                    tempo_source = t.get("text") or t.get("source") or ""
            if i < total or total == 1:
                stage(W_MARKS, i / max(total, 1), f"      第 {i} 页标记完成")

    if not args.no_marks:
        if got_tempo:
            print(f"      速度：{got_tempo} BPM（来源：{tempo_source}）")
        else:
            print("      速度：谱面上没找到速度标记")
        if dyn_total:
            print(f"      力度：{dyn_total} 处（{' '.join(dict.fromkeys(dyn_names))}）")
        else:
            print("      力度：没找到力度记号")
        if rhythm_fixes:
            print(f"      节奏修复：{len(rhythm_fixes)} 处（虚假三连音 / 双手脱节 / 符杠减半已校正）")
        if octave_fixes:
            print(f"      音高校正：{len(octave_fixes)} 处（虚高八度 / 幽灵撞音已校正）")
        for w in dict.fromkeys(warnings):
            print(f"      提示：{w}")
        if not args.tempo and not got_tempo:
            tempo = FALLBACK_TEMPO
            print(f"      提示：谱面没有速度标记，按 {FALLBACK_TEMPO} BPM 渲染（--tempo 可改）")

    # 多页拼成一份
    import musicxml_merge
    stem = os.path.splitext(os.path.basename(src))[0]
    merged = os.path.join(workdir, stem + ".musicxml")
    minfo = musicxml_merge.merge(xmls, merged)
    if total > 1:
        print(f"      合并 {minfo['pages']} 页 → 共 {minfo['measures']} 小节")
        for n in minfo.get("notes") or []:
            print(f"      提示：{n}")
    xml = merged

    # 体检：把"哪些小节不可信"说清楚，别让使用者拿一份草稿当成品
    import quality
    try:
        qinfo = quality.inspect(xml, marks=page_marks)
    except Exception as exc:                             # noqa: BLE001
        qinfo = {"ok": False, "reason": str(exc)}
    for line in quality.format_report(qinfo):
        print("      " + line)

    if args.xml_only:
        import shutil
        xml_out = os.path.abspath(args.out + ".musicxml") if args.out else xml
        if os.path.normcase(xml_out) != os.path.normcase(os.path.abspath(xml)):
            os.makedirs(os.path.dirname(xml_out) or ".", exist_ok=True)
            shutil.copy2(xml, xml_out)
        else:
            xml_out = xml
        stage(W_AUDIO, 1.0, f"      仅生成过渡乐谱，总耗时 {time.time() - t_start:.1f} 秒")
        print(f"MusicXML: {xml_out}")
        if args.json_out:
            _write_json(args, src, kind, total, xml_out, got_tempo, tempo, dyn_total,
                        dyn_names, warnings, {"musicxml": xml_out}, t_start,
                        {"rhythm_fixes": len(rhythm_fixes), "octave_fixes": len(octave_fixes),
                         "quality": qinfo})
        return 0

    stage(W_AUDIO, 0.02, "[3/3] 渲染音频……")
    cmd = [PY, os.path.join(HERE, "score2audio.py"), xml, "-o", args.out,
           "--engine", args.engine]
    if args.mp3:
        cmd.append("--mp3")
    if tempo:
        cmd += ["--tempo", str(tempo)]
    if args.timing != "off":
        cmd += ["--timing", args.timing]

    # 渲染器的进度从 0 开始，这里把它映射到本流程最后一段，进度条才连续。
    # 它的 @@P 行只转成进度，配套的文字行紧接着会作为普通行打出来。
    lo, hi = W_AUDIO
    info: dict = {"rhythm_fixes": len(rhythm_fixes), "octave_fixes": len(octave_fixes),
                  "quality": qinfo}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", bufsize=1)
    assert proc.stdout is not None
    for line in proc.stdout:
        s = line.rstrip("\r\n")
        if not s:
            continue
        m = re.match(r"^@@P ([\d.]+)", s)
        if m:
            emit_progress_only(lo + (hi - lo) * float(m.group(1)))
            continue
        print(s, flush=True)
        md = re.match(r"^时长\s*:\s*([\d.]+)\s*秒", s)
        if md:
            info["duration"] = float(md.group(1))
        me = re.match(r"^音源\s*:\s*(.+)$", s)
        if me:
            info["engine"] = me.group(1).strip()
        mn = re.match(r"^音符\s*:\s*(\d+)", s)
        if mn:
            info["notes"] = int(mn.group(1))
    rc = proc.wait()

    outputs = {}
    for ext in ("mid", "wav", "mp3"):
        p = args.out + "." + ext
        if os.path.exists(p):
            outputs[ext] = p
    stage(W_AUDIO, 1.0, f"      完成，总耗时 {time.time() - t_start:.1f} 秒")

    if args.json_out and rc == 0:
        _write_json(args, src, kind, total, xml, got_tempo, tempo, dyn_total,
                    dyn_names, warnings, outputs, t_start, info)
    return rc


def _write_json(args, src, kind, pages, xml, got_tempo, tempo, dyn_total,
                dyn_names, warnings, outputs, t_start, info: dict) -> None:
    data = {
        "ok": True,
        "input": src,
        "kind": kind,
        "pages": pages,
        "musicxml": xml,
        "tempo": got_tempo or tempo or 0,
        "tempo_source": "谱面" if got_tempo else ("手动" if args.tempo else ("默认" if tempo else "")),
        "dynamics": dyn_total,
        "dynamics_names": list(dict.fromkeys(dyn_names)),
        "warnings": list(dict.fromkeys(warnings)),
        "outputs": outputs,
        "duration": info.get("duration", 0.0),
        "engine": info.get("engine", ""),
        "notes": info.get("notes", 0),
        "rhythm_fixes": info.get("rhythm_fixes", 0),
        "octave_fixes": info.get("octave_fixes", 0),
        "quality": info.get("quality") or {},
        "elapsed": round(time.time() - t_start, 1),
    }
    try:
        os.makedirs(os.path.dirname(args.json_out) or ".", exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        print(f"      提示：结果 JSON 没写成（{exc}）")


if __name__ == "__main__":
    raise SystemExit(main())
