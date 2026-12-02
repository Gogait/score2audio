"""界面配色、字号与尺寸缩放

Windows 高分屏下 tkinter 默认是「系统帮我拉伸」，字会发虚。这里主动声明
DPI 感知，再用 px() 把所有像素值按缩放比放大，布局才跟得上。
"""

from __future__ import annotations

import tkinter as tk

# --- 配色：浅色内容区 + 深色侧栏 -------------------------------------------
BG = "#F4F5F8"          # 主背景
CARD = "#FFFFFF"        # 卡片
CARD_ALT = "#FAFBFC"    # 次级卡片 / 表头
BORDER = "#E2E5EB"      # 分隔线
BORDER_STRONG = "#CBD1DA"

SIDEBAR = "#151821"
SIDEBAR_HOVER = "#232736"
SIDEBAR_TEXT = "#9AA3B2"
SIDEBAR_TEXT_ON = "#FFFFFF"

TEXT = "#14171E"
TEXT_SUB = "#5C6472"
TEXT_MUTED = "#8B93A1"
TEXT_ON_ACCENT = "#FFFFFF"

ACCENT = "#2F6BE4"
ACCENT_HOVER = "#2559C9"
ACCENT_SOFT = "#EAF0FD"

OK = "#0F8A57"
OK_SOFT = "#E6F5EE"
WARN = "#B8791A"
WARN_SOFT = "#FCF2E2"
DANGER = "#D23B3B"
DANGER_HOVER = "#B93030"
DANGER_SOFT = "#FCECEC"

DROP_BG = "#F9FAFC"
DROP_BG_HOVER = "#EDF3FF"

FONT = "Microsoft YaHei UI"
FONT_MONO = "Consolas"

#: 由 app 启动时写入（root.winfo_fpixels('1i') / 96）
SCALE = 1.0


def px(n: float) -> int:
    """逻辑像素 → 实际像素。"""
    return max(1, int(round(n * SCALE)))


def f(size: float, weight: str = "normal") -> tuple:
    """字号（pt）。tk 只收整数点，这里四舍五入；pt 本身由 tk 按 DPI 换算。"""
    return (FONT, int(size + 0.5), weight)


def fm(size: float) -> tuple:
    return (FONT_MONO, int(size + 0.5))


def setup_ttk(root: tk.Misc) -> None:
    """统一 ttk 控件外观（滚动条、输入框、下拉框、表格）。"""
    from tkinter import ttk

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", font=f(9.5), background=BG, foreground=TEXT,
                    borderwidth=0, focuscolor=BG)

    # 滚动条：细、无箭头
    for orient in ("Vertical", "Horizontal"):
        style.configure(f"{orient}.TScrollbar",
                        background="#D6DAE2", troughcolor=BG,
                        bordercolor=BG, arrowcolor=TEXT_SUB,
                        relief="flat", borderwidth=0, width=px(10))
        style.map(f"{orient}.TScrollbar",
                  background=[("active", "#BFC5D0"), ("pressed", "#A8AFBC")])

    # 输入框
    style.configure("TEntry",
                    fieldbackground=CARD, foreground=TEXT, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, insertcolor=TEXT,
                    padding=(px(8), px(5)), relief="flat")
    style.map("TEntry",
              bordercolor=[("focus", ACCENT)],
              lightcolor=[("focus", ACCENT)],
              darkcolor=[("focus", ACCENT)])

    # 下拉框
    style.configure("TCombobox",
                    fieldbackground=CARD, background=CARD, foreground=TEXT,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    arrowcolor=TEXT_SUB, padding=(px(8), px(4)))
    style.map("TCombobox",
              fieldbackground=[("readonly", CARD)],
              bordercolor=[("focus", ACCENT), ("hover", BORDER_STRONG)],
              arrowcolor=[("hover", TEXT)])
    root.option_add("*TCombobox*Listbox.background", CARD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_SOFT)
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
    root.option_add("*TCombobox*Listbox.font", f(9.5))

    # 复选框
    style.configure("TCheckbutton", background=CARD, foreground=TEXT,
                    font=f(9.5), focuscolor=CARD, padding=0)
    style.map("TCheckbutton",
              background=[("active", CARD)],
              indicatorcolor=[("selected", ACCENT), ("!selected", CARD)])

    # 表格
    style.configure("Lib.Treeview",
                    background=CARD, fieldbackground=CARD, foreground=TEXT,
                    rowheight=px(34), borderwidth=0, font=f(9.5),
                    padding=(px(10), 0))
    style.configure("Lib.Treeview.Heading",
                    background=CARD_ALT, foreground="#4A5361",
                    font=f(9, "bold"), relief="flat", borderwidth=0,
                    padding=(px(8), px(9)))
    style.map("Lib.Treeview.Heading",
              background=[("active", "#F1F3F6"), ("pressed", "#F1F3F6")],
              foreground=[("active", TEXT), ("pressed", TEXT)])
    style.map("Lib.Treeview",
              background=[("selected", ACCENT_SOFT)],
              foreground=[("selected", TEXT)])
    style.layout("Lib.Treeview", [("Lib.Treeview.treearea", {"sticky": "nswe"})])

    # 细分割线
    style.configure("Sep.TFrame", background=BORDER)
