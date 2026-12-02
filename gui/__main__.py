"""python -m gui 的入口。启动失败要留下痕迹，否则 pythonw 下什么都看不到。"""

from __future__ import annotations

import os
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(ROOT, "启动错误.log")


def _fail(exc: BaseException) -> None:
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    try:
        with open(LOG, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass
    try:
        import tkinter.messagebox as mb
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        mb.showerror("谱面转 MP3 启动失败",
                     f"{exc}\n\n详细信息已写入：\n{LOG}")
        r.destroy()
    except Exception:                                   # noqa: BLE001
        pass


def main() -> int:
    try:
        from . import main as _main
        return _main()
    except BaseException as exc:                        # noqa: BLE001
        _fail(exc)
        raise SystemExit(1)


if __name__ == "__main__":
    raise SystemExit(main())
