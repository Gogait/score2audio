"""谱面转 MP3 —— 图形界面

两个页面：
  转换   拖入 PDF / 图片 / MIDI / MusicXML / 简谱 → 排队 → 一键出 MP3
  成品库 历史记录，可试听、定位、删除单条或全部

界面只用 tkinter（+ tkinterdnd2 提供拖放），不联网、不依赖浏览器。
"""

from __future__ import annotations

import os
import sys
import tkinter as tk
import uuid
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import store
from . import theme as T
from .player import Player
from .runner import (Job, Options, Runner, open_file, open_folder,
                     open_in_explorer, supported)
from .widgets import Btn, Card, DropZone, Link, Pill, Progress, Rule, ScrollFrame

APP_NAME = "谱面转 MP3"
APP_SUB = "五线谱 / 简谱 / PDF → 真实钢琴录音"
VERSION = "2.0"

FILE_TYPES = [
    ("所有支持的谱面", "*.pdf *.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp "
                       "*.mid *.midi *.xml *.musicxml *.mxl *.txt"),
    ("PDF 乐谱", "*.pdf"),
    ("谱面图片", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp"),
    ("MIDI", "*.mid *.midi"),
    ("MusicXML", "*.xml *.musicxml *.mxl"),
    ("简谱文本", "*.txt"),
    ("全部文件", "*.*"),
]

STATUS_STYLE = {
    "pending": ("排队中", T.TEXT_SUB, "#EEF1F5"),
    "running": ("转换中", T.ACCENT, T.ACCENT_SOFT),
    "done": ("已完成", T.OK, T.OK_SOFT),
    "failed": ("失败", T.DANGER, T.DANGER_SOFT),
    "canceled": ("已取消", T.TEXT_MUTED, "#F1F2F5"),
}


# --------------------------------------------------------------------------- #
# 侧栏导航项
# --------------------------------------------------------------------------- #

class NavItem(tk.Frame):
    def __init__(self, master, icon: str, label: str, command):
        super().__init__(master, bg=T.SIDEBAR, cursor="hand2")
        self._command = command
        self._active = False

        self.bar = tk.Frame(self, width=T.px(3), bg=T.SIDEBAR)
        self.bar.pack(side="left", fill="y")
        self.lbl = tk.Label(self, text=f" {icon}   {label}", bg=T.SIDEBAR,
                            fg=T.SIDEBAR_TEXT, font=T.f(10), anchor="w",
                            padx=T.px(13), pady=T.px(9))
        self.lbl.pack(side="left", fill="both", expand=True)

        for w in (self, self.lbl):
            w.bind("<Button-1>", self._click)
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)

    def _click(self, _=None):
        self._command()

    def _enter(self, _=None):
        if not self._active:
            self.configure(bg=T.SIDEBAR_HOVER)
            self.lbl.configure(bg=T.SIDEBAR_HOVER, fg="#D6DCE6")

    def _leave(self, _=None):
        if not self._active:
            self.configure(bg=T.SIDEBAR)
            self.lbl.configure(bg=T.SIDEBAR, fg=T.SIDEBAR_TEXT)

    def set_active(self, on: bool):
        self._active = bool(on)
        if on:
            self.configure(bg=T.SIDEBAR_HOVER)
            self.bar.configure(bg=T.ACCENT)
            self.lbl.configure(bg=T.SIDEBAR_HOVER, fg=T.SIDEBAR_TEXT_ON)
        else:
            self.configure(bg=T.SIDEBAR)
            self.bar.configure(bg=T.SIDEBAR)
            self.lbl.configure(bg=T.SIDEBAR, fg=T.SIDEBAR_TEXT)


# --------------------------------------------------------------------------- #
# 队列行
# --------------------------------------------------------------------------- #

class JobRow(tk.Frame):
    def __init__(self, master, job: Job, on_remove):
        super().__init__(master, bg=T.CARD)
        self.job = job
        self._on_remove = on_remove

        self.columnconfigure(1, weight=1)

        # 类型方块
        self.badge = tk.Label(self, text=job.kind[:4], bg="#EFF2F7", fg=T.TEXT_SUB,
                              font=T.f(8), width=6, pady=T.px(3), bd=0)
        self.badge.grid(row=0, column=0, padx=(T.px(12), T.px(10)), pady=T.px(8),
                        sticky="w")

        self.name = tk.Label(self, text=job.name, bg=T.CARD, fg=T.TEXT,
                             font=T.f(9.5), anchor="w")
        self.name.grid(row=0, column=1, sticky="we")

        self.size = tk.Label(self, text=job.size_text, bg=T.CARD, fg=T.TEXT_MUTED,
                             font=T.f(9), width=8, anchor="e")
        self.size.grid(row=0, column=2, padx=T.px(10))

        self.pill = Pill(self, "排队中", T.TEXT_SUB, "#EEF1F5")
        self.pill.grid(row=0, column=3, padx=T.px(8))

        self.remove = Link(self, "✕", self._remove, color=T.TEXT_MUTED, size=10)
        self.remove.grid(row=0, column=4, padx=(T.px(4), T.px(12)))

        self.bar = Progress(self, height=2, bg=T.CARD)
        self.bar.grid(row=1, column=0, columnspan=5, sticky="we")

    def _remove(self):
        self._on_remove(self.job)

    def refresh(self):
        job = self.job
        text, fg, bg = STATUS_STYLE.get(job.status, STATUS_STYLE["pending"])
        self.pill.set(text, fg, bg)
        if job.status == "running":
            self.bar.set(job.progress)
            self.name.configure(text=job.name)
        elif job.status == "done":
            self.bar.set(1.0)
        elif job.status == "failed":
            self.bar.set(0)
        else:
            self.bar.set(0)
        # 完成后允许移除；运行中不给点
        self.remove.configure(text="✕" if job.status != "running" else "")


# --------------------------------------------------------------------------- #
# 主页
# --------------------------------------------------------------------------- #

class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = store.load_config()
        self.jobs: list[Job] = []
        self.rows: dict[str, JobRow] = {}
        self.items: list[store.Item] = []
        self.page = "convert"
        self._log_pending: list[tuple[str, str]] = []
        self._log_flush_scheduled = False
        self._running = False
        self.player = Player()

        root.title(f"{APP_NAME}  v{VERSION}")
        root.configure(bg=T.BG)
        root.minsize(T.px(880), T.px(660))

        self._place_window()

        self.runner = Runner(self._emit_threadsafe)

        self._build_shell()
        self._build_convert_page()
        self._build_library_page()
        self._build_about_page()
        self.show_page("convert")

        self._setup_dnd()
        self._refresh_library()
        self._update_start_button()

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._tick()

    # ------------------------------------------------------------------ #
    # 窗口
    # ------------------------------------------------------------------ #
    def _place_window(self):
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = min(T.px(1280), int(sw * 0.86))
        h = min(T.px(860), int(sh * 0.88))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - T.px(20))
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _build_shell(self):
        self.sidebar = tk.Frame(self.root, bg=T.SIDEBAR, width=T.px(206))
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = tk.Frame(self.sidebar, bg=T.SIDEBAR)
        brand.pack(fill="x", pady=(T.px(18), T.px(14)), padx=T.px(16))

        tk.Label(brand, text="♪", bg=T.SIDEBAR, fg=T.ACCENT, font=T.f(17, "bold")
                 ).pack(side="left")
        col = tk.Frame(brand, bg=T.SIDEBAR)
        col.pack(side="left", padx=(T.px(8), 0))
        tk.Label(col, text="谱面转 MP3", bg=T.SIDEBAR, fg="#FFFFFF",
                 font=T.f(10.5, "bold"), anchor="w").pack(anchor="w")
        tk.Label(col, text="离线运行 · 无需联网", bg=T.SIDEBAR, fg="#69707F",
                 font=T.f(8), anchor="w").pack(anchor="w")

        self.nav_items: dict[str, NavItem] = {}
        for key, icon, label in (("convert", "⟳", "转换"),
                                 ("library", "▤", "成品库"),
                                 ("about", "?", "关于")):
            item = NavItem(self.sidebar, icon, label,
                           lambda k=key: self.show_page(k))
            item.pack(fill="x", pady=T.px(1))
            self.nav_items[key] = item

        foot = tk.Frame(self.sidebar, bg=T.SIDEBAR)
        foot.pack(side="bottom", fill="x", padx=T.px(16), pady=T.px(14))
        self.sidebar_stat = tk.Label(foot, text="空闲", bg=T.SIDEBAR, fg="#69707F",
                                     font=T.f(8), anchor="w", justify="left")
        self.sidebar_stat.pack(anchor="w")
        tk.Label(foot, text=f"v{VERSION}", bg=T.SIDEBAR, fg="#3C4350",
                 font=T.f(8), anchor="w").pack(anchor="w", pady=(T.px(2), 0))

        self.main = tk.Frame(self.root, bg=T.BG)
        self.main.pack(side="left", fill="both", expand=True)

        self.header = tk.Frame(self.main, bg=T.BG)
        self.header.pack(fill="x", padx=T.px(22), pady=(T.px(16), T.px(10)))
        self.h_title = tk.Label(self.header, text="", bg=T.BG, fg=T.TEXT,
                                font=T.f(16, "bold"), anchor="w")
        self.h_title.pack(anchor="w")
        self.h_sub = tk.Label(self.header, text="", bg=T.BG, fg=T.TEXT_MUTED,
                              font=T.f(9), anchor="w")
        self.h_sub.pack(anchor="w", pady=(T.px(2), 0))

        self.h_actions = tk.Frame(self.header, bg=T.BG)
        self.h_actions.place(relx=1.0, rely=0.5, anchor="e")

        self.body = tk.Frame(self.main, bg=T.BG)
        self.body.pack(fill="both", expand=True, padx=T.px(22), pady=(0, T.px(14)))

    # ------------------------------------------------------------------ #
    # 转换页
    # ------------------------------------------------------------------ #
    def _build_convert_page(self):
        self.page_convert = tk.Frame(self.body, bg=T.BG)

        # --- 投放区 ---
        self.drop = DropZone(self.page_convert, height=150, on_click=self.pick_files)
        self.drop.pack(fill="x")

        inner = tk.Frame(self.drop.content, bg=T.DROP_BG)
        inner.place(relx=0.5, rely=0.5, anchor="center")

        plus = tk.Label(inner, text="＋", bg=T.DROP_BG, fg=T.ACCENT,
                        font=T.f(20, "bold"))
        plus.pack()
        tk.Label(inner, text="把谱子拖到这里，或点击选择文件", bg=T.DROP_BG,
                 fg=T.TEXT, font=T.f(11, "bold")).pack(pady=(T.px(2), T.px(6)))
        tk.Label(inner,
                 text="支持 PDF、PNG / JPG 谱面图片、MIDI、MusicXML、简谱 TXT　·　可一次拖入多个",
                 bg=T.DROP_BG, fg=T.TEXT_MUTED, font=T.f(8.5)).pack()
        self.drop.bind_click(inner)

        # --- 队列 ---
        card = Card(self.page_convert)
        card.pack(fill="both", expand=True, pady=(T.px(12), 0))

        qhead = tk.Frame(card.body, bg=T.CARD)
        qhead.pack(fill="x", padx=T.px(14), pady=(T.px(10), T.px(6)))
        self.q_title = tk.Label(qhead, text="待转换", bg=T.CARD, fg=T.TEXT,
                                font=T.f(10, "bold"))
        self.q_title.pack(side="left")
        self.q_clear = Link(qhead, "清空列表", self.clear_queue, color=T.TEXT_MUTED)
        self.q_clear.pack(side="right")

        Rule(card.body).pack(fill="x")

        self.q_scroll = ScrollFrame(card.body, bg=T.CARD)
        self.q_scroll.pack(fill="both", expand=True)

        self.q_empty = tk.Frame(card.body, bg=T.CARD)
        self.q_empty_title = tk.Label(self.q_empty, text="队列是空的", bg=T.CARD,
                                      fg=T.TEXT_MUTED, font=T.f(9.5))
        self.q_empty_title.pack(pady=(0, T.px(3)))
        self.q_empty_sub = tk.Label(self.q_empty,
                                    text="拖入谱面后会出现在这里，按顺序逐个转换",
                                    bg=T.CARD, fg="#AEB5C1", font=T.f(8.5))
        self.q_empty_sub.pack()
        self.q_empty_link = Link(self.q_empty, "去成品库看看 ›",
                                 lambda: self.show_page("library"),
                                 color=T.ACCENT, size=9)

        # --- 底栏：参数 + 按钮 ---
        bar = tk.Frame(self.page_convert, bg=T.BG)
        bar.pack(fill="x", pady=(T.px(12), 0))

        left = tk.Frame(bar, bg=T.BG)
        left.pack(side="left", fill="x", expand=True)

        row1 = tk.Frame(left, bg=T.BG)
        row1.pack(anchor="w")

        tk.Label(row1, text="速度", bg=T.BG, fg=T.TEXT_SUB, font=T.f(9)
                 ).pack(side="left")
        self.tempo_mode = ttk.Combobox(row1, state="readonly", width=8,
                                       values=("自动识别", "手动指定"))
        self.tempo_mode.set("自动识别" if self.cfg.get("tempo_mode") != "manual" else "手动指定")
        self.tempo_mode.pack(side="left", padx=(T.px(6), T.px(6)))
        self.tempo_mode.bind("<<ComboboxSelected>>", lambda e: self._on_tempo_mode())

        self.tempo_var = tk.StringVar(value=str(self.cfg.get("tempo_value") or 90))
        self.tempo_entry = ttk.Entry(row1, textvariable=self.tempo_var, width=5,
                                     justify="center")
        self.tempo_entry.pack(side="left")
        tk.Label(row1, text="BPM", bg=T.BG, fg=T.TEXT_MUTED, font=T.f(8.5)
                 ).pack(side="left", padx=(T.px(4), T.px(16)))

        self.pages_lbl = tk.Label(row1, text="PDF 页", bg=T.BG, fg=T.TEXT_SUB,
                                  font=T.f(9))
        self.pages_lbl.pack(side="left")
        self.pages_var = tk.StringVar(value=str(self.cfg.get("pdf_pages") or "all"))
        self.pages_entry = ttk.Entry(row1, textvariable=self.pages_var, width=8,
                                     justify="center")
        self.pages_entry.pack(side="left", padx=(T.px(6), T.px(2)))
        tk.Label(row1, text="如 1-3 / all", bg=T.BG, fg=T.TEXT_MUTED,
                 font=T.f(8)).pack(side="left", padx=(0, T.px(14)))

        row2 = tk.Frame(left, bg=T.BG)
        row2.pack(anchor="w", pady=(T.px(8), 0))
        self.marks_var = tk.BooleanVar(value=bool(self.cfg.get("read_marks", True)))
        ttk.Checkbutton(row2, text="识别力度与速度记号", variable=self.marks_var,
                        command=self._save_cfg).pack(side="left")
        self.wav_var = tk.BooleanVar(value=bool(self.cfg.get("keep_wav", False)))
        ttk.Checkbutton(row2, text="保留 WAV 无损文件", variable=self.wav_var,
                        command=self._save_cfg).pack(side="left", padx=(T.px(14), 0))
        self.xml_only_var = tk.BooleanVar(value=bool(self.cfg.get("xml_only", False)))
        ttk.Checkbutton(row2, text="仅生成过渡乐谱 (.musicxml)", variable=self.xml_only_var,
                        command=self._save_cfg).pack(side="left", padx=(T.px(14), 0))

        right = tk.Frame(bar, bg=T.BG)
        right.pack(side="right")
        self.btn_start = Btn(right, "开始转换", self.toggle_run, kind="primary",
                             size=10.5, padx=26, pady=11)
        self.btn_start.pack()

        # --- 进度 + 日志 ---
        status = tk.Frame(self.page_convert, bg=T.BG)
        status.pack(fill="x", pady=(T.px(10), T.px(6)))
        self.progress = Progress(status, height=4, bg=T.BG)
        self.progress.pack(fill="x")
        self.status_lbl = tk.Label(status, text="准备就绪", bg=T.BG, fg=T.TEXT_MUTED,
                                   font=T.f(8.5), anchor="w")
        self.status_lbl.pack(anchor="w", pady=(T.px(4), 0))

        logbox = tk.Frame(self.page_convert, bg="#12161E")
        logbox.pack(fill="x")
        loghead = tk.Frame(logbox, bg="#12161E")
        loghead.pack(fill="x", padx=T.px(10), pady=(T.px(4), 0))
        tk.Label(loghead, text="运行日志", bg="#12161E", fg="#5D6879",
                 font=T.f(8)).pack(side="left")
        Link(loghead, "清空", self._clear_log, color="#5D6879", size=8,
             bg="#12161E").pack(side="right")

        wrap = tk.Frame(logbox, bg="#12161E")
        wrap.pack(fill="both", expand=True, padx=T.px(10), pady=(0, T.px(8)))
        self.log_text = tk.Text(wrap, height=5, bg="#12161E", fg="#AEB8C8",
                                insertbackground="#AEB8C8", font=T.fm(8.5),
                                bd=0, highlightthickness=0, wrap="none",
                                padx=T.px(10), pady=T.px(6), state="disabled")
        self.log_text.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.log_text.yview)
        sb.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=sb.set)
        self.log_text.tag_configure("cmd", foreground="#5D6879")
        self.log_text.tag_configure("error", foreground="#F08A8A")
        self.log_text.tag_configure("ok", foreground="#7FD3A5")
        self.log_text.tag_configure("head", foreground="#7FA8F0")

    # ------------------------------------------------------------------ #
    # 成品库
    # ------------------------------------------------------------------ #
    def _build_library_page(self):
        self.page_library = tk.Frame(self.body, bg=T.BG)

        toolbar = tk.Frame(self.page_library, bg=T.BG)
        toolbar.pack(fill="x", pady=(0, T.px(10)))

        self.search_var = tk.StringVar()
        entry = ttk.Entry(toolbar, textvariable=self.search_var, width=28)
        entry.pack(side="left")
        self.search_var.trace_add("write", lambda *_: self._refresh_library_table())
        tk.Label(toolbar, text="搜索曲名或来源", bg=T.BG, fg=T.TEXT_MUTED,
                 font=T.f(8.5)).pack(side="left", padx=T.px(8))

        self.btn_clear_all = Btn(toolbar, "清空全部", self.clear_library, kind="danger",
                                 size=9, padx=12, pady=6)
        self.btn_clear_all.pack(side="right")
        self.btn_del = Btn(toolbar, "删除选中", self.delete_selected, kind="secondary",
                           size=9, padx=12, pady=6, border=True)
        self.btn_del.pack(side="right", padx=(0, T.px(8)))
        self.btn_export = Btn(toolbar, "导出乐谱文件", self.export_musicxml,
                              kind="secondary", size=9, padx=12, pady=6, border=True)
        self.btn_export.pack(side="right", padx=(0, T.px(8)))
        Btn(toolbar, "刷新", self._refresh_library, kind="ghost", size=9,
            padx=12, pady=6).pack(side="right", padx=(0, T.px(8)))

        card = Card(self.page_library)
        card.pack(fill="both", expand=True)

        cols = ("title", "source", "dur", "tempo", "size", "time")
        self.tree = ttk.Treeview(card.body, columns=cols, show="headings",
                                 style="Lib.Treeview", selectmode="extended")
        heads = {"title": ("曲名", 220), "source": ("来源文件", 190),
                 "dur": ("时长", 70), "tempo": ("速度", 60),
                 "size": ("大小", 80), "time": ("生成时间", 100)}
        for c in cols:
            text, width = heads[c]
            self.tree.heading(c, text=text, anchor="w")
            anchor = "w" if c in ("title", "source") else "center"
            self.tree.column(c, width=T.px(width), minwidth=T.px(50), anchor=anchor,
                             stretch=c in ("title", "source"))

        vs = ttk.Scrollbar(card.body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)

        self.tree.tag_configure("odd", background=T.CARD_ALT)
        self.tree.tag_configure("orphan", foreground="#B0B6C1")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._on_select_item())
        self.tree.bind("<Double-1>", lambda e: self.play_selected())

        # 空状态
        self.lib_empty = tk.Frame(card.body, bg=T.CARD)
        self.lib_empty_placeholder = None

        # 底部详情条
        foot = tk.Frame(self.page_library, bg=T.BG)
        foot.pack(fill="x", pady=(T.px(10), 0))

        self.lib_detail = tk.Label(foot, text="选中一首查看详情", bg=T.BG,
                                   fg=T.TEXT_MUTED, font=T.f(8.5), anchor="w")
        self.lib_detail.pack(side="left")

        self.btn_play = Btn(foot, "▶  试听", self.toggle_play, kind="secondary",
                            size=9, padx=12, pady=6, border=True, width=7)
        self.btn_play.pack(side="right")
        Btn(foot, "打开位置", self.reveal_selected, kind="ghost", size=9,
            padx=12, pady=6).pack(side="right", padx=(0, T.px(6)))
        Btn(foot, "打开文件夹", lambda: open_folder(self.cfg["out_dir"]), kind="ghost",
            size=9, padx=12, pady=6).pack(side="right", padx=(0, T.px(6)))

    # ------------------------------------------------------------------ #
    # 关于
    # ------------------------------------------------------------------ #
    def _build_about_page(self):
        self.page_about = tk.Frame(self.body, bg=T.BG)
        card = Card(self.page_about)
        card.pack(fill="both", expand=True)
        sc = ScrollFrame(card.body, bg=T.CARD, pad=T.px(26))
        sc.pack(fill="both", expand=True)
        body = tk.Frame(sc.inner, bg=T.CARD)
        body.pack(fill="both", expand=True, pady=T.px(8))

        tk.Label(body, text="这个程序做什么", bg=T.CARD, fg=T.TEXT,
                 font=T.f(12, "bold"), anchor="w").pack(anchor="w")
        tk.Label(body, justify="left", anchor="w", bg=T.CARD, fg=T.TEXT_SUB,
                 font=T.f(9.5), wraplength=T.px(660),
                 text=("把谱面变成钢琴录音。五线谱图片和 PDF 用 homr 做光学识别，"
                       "MIDI / MusicXML / 简谱文本直接解析；力度记号和速度标记会"
                       "单独再认一遍，然后交给 Salamander 三角钢琴采样库渲染成 "
                       "WAV 和 MP3。全程在本机运行，不联网。")
                 ).pack(anchor="w", pady=(T.px(6), T.px(16)))

        tk.Label(body, text="支持的输入", bg=T.CARD, fg=T.TEXT,
                 font=T.f(12, "bold"), anchor="w").pack(anchor="w")
        grid = tk.Frame(body, bg=T.CARD)
        grid.pack(anchor="w", pady=(T.px(6), T.px(16)))
        rows = [
            ("PDF", "多页乐谱，逐页识别后自动拼接（可指定页范围）"),
            ("PNG / JPG / BMP / TIF / WEBP", "扫描件、拍照、截图都行，宽度 2000~3000 像素最准"),
            ("MIDI / MusicXML", "本来就是数字谱，识别零误差"),
            ("TXT 简谱", "本项目的简谱语法，见 README"),
        ]
        for i, (a, b) in enumerate(rows):
            tk.Label(grid, text=a, bg=T.CARD, fg=T.TEXT, font=T.f(9.5, "bold"),
                     anchor="w", width=26).grid(row=i, column=0, sticky="w",
                                                pady=T.px(2))
            tk.Label(grid, text=b, bg=T.CARD, fg=T.TEXT_SUB, font=T.f(9),
                     anchor="w").grid(row=i, column=1, sticky="w", pady=T.px(2))

        tk.Label(body, text="做不到的", bg=T.CARD, fg=T.TEXT,
                 font=T.f(12, "bold"), anchor="w").pack(anchor="w")
        tk.Label(body, justify="left", anchor="w", bg=T.CARD, fg=T.TEXT_SUB,
                 font=T.f(9.5), wraplength=T.px(660),
                 text=("渐强渐弱（crescendo）、变速（rit./accel.）、反复记号的语义、"
                       "装饰音。识别也不是 100% 准，重要谱子建议在 MuseScore 里"
                       "对一遍——中间产物里的 .musicxml 可以直接用 MuseScore 打开。")
                 ).pack(anchor="w", pady=(T.px(6), T.px(16)))

        tk.Label(body, text="文件在哪", bg=T.CARD, fg=T.TEXT,
                 font=T.f(12, "bold"), anchor="w").pack(anchor="w")
        out_dir = Path(self.cfg["out_dir"])
        tk.Label(body, justify="left", anchor="w", bg=T.CARD, fg=T.TEXT_SUB,
                 font=T.f(9.5), wraplength=T.px(660),
                 text=(f"成品 MP3 都在 {out_dir} 里，每首配一个同名 .json 记录"
                       f"来源和参数。中间产物（MusicXML、MIDI、日志）在 cache 里，"
                       f"可以在成品库里一键清空。")
                 ).pack(anchor="w", pady=(T.px(6), T.px(16)))

        Btn(body, "打开成品文件夹", lambda: open_folder(out_dir),
            kind="secondary", size=9.5, padx=14, pady=8, border=True).pack(anchor="w")

        Rule(body).pack(fill="x", pady=T.px(18))

        tk.Label(body, text="中间文件", bg=T.CARD, fg=T.TEXT,
                 font=T.f(12, "bold"), anchor="w").pack(anchor="w")
        self.cache_lbl = tk.Label(body, bg=T.CARD, fg=T.TEXT_SUB, font=T.f(9.5),
                                  anchor="w", justify="left", wraplength=T.px(660),
                                  text="—")
        self.cache_lbl.pack(anchor="w", pady=(T.px(6), T.px(10)))

        row = tk.Frame(body, bg=T.CARD)
        row.pack(anchor="w")
        Btn(row, "清理中间文件", self.clear_cache, kind="secondary", size=9.5,
            padx=14, pady=8, border=True).pack(side="left")
        tk.Label(row, text="不影响已生成的 MP3", bg=T.CARD, fg=T.TEXT_MUTED,
                 font=T.f(8.5)).pack(side="left", padx=T.px(10))

    def _refresh_cache_label(self):
        size = store.cache_size()
        n = len(list(store.CACHE_DIR.glob("*/"))) if store.CACHE_DIR.exists() else 0
        if size >= 1024 * 1024:
            text = f"cache 目录里现在有 {size / 1024 / 1024:.1f} MB，来自 {n} 次转换。"
        else:
            text = f"cache 目录里现在有 {size / 1024:.0f} KB，来自 {n} 次转换。"
        self.cache_lbl.configure(
            text=text + "里面是每次识别出的 MusicXML、MIDI 和日志——想在 MuseScore "
                        "里改错音时要靠它们，改完就没用了，可以随手清掉。")

    def clear_cache(self):
        if self._running:
            messagebox.showinfo("正在转换", "等当前任务结束再清理。")
            return
        errors = store.clear_cache()
        self._refresh_cache_label()
        if errors:
            messagebox.showerror("有文件没删掉", "\n".join(errors[:6]))
        else:
            self._log("ok", "中间文件已清理")

    # ------------------------------------------------------------------ #
    # 页面切换
    # ------------------------------------------------------------------ #
    def show_page(self, key: str):
        self.page = key
        for k, item in self.nav_items.items():
            item.set_active(k == key)
        for p in (self.page_convert, self.page_library, self.page_about):
            p.pack_forget()
        for w in self.h_actions.winfo_children():
            w.destroy()

        if key == "convert":
            self.h_title.configure(text="转换")
            self.h_sub.configure(text=APP_SUB)
            self.page_convert.pack(fill="both", expand=True)
            self._update_header_actions()
        elif key == "library":
            self.h_title.configure(text="成品库")
            self.page_library.pack(fill="both", expand=True)
            self._refresh_library()
        else:
            self.h_title.configure(text="关于")
            self.h_sub.configure(text="能力边界、支持格式、文件位置")
            self.page_about.pack(fill="both", expand=True)
            self._refresh_cache_label()

    def _update_header_actions(self):
        for w in self.h_actions.winfo_children():
            w.destroy()
        Btn(self.h_actions, "打开成品文件夹",
            lambda: open_folder(self.cfg["out_dir"]),
            kind="secondary", size=9, padx=11, pady=6, border=True).pack()

    # ------------------------------------------------------------------ #
    # 文件入队
    # ------------------------------------------------------------------ #
    def pick_files(self):
        paths = filedialog.askopenfilenames(title="选择谱面文件", filetypes=FILE_TYPES)
        if paths:
            self.add_paths([Path(p) for p in paths])

    def add_paths(self, paths: list[Path]):
        added = 0
        skipped: list[str] = []
        for p in paths:
            if p.is_dir():
                for child in sorted(p.iterdir()):
                    if child.is_file() and supported(child):
                        if self._enqueue(child):
                            added += 1
                continue
            if not p.is_file():
                continue
            if not supported(p):
                skipped.append(p.name)
                continue
            if self._enqueue(p):
                added += 1

        if added:
            self.q_empty.place_forget()
            self._update_queue_header()
            self._update_start_button()
            self._log("ok", f"已加入 {added} 个文件")
        if skipped:
            self._log("error", "跳过不认识的文件：" + "、".join(skipped[:4])
                      + ("…" if len(skipped) > 4 else ""))

    def _enqueue(self, path: Path) -> bool:
        key = os.path.normcase(os.path.abspath(path))
        if any(os.path.normcase(os.path.abspath(j.path)) == key and j.live
               for j in self.jobs):
            return False
        job = Job(path=path, job_id=uuid.uuid4().hex[:10])
        self.jobs.append(job)
        row = JobRow(self.q_scroll.inner, job, self.remove_job)
        row.pack(fill="x")
        Rule(self.q_scroll.inner, color="#F0F2F6").pack(fill="x")
        self.rows[job.job_id] = row
        return True

    def remove_job(self, job: Job):
        if job.status == "running":
            return
        row = self.rows.pop(job.job_id, None)
        if row:
            nxt = row.winfo_nextsibling() if hasattr(row, "winfo_nextsibling") else None
            row.destroy()
        for i, j in enumerate(list(self.jobs)):
            if j.job_id == job.job_id:
                del self.jobs[i]
                break
        self._rebuild_queue_ui()
        self._update_start_button()

    def _rebuild_queue_ui(self):
        for child in self.q_scroll.inner.winfo_children():
            if child is not self.q_empty:
                child.destroy()
        self.rows.clear()
        if not self.jobs:
            self._reset_empty()
            self.q_empty.place(relx=0.5, rely=0.46, anchor="center")
        else:
            self.q_empty.place_forget()
            for job in self.jobs:
                row = JobRow(self.q_scroll.inner, job, self.remove_job)
                row.pack(fill="x")
                Rule(self.q_scroll.inner, color="#F0F2F6").pack(fill="x")
                self.rows[job.job_id] = row
                row.refresh()
        self._update_queue_header()

    def clear_queue(self):
        if self._running:
            messagebox.showinfo("正在转换", "先等当前任务结束，或点“取消”。")
            return
        self.jobs.clear()
        self._rebuild_queue_ui()
        self._update_start_button()
        self.status_lbl.configure(text="准备就绪", fg=T.TEXT_MUTED)

    def _update_queue_header(self):
        n = len(self.jobs)
        done = sum(1 for j in self.jobs if j.status == "done")
        text = "待转换"
        if n:
            text = f"待转换 · {n} 个"
            if done:
                text = f"待转换 · {n} 个（{done} 已完成）"
        self.q_title.configure(text=text)

    # ------------------------------------------------------------------ #
    # 参数 / 配置
    # ------------------------------------------------------------------ #
    def _on_tempo_mode(self):
        manual = self.tempo_mode.get() == "手动指定"
        self.tempo_entry.configure(state="normal" if manual else "disabled")
        self._save_cfg()

    def _save_cfg(self):
        self.cfg["tempo_mode"] = "manual" if self.tempo_mode.get() == "手动指定" else "auto"
        try:
            self.cfg["tempo_value"] = max(20, min(300, int(float(self.tempo_var.get()))))
        except (TypeError, ValueError):
            pass
        self.cfg["read_marks"] = bool(self.marks_var.get())
        self.cfg["keep_wav"] = bool(self.wav_var.get())
        self.cfg["xml_only"] = bool(self.xml_only_var.get())
        self.cfg["pdf_pages"] = self.pages_var.get().strip() or "all"
        store.save_config(self.cfg)

    def _options(self) -> Options:
        self._save_cfg()
        return Options(
            tempo_mode=self.cfg["tempo_mode"],
            tempo_value=int(self.cfg["tempo_value"]),
            read_marks=bool(self.cfg["read_marks"]),
            keep_wav=bool(self.cfg["keep_wav"]),
            xml_only=bool(self.cfg["xml_only"]),
            pdf_pages=str(self.cfg["pdf_pages"]),
            out_dir=Path(self.cfg["out_dir"]),
        )

    # ------------------------------------------------------------------ #
    # 运行
    # ------------------------------------------------------------------ #
    def toggle_run(self):
        if self._running:
            self.runner.cancel()
            self.btn_start.set_text("正在停止…")
            self.btn_start.set_enabled(False)
            return
        todo = [j for j in self.jobs if j.status in ("pending", "failed", "canceled")]
        if not todo:
            messagebox.showinfo("没有任务", "先拖入谱面文件。")
            return
        for j in todo:
            j.status = "pending"
            j.progress = 0
            j.message = "排队中"
            j.error = ""
            self._refresh_row(j)

        Path(self.cfg["out_dir"]).mkdir(parents=True, exist_ok=True)
        self._running = True
        self.btn_start.set_text("取消")
        self.btn_start.set_kind("danger")
        self.progress.set(0)
        self._log("head", f"开始转换 {len(todo)} 个文件")
        self.runner.start(todo, self._options())
        self.sidebar_stat.configure(text="转换中…")

    def _update_start_button(self):
        if self._running:
            return
        n = sum(1 for j in self.jobs if j.status in ("pending", "failed", "canceled"))
        self.btn_start.set_text(f"开始转换{f'（{n}）' if n else ''}")
        self.btn_start.set_enabled(n > 0)

    def _refresh_row(self, job: Job):
        row = self.rows.get(job.job_id)
        if row:
            row.refresh()

    # ------------------------------------------------------------------ #
    # 线程 → 主线程
    # ------------------------------------------------------------------ #
    def _emit_threadsafe(self, kind: str, payload):
        try:
            self.root.after(0, self._on_event, kind, payload)
        except (tk.TclError, RuntimeError):
            pass

    def _on_event(self, kind: str, payload):
        if kind == "log":
            tag, text = payload
            self._log(tag, text)
        elif kind == "job":
            job: Job = payload
            self._refresh_row(job)
            self._update_queue_header()
            total = len([j for j in self.jobs if j.live])
            done = len([j for j in self.jobs if j.status in ("done", "failed", "canceled")])
            if job.status == "running":
                self.progress.set(job.progress * 0.99)
                self.status_lbl.configure(
                    text=f"{job.name} · {job.message}", fg=T.TEXT_SUB)
            elif job.status == "done":
                if job.result.get("xml_only"):
                    xml_name = Path(job.result.get("musicxml", "")).name
                    self._log("ok", f"✓ {job.name} → 过渡乐谱 {xml_name}（已放进 out/，可用 MuseScore 改完后拖回来生成音频）")
                else:
                    self._log("ok", f"✓ {job.name} → {Path(job.result.get('mp3', '')).name}")
            elif job.status == "failed":
                self.status_lbl.configure(text=f"{job.name} 失败", fg=T.DANGER)
        elif kind == "idle":
            self._finish_run()

    def _finish_run(self):
        self._running = False
        self.btn_start.set_kind("primary")
        self.btn_start.set_enabled(True)
        self._update_start_button()

        done = sum(1 for j in self.jobs if j.status == "done")
        failed = sum(1 for j in self.jobs if j.status == "failed")
        canceled = sum(1 for j in self.jobs if j.status == "canceled")
        self.progress.set(1.0 if done and not failed else 0)
        bits = []
        if done:
            bits.append(f"完成 {done}")
        if failed:
            bits.append(f"失败 {failed}")
        if canceled:
            bits.append(f"取消 {canceled}")
        self.status_lbl.configure(
            text="结束：" + " · ".join(bits) if bits else "已停止",
            fg=T.OK if done and not failed else T.TEXT_SUB)
        self.sidebar_stat.configure(text="空闲" if not bits else " · ".join(bits))

        done_jobs = [j for j in self.jobs if j.status == "done"]
        xml_only_done = bool(done_jobs) and all(j.result.get("xml_only") for j in done_jobs)
        # 成功的从队列里清掉，只留失败的，方便重试
        keep = [j for j in self.jobs if j.status != "done"]
        if len(keep) != len(self.jobs):
            self.jobs = keep
            self._rebuild_queue_ui()
        if not self.jobs and done:
            if xml_only_done:
                self.q_empty_title.configure(
                    text="过渡乐谱已生成（未生成音频），可在 out 文件夹查看 .musicxml",
                    fg=T.TEXT_SUB)
                self.q_empty_sub.configure(
                    text="用 MuseScore 改好并保存后，拖回上方虚线框即可直接生成音频")
                self.q_empty_link.pack_forget()
            else:
                self.q_empty_title.configure(text="转换完成，成品已放进成品库", fg=T.TEXT_SUB)
                self.q_empty_sub.configure(text="MP3 都在成品文件夹里，可以试听、定位、删除")
                self.q_empty_link.pack(pady=(T.px(2), 0))
        elif self.jobs:
            self._reset_empty()
        self._update_start_button()
        self._refresh_library()

    def _reset_empty(self):
        self.q_empty_title.configure(text="队列是空的", fg=T.TEXT_MUTED)
        self.q_empty_sub.configure(text="拖入谱面后会出现在这里，按顺序逐个转换")
        self.q_empty_link.pack_forget()

    # ------------------------------------------------------------------ #
    # 日志
    # ------------------------------------------------------------------ #
    def _log(self, tag: str, text: str):
        self._log_pending.append((tag, text))
        if not self._log_flush_scheduled:
            self._log_flush_scheduled = True
            self.root.after(90, self._flush_log)

    def _flush_log(self):
        self._log_flush_scheduled = False
        if not self._log_pending:
            return
        lines, self._log_pending = self._log_pending, []
        self.log_text.configure(state="normal")
        for tag, text in lines:
            if tag == "cmd":
                continue                    # 命令行太长太吵，只留在内存里
            self.log_text.insert("end", text + "\n", tag)
        # 只留最近 400 行
        if int(self.log_text.index("end-1c").split(".")[0]) > 400:
            self.log_text.delete("1.0", "120.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    # ------------------------------------------------------------------ #
    # 成品库
    # ------------------------------------------------------------------ #
    def _refresh_library(self):
        self.items = store.load_items(Path(self.cfg["out_dir"]))
        self._refresh_library_table()
        total_mb = sum(it.mp3.stat().st_size for it in self.items
                       if it.mp3.exists()) / 1024 / 1024 if self.items else 0
        if self.page == "library":
            self.h_sub.configure(
                text=f"{len(self.items)} 首 · 共 {total_mb:.1f} MB · {self.cfg['out_dir']}"
                if self.items else "还没有成品，去转换页拖一份谱子进来")
        self.nav_items["library"].lbl.configure(
            text=f" ▤   成品库" + (f"  {len(self.items)}" if self.items else ""))

    def _refresh_library_table(self):
        q = self.search_var.get().strip().lower()
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        shown = 0
        for idx, it in enumerate(self.items):
            if q and q not in it.title.lower() and q not in it.source_name.lower():
                continue
            tags = []
            if idx % 2:
                tags.append("odd")
            if it.orphan:
                tags.append("orphan")
            self.tree.insert("", "end", iid=str(idx), tags=tuple(tags),
                             values=(it.title, it.source_name, it.duration_text,
                                     it.tempo_text, it.size_text, it.created_time))
            shown += 1
        if not shown:
            hint = "没有匹配的成品" if q else "成品库是空的"
            if not self.search_var.get() and not self.items:
                hint = "成品库是空的 · 转换完成后 MP3 会自动出现在这里"
            self.lib_detail.configure(text=hint)
        self._update_lib_buttons()

    def _update_lib_buttons(self):
        sel = self.tree.selection()
        self.btn_del.set_enabled(bool(sel))
        self.btn_play.set_enabled(len(sel) == 1)

    def _selected_items(self) -> list[store.Item]:
        out = []
        for iid in self.tree.selection():
            try:
                out.append(self.items[int(iid)])
            except (ValueError, IndexError):
                pass
        return out

    def _on_select_item(self):
        self._update_lib_buttons()
        sel = self._selected_items()
        if len(sel) == 1:
            it = sel[0]
            extra = it.detail
            state = "（音频文件已不在）" if it.orphan else ""
            self.lib_detail.configure(
                text=f"{it.title} · {it.created_time} · {it.duration_text} "
                     f"{extra} {state}".strip(), fg=T.TEXT_SUB)
        elif len(sel) > 1:
            self.lib_detail.configure(text=f"已选 {len(sel)} 首", fg=T.TEXT_SUB)
        else:
            self.lib_detail.configure(text="选中一首查看详情", fg=T.TEXT_MUTED)

    def delete_selected(self):
        sel = self._selected_items()
        if not sel:
            return
        names = "、".join(it.title for it in sel[:3])
        more = f" 等 {len(sel)} 首" if len(sel) > 3 else ""
        if not messagebox.askyesno(
                "删除成品",
                f"确定删除「{names}」{more}？\n\nMP3 和记录会一起删掉，不能撤销。",
                icon="warning", default="no"):
            return
        self.player.stop()
        errors: list[str] = []
        for it in sel:
            errors += store.delete_item(it)
        self._refresh_library()
        if errors:
            messagebox.showerror("部分文件没删掉", "\n".join(errors[:6]))
        else:
            self._log("ok", f"已删除 {len(sel)} 首")

    def clear_library(self):
        n = len(self.items)
        if not n:
            messagebox.showinfo("成品库是空的", "没有可删除的内容。")
            return
        if not messagebox.askyesno(
                "清空成品库",
                f"确定删除全部 {n} 首成品？\n\n"
                f"目录：{self.cfg['out_dir']}\n"
                "MP3 和对应记录都会被删除，不能撤销。",
                icon="warning", default="no"):
            return
        self.player.stop()
        errors = store.clear_dir(Path(self.cfg["out_dir"]))
        self._refresh_library()
        if errors:
            messagebox.showerror("部分文件没删掉", "\n".join(errors[:6]))
        else:
            self._log("ok", f"成品库已清空（{n} 首）")

    def play_selected(self):
        sel = self._selected_items()
        if len(sel) != 1:
            return
        it = sel[0]
        if it.orphan:
            messagebox.showwarning("文件不在了", "这首的 MP3 已经被删除或移动。")
            return
        self.toggle_play()

    def toggle_play(self):
        sel = self._selected_items()
        if len(sel) != 1:
            return
        it = sel[0]
        if self.player.current == str(it.mp3) and self.player.playing:
            self.player.stop()
            self.btn_play.set_text("▶  试听")
            return
        ok = self.player.play(it.mp3)
        if ok:
            self.btn_play.set_text("■  停止")
            self.lib_detail.configure(text=f"正在播放：{it.title}", fg=T.ACCENT)
        else:
            open_file(it.mp3)

    def export_musicxml(self):
        """把识别出来的 MusicXML 另存到用户指定的位置，方便拿去 MuseScore 改。"""
        sel = self._selected_items()
        if not sel:
            messagebox.showinfo("还没选", "先在列表里选中一首（按住 Ctrl 可以多选）。")
            return

        found, missing = [], []
        for it in sel:
            src = store.find_musicxml(it)
            if src and src.exists():
                found.append((it, src))
            else:
                missing.append(it.title)

        if not found:
            messagebox.showwarning(
                "找不到乐谱文件",
                "这首的识别结果不在缓存里了。\n\n"
                "常见原因：清过缓存，或者是直接拖 MusicXML 进来的（本来就没有识谱这一步）。\n"
                "重新转换一次这张谱，再来导出就行。")
            return

        if len(found) == 1:
            it, src = found[0]
            dst = filedialog.asksaveasfilename(
                title="保存识谱结果",
                defaultextension=".musicxml",
                initialfile=f"{it.title}.musicxml",
                initialdir=str(Path(self.cfg["out_dir"])),
                filetypes=[("MusicXML 乐谱", "*.musicxml"), ("所有文件", "*.*")])
            if not dst:
                return
            try:
                import shutil
                shutil.copy2(src, dst)
            except OSError as exc:
                messagebox.showerror("保存失败", str(exc))
                return
            self._log("ok", f"已导出乐谱：{dst}")
            messagebox.showinfo(
                "导出完成",
                f"已保存到：\n{dst}\n\n"
                "用 MuseScore 打开改完、另存为 MusicXML，再拖回这个界面就能重新出音频。")
        else:
            d = filedialog.askdirectory(title="选一个文件夹存放这些乐谱")
            if not d:
                return
            import shutil
            okn = 0
            for it, src in found:
                try:
                    shutil.copy2(src, Path(d) / f"{it.title}.musicxml")
                    okn += 1
                except OSError:
                    pass
            self._log("ok", f"已导出 {okn} 个乐谱到 {d}")
            if missing:
                messagebox.showwarning("部分没导出", "以下成品找不到乐谱文件：\n" + "\n".join(missing))

    def reveal_selected(self):
        sel = self._selected_items()
        if len(sel) == 1:
            open_in_explorer(sel[0].mp3)
        else:
            open_folder(self.cfg["out_dir"])

    # ------------------------------------------------------------------ #
    # 拖放
    # ------------------------------------------------------------------ #
    def _setup_dnd(self):
        try:
            from tkinterdnd2 import DND_FILES
        except ImportError:
            self._log("error", "缺少 tkinterdnd2，拖放不可用；点击虚线框也能选文件")
            return
        def register(widget):
            # 投放区里叠着 Frame / Label，只注册 Canvas 的话鼠标压在上面就收不到
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)
                widget.dnd_bind("<<DropEnter>>", lambda e: self.drop.set_hot(True))
                widget.dnd_bind("<<DropLeave>>", lambda e: self.drop.set_hot(False))
            except (tk.TclError, AttributeError):
                pass
            for child in widget.winfo_children():
                register(child)

        try:
            register(self.drop)
            self._log("ok", "拖放已就绪：把谱面拖进虚线框即可")
        except tk.TclError as exc:
            self._log("error", f"拖放初始化失败：{exc}")

    def _on_drop(self, event):
        self.drop.set_hot(False)
        try:
            paths = [Path(p) for p in self.root.tk.splitlist(event.data)]
        except tk.TclError:
            paths = [Path(event.data)]
        self.add_paths(paths)

    # ------------------------------------------------------------------ #
    # 心跳 / 关闭
    # ------------------------------------------------------------------ #
    def _tick(self):
        # 播放器状态回落（MCI 播完不会通知，靠轮询）
        if self.player.current and not self.player.playing:
            if self.btn_play.winfo_exists() and self.btn_play.cget("text").startswith("■"):
                self.btn_play.set_text("▶  试听")
        self.root.after(600, self._tick)

    def _on_close(self):
        if self._running:
            if not messagebox.askyesno("正在转换", "还有任务在跑，确定退出？"):
                return
            self.runner.cancel()
        self._save_cfg()
        self.player.stop()
        self.root.destroy()
