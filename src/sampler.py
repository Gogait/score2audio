"""采样钢琴后端

两条渲染通道，由可用的资源决定：
  A. sfizz + SFZ（优先）—— Salamander Grand Piano V3，真实演出级采样
  B. FluidSynth + SF2（兜底）—— GeneralUser GS，GM 音色库

两者都是离线渲染：输入 .mid，输出 .wav，不打开声卡。
渲染后统一做去直流、末端淡出、峰值归一化。

换音色不需要改代码：新的 .sfz（连同采样目录）放进 vendor/instruments/，
或新的 .sf2 放进 vendor/soundfonts/，程序自动挑。
"""

from __future__ import annotations

import glob
import os
import subprocess
import wave

import numpy as np

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(_HERE, "vendor")

# 采样率：Salamander 原生 48k，不重采样最干净
RENDER_SR = 48000


def _find_exe(name: str, sub: str) -> str | None:
    for root, _dirs, files in os.walk(os.path.join(VENDOR, sub)):
        if name in files:
            return os.path.join(root, name)
    return None


def _find_sfz() -> str | None:
    hits = glob.glob(os.path.join(VENDOR, "instruments", "**", "*.sfz"), recursive=True)
    if not hits:
        return None
    hits.sort(key=lambda p: (0 if any(k in os.path.basename(p).lower()
                                      for k in ("piano", "salamander", "grand")) else 1,
                             len(p)))
    return hits[0]


def _find_sf2() -> str | None:
    d = os.path.join(VENDOR, "soundfonts")
    if not os.path.isdir(d):
        return None
    cands = [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(".sf2")]
    if not cands:
        return None
    cands.sort(key=lambda p: (0 if "piano" in os.path.basename(p).lower() else 1,
                              os.path.getsize(p)))
    return cands[0]


SFIZZ = _find_exe("sfizz_render.exe", "sfizz")
SFZ = _find_sfz()
FLUIDSYNTH = _find_exe("fluidsynth.exe", "fluidsynth")
SOUNDFONT = _find_sf2()


def engine() -> str:
    if SFIZZ and SFZ:
        return "sfizz"
    if FLUIDSYNTH and SOUNDFONT:
        return "fluidsynth"
    return "none"


def available() -> bool:
    return engine() != "none"


def describe() -> str:
    e = engine()
    if e == "sfizz":
        return f"sfizz + {os.path.basename(SFZ)}（Salamander Grand Piano V3）"
    if e == "fluidsynth":
        return f"FluidSynth + {os.path.basename(SOUNDFONT)}"
    return "采样后端不可用"


def render_midi(midi_path: str, wav_path: str, sr: int = RENDER_SR,
                peak: float = 0.88, polyphony: int = 256) -> str:
    e = engine()
    if e == "sfizz":
        # 注意：不能加 --use-eot，那样会在最后一个 note-off 处直接停，尾音被切掉
        cmd = [SFIZZ, "--sfz", SFZ, "--midi", midi_path, "--wav", wav_path,
               "-s", str(sr), "-b", "1024", "-p", str(polyphony)]
    elif e == "fluidsynth":
        cmd = [FLUIDSYNTH, "-ni", "-F", wav_path, "-r", str(sr), "-g", "1.5",
               "-o", "synth.reverb.active=0", "-o", "synth.chorus.active=0",
               SOUNDFONT, midi_path]
    else:
        raise RuntimeError("找不到 sfizz 或 fluidsynth，也没有可用音色库")

    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if r.returncode != 0 or not os.path.exists(wav_path) or os.path.getsize(wav_path) < 1024:
        raise RuntimeError(f"{e} 渲染失败：{(r.stderr or r.stdout).strip()[:400]}")
    _normalize_inplace(wav_path, peak)
    return wav_path


def _normalize_inplace(path: str, peak: float = 0.88, fade_ms: float = 150.0) -> None:
    with wave.open(path, "rb") as w:
        nch, sw, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if sw != 2:
        raise RuntimeError(f"暂不支持的位深：{sw * 8} bit")
    a = np.frombuffer(raw, dtype="<i2").reshape(-1, nch).astype(np.float32) / 32768.0

    a -= a.mean(axis=0, keepdims=True)

    f = int(sr * fade_ms / 1000)
    if 0 < f < len(a):
        a[-f:] *= np.linspace(1, 0, f, dtype=np.float32)[:, None]

    cur = float(np.abs(a).max())
    if cur > 1e-6:
        a *= peak / cur

    pcm = np.clip(a, -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(nch)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((pcm * 32767).astype("<i2").tobytes())


def wav_duration(path: str) -> float:
    with wave.open(path, "rb") as w:
        return w.getnframes() / w.getframerate()
