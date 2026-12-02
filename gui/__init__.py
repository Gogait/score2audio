"""谱面转 MP3 · 图形界面"""

__all__ = ["main"]


def main() -> int:
    import sys as _sys
    import tkinter as _tk

    from . import theme as T

    # 先把进程标成 DPI 感知，再建窗口，否则高分屏上界面会被系统拉伸糊掉
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:                                   # noqa: BLE001
        pass

    try:
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()
    except Exception:                                   # noqa: BLE001
        root = _tk.Tk()

    try:
        dpi = root.winfo_fpixels("1i")
        if dpi and dpi > 0:
            root.tk.call("tk", "scaling", dpi / 72.0)
            T.SCALE = max(1.0, dpi / 96.0)
    except Exception:                                   # noqa: BLE001
        T.SCALE = 1.0

    T.setup_ttk(root)

    from .app import App
    App(root)
    root.mainloop()
    return 0
