"""任务执行：把界面队列里的文件变成一个个子进程，收进度、收日志、收结果

为什么开子进程而不是 in-process 调用：识谱要跑在另一个 venv（.venv-omr），
只有独立进程才切得过去；顺便崩了也炸不到界面。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import store

ROOT = store.ROOT
SRC = ROOT / "src"
CACHE = store.CACHE_DIR

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp")
PDF_EXT = (".pdf",)
DIRECT_EXT = (".mid", ".midi", ".xml", ".musicxml", ".mxl", ".txt", ".jp", ".jianpu")

KIND_LABEL = {
    ".pdf": "PDF",
    ".png": "图片", ".jpg": "图片", ".jpeg": "图片", ".bmp": "图片",
    ".tif": "图片", ".tiff": "图片", ".webp": "图片",
    ".mid": "MIDI", ".midi": "MIDI",
    ".xml": "谱面", ".musicxml": "谱面", ".mxl": "谱面",
    ".txt": "简谱", ".jp": "简谱", ".jianpu": "简谱",
}


def kind_label(path: Path) -> str:
    return KIND_LABEL.get(path.suffix.lower(), "未知")


def supported(path: Path) -> bool:
    ext = path.suffix.lower()
    return ext in IMAGE_EXT or ext in PDF_EXT or ext in DIRECT_EXT


# --------------------------------------------------------------------------- #
# 任务
# --------------------------------------------------------------------------- #

@dataclass
class Job:
    path: Path
    job_id: str
    status: str = "pending"        # pending / running / done / failed / canceled
    progress: float = 0.0
    message: str = "排队中"
    error: str = ""
    result: dict = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    started: float = 0.0
    elapsed: float = 0.0

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def title(self) -> str:
        return self.path.stem

    @property
    def kind(self) -> str:
        return kind_label(self.path)

    @property
    def size_text(self) -> str:
        try:
            n = self.path.stat().st_size
        except OSError:
            return "—"
        return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.0f} KB"

    @property
    def live(self) -> bool:
        return self.status in ("pending", "running")


@dataclass
class Options:
    tempo_mode: str = "auto"       # auto / manual
    tempo_value: int = 90
    read_marks: bool = True
    keep_wav: bool = False
    xml_only: bool = False
    pdf_pages: str = "all"
    out_dir: Path = store.DEFAULT_OUT


# --------------------------------------------------------------------------- #
# 执行器
# --------------------------------------------------------------------------- #

class Runner:
    """单线程串行跑队列。回调都从工作线程发出，界面侧负责切回主线程。"""

    def __init__(self, emit):
        self._emit = emit                     # emit(kind, payload)
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._cancel = False
        self._queue: list[Job] = []
        self._current: Job | None = None

    # -- 对外 --------------------------------------------------------------- #
    @property
    def busy(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, jobs: list[Job], opts: Options) -> None:
        if self.busy or not jobs:
            return
        self._cancel = False
        self._queue = list(jobs)
        self._thread = threading.Thread(target=self._run_all, args=(opts,),
                                        daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._cancel = True
        with self._lock:
            proc = self._proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        for job in self._queue:
            if job.status == "pending":
                job.status = "canceled"
                job.message = "已取消"
                self._emit("job", job)

    # -- 内部 --------------------------------------------------------------- #
    def _run_all(self, opts: Options) -> None:
        for job in list(self._queue):
            if self._cancel:
                break
            if job.status == "canceled":
                continue
            try:
                self._run_one(job, opts)
            except Exception as exc:                       # noqa: BLE001
                job.status = "failed"
                job.error = f"未预期错误：{exc}"
                job.message = "失败"
                job.progress = 0
                self._emit("job", job)
            if job.status == "failed":
                self._emit("log", ("error", job.error.splitlines()[-1] if job.error else ""))
        self._current = None
        self._emit("idle", None)

    def _run_one(self, job: Job, opts: Options) -> None:
        job.status = "running"
        job.started = time.time()
        job.message = "准备中"
        job.progress = 0.01
        job.log.clear()
        self._current = job
        self._emit("job", job)

        work = CACHE / job.job_id
        work.mkdir(parents=True, exist_ok=True)
        prefix = work / "out"
        cmd = self._build_cmd(job.path, prefix, work, opts)

        self._emit("log", ("cmd", " ".join(f'"{c}"' if " " in c else c for c in cmd)))
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)        # 别让外面的 sitecustomize 干扰子进程

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace",
                                bufsize=1, cwd=str(ROOT), env=env,
                                creationflags=CREATE_NO_WINDOW)
        with self._lock:
            self._proc = proc
        assert proc.stdout is not None

        tail: list[str] = []
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            if not line:
                continue
            m = re.match(r"^@@P\s+([\d.]+)\s*(.*)$", line)
            if m:
                try:
                    job.progress = max(job.progress, float(m.group(1)))
                except ValueError:
                    pass
                if m.group(2):
                    job.message = m.group(2)[:60]
                self._emit("job", job)
                continue
            job.log.append(line)
            if len(job.log) > 800:
                del job.log[:200]
            tail.append(line)
            if len(tail) > 20:
                del tail[0]
            self._emit("log", ("out", line))

        rc = proc.wait()
        with self._lock:
            self._proc = None
        job.elapsed = time.time() - job.started

        if self._cancel:
            job.status = "canceled"
            job.message = "已取消"
            self._emit("job", job)
            return

        if rc != 0:
            job.status = "failed"
            job.progress = 0
            job.error = "\n".join(tail[-12:]) or f"进程退出码 {rc}"
            job.message = "失败"
            self._emit("job", job)
            return

        try:
            result = self._collect(job, prefix, work, opts)
        except Exception as exc:                           # noqa: BLE001
            job.status = "failed"
            job.error = f"收尾失败：{exc}"
            job.message = "失败"
            self._emit("job", job)
            return

        job.status = "done"
        job.progress = 1.0
        job.message = "完成"
        job.result = result
        self._emit("job", job)

    # ---------------------------------------------------------------- #
    def _build_cmd(self, src: Path, prefix: Path, work: Path, opts: Options) -> list[str]:
        py = sys.executable
        ext = src.suffix.lower()
        tempo = int(opts.tempo_value) if opts.tempo_mode == "manual" else 0

        if ext in PDF_EXT or ext in IMAGE_EXT:
            cmd = [py, str(SRC / "omr.py"), str(src), "-o", str(prefix), "--mp3",
                   "--workdir", str(work), "--json-out", str(work / "result.json")]
            if ext in PDF_EXT and opts.pdf_pages and opts.pdf_pages != "all":
                cmd += ["--pages", opts.pdf_pages]
            if not opts.read_marks:
                cmd.append("--no-marks")
            if opts.xml_only:
                cmd.append("--xml-only")
            if tempo:
                cmd += ["--tempo", str(tempo)]
            return cmd

        cmd = [py, str(SRC / "score2audio.py"), str(src), "-o", str(prefix), "--mp3"]
        if tempo:
            cmd += ["--tempo", str(tempo)]
        if not opts.read_marks:
            cmd.append("--no-dynamics")
        return cmd

    def _collect(self, job: Job, prefix: Path, work: Path, opts: Options) -> dict:
        """把成品收进 out/，写元数据，清掉大部头中间文件。"""
        info: dict = {}
        rj = work / "result.json"
        if rj.exists():
            try:
                with open(rj, encoding="utf-8") as f:
                    info = json.load(f)
            except (OSError, ValueError):
                info = {}

        out_dir = Path(opts.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        stem = store.unique_stem(out_dir, job.path.stem, now)

        # 仅生成过渡乐谱模式（图片 / PDF）：把 .musicxml 放到输出文件夹，不写 MP3 / 成品库记录
        if opts.xml_only and job.path.suffix.lower() in (PDF_EXT + IMAGE_EXT):
            xml_src = Path(str(info.get("musicxml") or ""))
            if not xml_src.exists():
                xml_src = prefix.with_suffix(".musicxml")
            if not xml_src.exists():
                raise RuntimeError("没有生成过渡乐谱（.musicxml）")
            dst_xml = out_dir / f"{stem}.musicxml"
            if xml_src.resolve() != dst_xml.resolve():
                shutil.copy2(xml_src, dst_xml)
            for png in list(work.glob("*.png")):
                try:
                    png.unlink()
                except OSError:
                    pass
            return {"mp3": "", "meta": {"title": job.path.stem}, "musicxml": str(dst_xml), "xml_only": True}

        mp3 = prefix.with_suffix(".mp3")
        if not mp3.exists():
            raise RuntimeError("没有生成 MP3（检查渲染步骤的日志）")

        dst = out_dir / f"{stem}.mp3"
        shutil.copy2(mp3, dst)

        meta = {
            "title": job.path.stem,
            "source": str(job.path),
            "source_name": job.path.name,
            "kind": info.get("kind") or job.path.suffix.lower().lstrip("."),
            "created": now.isoformat(timespec="seconds"),
            "pages": info.get("pages") or 1,
            "tempo": info.get("tempo") or 0,
            "tempo_source": info.get("tempo_source") or "",
            "dynamics": info.get("dynamics") or 0,
            "dynamics_names": info.get("dynamics_names") or [],
            "duration": info.get("duration") or 0,
            "engine": info.get("engine") or "",
            "notes": info.get("notes") or 0,
            "warnings": info.get("warnings") or [],
            "elapsed": round(job.elapsed, 1),
            "fx": "auto",
            "job_cache": str(work),
            # 识谱结果的位置：成品库里“导出乐谱文件”就靠它
            "musicxml": info.get("musicxml") or "",
        }
        store.write_meta(out_dir, stem, meta)

        # wav 动辄几十 MB，留着的价值不大；mid 和 musicxml 留着方便对谱。
        # 输入图片副本和 PDF 拆出来的页面 PNG 也一并清掉（原件在你自己那儿）。
        if not opts.keep_wav:
            for ext in (".wav",):
                p = prefix.with_suffix(ext)
                try:
                    if p.exists():
                        p.unlink()
                except OSError:
                    pass
        for png in list(work.glob("*.png")):
            try:
                png.unlink()
            except OSError:
                pass

        return {"mp3": str(dst), "meta": meta, "musicxml": info.get("musicxml", "")}


def open_in_explorer(path: Path | str) -> None:
    """在资源管理器里定位文件；文件不存在就打开它所在的文件夹。"""
    p = Path(path)
    if not p.exists():
        open_folder(p.parent)
        return
    if p.is_dir():
        open_folder(p)
        return
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", str(p)])
    else:                                   # pragma: no cover
        subprocess.Popen(["xdg-open", str(p.parent)])


def open_folder(path: Path | str) -> None:
    p = Path(path)
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    if os.name == "nt":
        os.startfile(str(p))                # noqa: S606
    else:                                   # pragma: no cover
        subprocess.Popen(["xdg-open", str(p)])


def open_file(path: Path | str) -> None:
    p = Path(path)
    if not p.exists():
        return
    if os.name == "nt":
        os.startfile(str(p))                # noqa: S606
    else:                                   # pragma: no cover
        subprocess.Popen(["xdg-open", str(p)])
