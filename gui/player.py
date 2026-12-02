"""试听：用 Windows 自带的 MCI（winmm）播 MP3，不额外装库

MCI 播完不会回调，所以 playing 是轮询出来的。播不了就返回 False，
界面那边退化成用系统默认播放器打开。
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path

_ALIAS = "s2a_player"


def _short_path(p: str) -> str:
    """MCI 对非 ASCII 路径偶尔犯病，转成 8.3 短路径最稳。"""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 1024)
        if 0 < n < 1024:
            return buf.value
    except Exception:                                   # noqa: BLE001
        pass
    return str(p)


class Player:
    def __init__(self):
        self.current = ""
        self._open = False
        self._ok = os.name == "nt"
        if self._ok:
            try:
                self._mci = ctypes.windll.winmm.mciSendStringW
            except Exception:                           # noqa: BLE001
                self._ok = False

    # -- 内部 --------------------------------------------------------- #
    def _send(self, cmd: str) -> tuple[int, str]:
        buf = ctypes.create_unicode_buffer(256)
        code = self._mci(cmd, buf, 255, 0)
        return code, buf.value

    def _close(self):
        if self._open:
            self._send(f"close {_ALIAS}")
            self._open = False

    # -- 对外 --------------------------------------------------------- #
    def play(self, path: Path | str) -> bool:
        if not self._ok:
            return False
        p = Path(path)
        if not p.exists():
            return False
        self.stop()
        for candidate in (_short_path(str(p)), str(p)):
            code, _ = self._send(f'open "{candidate}" type mpegvideo alias {_ALIAS}')
            if code == 0:
                self._open = True
                break
        if not self._open:
            return False
        code, _ = self._send(f"play {_ALIAS}")
        if code != 0:
            self._close()
            return False
        self.current = str(p)
        return True

    def stop(self):
        if not self._ok:
            return
        self._send(f"stop {_ALIAS}")
        self._close()
        self.current = ""

    @property
    def playing(self) -> bool:
        if not self._ok or not self._open:
            return False
        code, val = self._send(f"status {_ALIAS} mode")
        return code == 0 and val.strip().lower() in ("playing", "paused")
