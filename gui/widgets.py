"""自绘控件：tk 原生按钮在 Windows 上改不了背景色，所以按钮一律用 Label 模拟，
换来配色、悬停、禁用状态全部可控。"""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from . import theme as T


# --------------------------------------------------------------------------- #
# 按钮
# --------------------------------------------------------------------------- #

_BTN_KINDS = {
    # kind:      (背景,      文字,        悬停背景,     按下背景,   禁用背景,  禁用文字)
    "primary": (T.ACCENT, T.TEXT_ON_ACCENT, T.ACCENT_HOVER, "#1E4CB3", "#D3DDEF", "#7E8DA8"),
    "secondary": (T.CARD, T.TEXT, "#F0F2F6", "#E7EAF0", "#F7F8FA", "#AFB6C2"),
    "ghost": (T.BG, T.TEXT_SUB, "#E9ECF2", "#DFE3EA", T.BG, "#C2C8D2"),
    "danger": (T.DANGER, "#FFFFFF", T.DANGER_HOVER, "#A22A2A", "#EFC9C9", "#A85454"),
    "card": (T.CARD, T.TEXT, "#F5F7FA", "#EDF0F5", "#F7F8FA", "#C2C8D2"),
}


class Btn(tk.Label):
    """扁平按钮。kind: primary / secondary / ghost / danger / card"""

    def __init__(self, master, text: str, command: Callable[[], None] | None = None,
                 kind: str = "primary", size: float = 9.5, bold: bool = True,
                 padx: int = 16, pady: int = 8, width: int | None = None,
                 border: bool = False):
        self._bg, self._fg, self._hover, self._press, self._dbg, self._dfg = _BTN_KINDS[kind]
        self._kind = kind
        self._command = command
        self._enabled = True
        self._border = border
        super().__init__(master, text=text, bg=self._bg, fg=self._fg,
                         padx=T.px(padx), pady=T.px(pady),
                         font=T.f(size, "bold" if bold else "normal"),
                         cursor="hand2", bd=0, highlightthickness=1 if border else 0,
                         highlightbackground=T.BORDER, highlightcolor=T.BORDER)
        if width:
            self.configure(width=width)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    # -- 状态 ------------------------------------------------------------- #
    def set_text(self, text: str) -> None:
        self.configure(text=text)

    def set_enabled(self, on: bool) -> None:
        self._enabled = bool(on)
        if self._enabled:
            self.configure(bg=self._bg, fg=self._fg, cursor="hand2")
        else:
            self.configure(bg=self._dbg, fg=self._dfg, cursor="arrow")

    def set_kind(self, kind: str) -> None:
        self._kind = kind
        self._bg, self._fg, self._hover, self._press, self._dbg, self._dfg = _BTN_KINDS[kind]
        self.configure(bg=self._bg, fg=self._fg)

    # -- 事件 ------------------------------------------------------------- #
    def _on_enter(self, _=None):
        if self._enabled:
            self.configure(bg=self._hover)

    def _on_leave(self, _=None):
        if self._enabled:
            self.configure(bg=self._bg)

    def _on_press(self, _=None):
        if self._enabled:
            self.configure(bg=self._press)

    def _on_release(self, _=None):
        if not self._enabled:
            return
        self.configure(bg=self._hover)
        if self._command:
            self._command()


class Link(tk.Label):
    """看起来像链接的小按钮（表格行内操作用）。"""

    def __init__(self, master, text: str, command=None, color: str = T.ACCENT,
                 size: float = 9, bg: str = T.CARD):
        super().__init__(master, text=text, bg=bg, fg=color, font=T.f(size),
                         cursor="hand2", bd=0, highlightthickness=0)
        self._color = color
        self._command = command
        self.bind("<Enter>", lambda e: self.configure(fg=T.ACCENT_HOVER))
        self.bind("<Leave>", lambda e: self.configure(fg=self._color))
        self.bind("<Button-1>", lambda e: self._command and self._command())


# --------------------------------------------------------------------------- #
# 进度条
# --------------------------------------------------------------------------- #

class Progress(tk.Canvas):
    """极细的圆角进度条，0..1。"""

    def __init__(self, master, height: int = 5, bg: str = T.CARD,
                 color: str = T.ACCENT, trough: str = "#E8EBF1"):
        self._h = T.px(height)
        super().__init__(master, height=self._h, bg=bg, bd=0,
                         highlightthickness=0, takefocus=0)
        self._color = color
        self._trough = trough
        self._v = 0.0
        self.bind("<Configure>", lambda e: self._draw())

    def set(self, v: float) -> None:
        self._v = max(0.0, min(1.0, float(v)))
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = self.winfo_width()
        h = self._h
        if w <= 2:
            return
        r = h / 2
        # 底槽
        self.create_line(r, h / 2, w - r, h / 2, width=h, fill=self._trough,
                         capstyle="round")
        if self._v <= 0:
            return
        x = r + (w - 2 * r) * self._v
        if x - r < 1:
            return
        self.create_line(r, h / 2, max(r, x), h / 2, width=h, fill=self._color,
                         capstyle="round")


# --------------------------------------------------------------------------- #
# 容器
# --------------------------------------------------------------------------- #

class Card(tk.Frame):
    """1px 描边的白卡片。"""

    def __init__(self, master, bg: str = T.CARD, border: str = T.BORDER,
                 padx: int = 0, pady: int = 0):
        super().__init__(master, bg=bg, highlightthickness=1,
                         highlightbackground=border, highlightcolor=border,
                         bd=0)
        self.body = tk.Frame(self, bg=bg)
        self.body.pack(fill="both", expand=True, padx=T.px(padx), pady=T.px(pady))


class Rule(tk.Frame):
    """水平分隔线。"""

    def __init__(self, master, color: str = T.BORDER, height: int = 1):
        super().__init__(master, bg=color, height=T.px(height))


class ScrollFrame(tk.Frame):
    """竖向滚动容器。

    内容放进 .inner；滚动条平时隐藏，内容超高才出现。
    滚轮只在指针位于区域内时生效，避免抢别处的滚动。
    """

    def __init__(self, master, bg: str = T.BG, pad: int = 0):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self._bg = bg
        self.canvas = tk.Canvas(self, bg=bg, bd=0, highlightthickness=0,
                                takefocus=0)
        self.canvas.pack(side="left", fill="both", expand=True)

        self._sb = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview,
                                width=T.px(11), bd=0, relief="flat",
                                troughcolor=bg, bg="#D6DAE2",
                                activebackground="#BFC5D0", highlightthickness=0)
        self.canvas.configure(yscrollcommand=self._on_scroll_set)

        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.inner,
                                              anchor="nw")

        self.inner.bind("<Configure>", self._on_inner)
        self.canvas.bind("<Configure>", self._on_canvas)
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)
        self._wheel_on = False
        if pad:
            self.inner.configure(padx=T.px(pad))

    def _on_inner(self, _=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._sync_bar()

    def _on_canvas(self, e):
        self.canvas.itemconfigure(self._win, width=e.width)
        self._sync_bar()

    def _sync_bar(self):
        need = self.inner.winfo_height() > self.canvas.winfo_height() + 2
        if need and not self._sb.winfo_ismapped():
            self._sb.pack(side="right", fill="y")
        elif not need and self._sb.winfo_ismapped():
            self._sb.pack_forget()
            self.canvas.yview_moveto(0)

    def _on_scroll_set(self, lo, hi):
        self._sb.set(lo, hi)
        self._sync_bar()

    def _bind_wheel(self, _=None):
        if not self._wheel_on:
            self._wheel_on = True
            self.canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _unbind_wheel(self, _=None):
        if self._wheel_on:
            self._wheel_on = False
            self.canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, e):
        if self._sb.winfo_ismapped():
            self.canvas.yview_scroll(int(-e.delta / 120) * 3, "units")

    def to_top(self):
        self.canvas.yview_moveto(0)


class DropZone(tk.Canvas):
    """虚线框投放区：画框 + 嵌一个内容 Frame。"""

    def __init__(self, master, height: int = 150, on_click=None):
        self._h = T.px(height)
        super().__init__(master, height=self._h, bg=T.BG, bd=0,
                         highlightthickness=0, takefocus=0)
        self._hot = False
        self._on_click = on_click

        self.content = tk.Frame(self, bg=T.DROP_BG, cursor="hand2")
        self._win = self.create_window(10, 10, window=self.content, anchor="nw")
        self._rect = None
        self.bind("<Configure>", lambda e: self._redraw())
        self.bind("<Button-1>", self._click)
        self.content.bind("<Button-1>", self._click)

    def _click(self, _=None):
        if self._on_click:
            self._on_click()

    def bind_click(self, widget) -> None:
        """把内容区里的子控件也变成可点（递归调用）。"""
        widget.bind("<Button-1>", self._click)
        for child in widget.winfo_children():
            self.bind_click(child)

    def set_hot(self, hot: bool) -> None:
        self._hot = bool(hot)
        self._redraw()

    def _redraw(self):
        w, h = self.winfo_width(), self._h
        if w <= 4:
            return
        self.delete("frame")
        fill = T.DROP_BG_HOVER if self._hot else T.DROP_BG
        line = T.ACCENT if self._hot else "#C9D2E0"
        self.content.configure(bg=fill)
        self.create_rectangle(1, 1, w - 1, h - 1, outline=line, width=1,
                              dash=(6, 5), tags="frame")
        # 画在内容之后，虚线才不会盖住文字
        self.tag_lower("frame")
        self.coords(self._win, 2, 2)
        self.itemconfigure(self._win, width=w - 4, height=h - 4)
        self._repaint(self.content, fill)

    def _repaint(self, widget, bg):
        for child in widget.winfo_children():
            try:
                if isinstance(child, (tk.Frame, tk.Label)):
                    child.configure(bg=bg)
            except tk.TclError:
                pass
            self._repaint(child, bg)


# --------------------------------------------------------------------------- #
# 小徽章
# --------------------------------------------------------------------------- #

class Pill(tk.Label):
    """状态小标签，例：已完成 / 排队中。"""

    def __init__(self, master, text: str = "", fg: str = T.TEXT_SUB,
                 bg: str = "#EFF1F5", size: float = 8.5):
        super().__init__(master, text=text, bg=bg, fg=fg, font=T.f(size),
                         padx=T.px(7), pady=T.px(2), bd=0, highlightthickness=0)

    def set(self, text: str, fg: str, bg: str) -> None:
        self.configure(text=text, fg=fg, bg=bg)
