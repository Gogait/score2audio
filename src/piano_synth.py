"""钢琴音源 v3 —— 单分音、短衰减、硬收尾，专治"糊"和"粘"

v2 的问题是拿加法合成硬凑"钢琴泛音"，结果高频堆太多、尾巴互相搭在一起。
v3 反过来做减法：
1. 只保留基频，不加任何泛音（HARMONICS 一行就能打开，默认关）
2. 去掉三弦失谐和合唱 —— 那个"晃"的感觉就是粘黏的来源之一
3. 衰减压到 1 秒级，松键后 90 ms 内收干净并硬置零，绝不留尾巴
4. 断句：每个音实际发声比谱面时值短 12%，音与音之间留出缝隙
5. 混响默认关闭（0%）
"""

from __future__ import annotations

import numpy as np

SR = 44100

# 分音幅度表：索引 0 是基频，1 是二次谐波……
# 现在只要基频。想加一点厚度改成 (1.0, 0.12) 这种即可。
HARMONICS: tuple[float, ...] = (1.0,)

# 谱面时值 → 实际发声时值的比例。小于 1 才有断句。
ARTICULATION = 0.88

# 松键后的收尾时间（秒）。越小越干脆。
RELEASE_S = 0.09

_NOTE_CACHE: dict = {}


def midi_to_freq(m: float) -> float:
    return 440.0 * 2.0 ** ((m - 69.0) / 12.0)


def _decay(midi: int) -> float:
    """基频衰减时间常数：中央 C 约 1.1 s，越高越短，越低越长（封顶 1.8 s）"""
    return float(np.clip(1.1 * 2.0 ** (-(midi - 60) / 24.0), 0.42, 1.8))


def synth_note(midi: int, dur_s: float, vel: int = 80, sr: int = SR,
               pedal_hold: float = 0.0, rng: np.random.Generator | None = None):
    """生成单个音的单声道信号。总长 = 发声时长 + 收尾，之后严格为 0。"""
    dur_s = max(dur_s, 0.04)
    key = (int(midi), round(dur_s, 3), int(vel) // 6, int(sr))
    if key in _NOTE_CACHE:
        return _NOTE_CACHE[key]

    rng = rng or np.random.default_rng(int(midi) * 7919 + int(vel))
    v = float(np.clip(vel, 1, 127)) / 127.0
    f0 = midi_to_freq(int(midi))
    tau = _decay(int(midi))

    # 收尾含在发声时长之内：音在 dur_s 处就已经归零，不会溢出到下个音的时值里
    n = int(dur_s * sr) + 1
    t = np.arange(n, dtype=np.float32) / sr
    sig = np.zeros(n, dtype=np.float32)

    for i, amp in enumerate(HARMONICS):
        f = f0 * (i + 1)
        if f > sr * 0.45 or amp <= 0:
            break
        # 谐波序号越高衰减越快（这里只对已打开的分音生效）
        tau_k = tau / (1.0 + 0.5 * i)
        sig += (amp * np.sin(2 * np.pi * f * t, dtype=np.float32)
                * np.exp(-t / tau_k, dtype=np.float32))

    # 起振 4 ms 半余弦，避免起始爆音
    atk = max(1, int(0.004 * sr))
    sig[:atk] *= (0.5 - 0.5 * np.cos(np.linspace(0, np.pi, atk))).astype(np.float32)

    # 击弦噪声：6 ms 的短"哒"，只给起音一个清楚的定位点，不含持续能量
    hl = min(int(0.006 * sr), n)
    if hl > 1:
        noise = rng.standard_normal(hl).astype(np.float32)
        noise -= np.convolve(noise, np.ones(16, dtype=np.float32) / 16, mode="same")
        noise *= np.exp(-np.arange(hl) / (0.0016 * sr)).astype(np.float32)
        sig[:hl] += noise * (0.02 + 0.05 * v)

    # 松键：最后 RELEASE_S 内平滑收到 0（收尾在时值内部，不留尾巴）
    rel_s = min(RELEASE_S, dur_s * 0.45)
    start = int((dur_s - rel_s) * sr)
    if 0 < start < n:
        rel_n = n - start
        sig[start:] *= (0.5 + 0.5 * np.cos(np.linspace(0, np.pi, rel_n))).astype(np.float32)
    # 全信号末端 2 ms 余弦收口，杜绝截断爆音
    tap = max(1, int(0.002 * sr))
    sig[-tap:] *= (0.5 + 0.5 * np.cos(np.linspace(0, np.pi, tap))).astype(np.float32)

    sig *= 0.55 * (v ** 1.1)
    if len(_NOTE_CACHE) > 400:
        _NOTE_CACHE.clear()
    _NOTE_CACHE[key] = sig
    return sig


def render(events, tempo: int, tail: float = 0.15, sr: int = SR,
           pedal: bool = True, reverb: float = 0.0) -> np.ndarray:
    """events: 含 start/dur(拍) pitch vel 的列表；返回 (n, 2) float32"""
    spb = 60.0 / max(tempo, 1)
    total_s = max((e.start + e.dur) for e in events) * spb + tail
    n = int(total_s * sr) + 1
    buf = np.zeros((n, 2), dtype=np.float32)
    rng = np.random.default_rng(20261105)

    for e in sorted(events, key=lambda x: x.start):
        start = int(e.start * spb * sr)
        if start >= n:
            continue
        # 断句：发声时值短于谱面时值，音与音之间留缝
        dur = max(e.dur * spb * ARTICULATION, 0.03)
        note = synth_note(e.pitch, dur, int(getattr(e, "vel", 80)), sr, rng=rng)
        end = min(start + len(note), n)
        mono = note[:end - start]
        pan = float(np.clip((e.pitch - 60) / 48.0, -0.45, 0.45))
        buf[start:end, 0] += mono * float(np.cos((pan + 1) * np.pi / 4))
        buf[start:end, 1] += mono * float(np.sin((pan + 1) * np.pi / 4))

    if reverb > 0:
        ir_len = int(0.7 * sr)
        ir_t = np.arange(ir_len) / sr
        ir = rng.standard_normal(ir_len).astype(np.float32) * np.exp(-ir_t / 0.20)
        ir = np.convolve(ir, np.ones(16, dtype=np.float32) / 16, mode="same")
        ir[: int(0.012 * sr)] *= np.linspace(0, 1, int(0.012 * sr), dtype=np.float32)
        ir /= (np.abs(ir).max() + 1e-9)
        nfft = 1 << int(np.ceil(np.log2(n + ir_len)))
        for ch in range(2):
            wet = np.fft.irfft(np.fft.rfft(buf[:, ch], nfft) * np.fft.rfft(ir, nfft), nfft)[:n]
            buf[:, ch] = buf[:, ch] * (1 - reverb) + wet.astype(np.float32) * reverb
    else:
        nfft = 1 << int(np.ceil(np.log2(n)))

    # 只做必要的清理：砍 40 Hz 以下，去直流，不抬高频
    f = np.fft.rfftfreq(nfft, 1.0 / sr)
    eq = 1.0 / (1.0 + (40.0 / np.maximum(f, 1.0)) ** 4)
    eq *= 1.0 / (1.0 + (f / 14000.0) ** 6)
    eq[0] = 0.0
    for ch in range(2):
        buf[:, ch] = np.fft.irfft(np.fft.rfft(buf[:, ch], nfft) * eq, nfft)[:n].astype(np.float32)

    peak = float(np.abs(buf).max()) + 1e-9
    buf *= 0.88 / peak
    buf = np.tanh(buf).astype(np.float32)
    return buf


def write_wav(path: str, audio: np.ndarray, sr: int = SR) -> None:
    import wave
    pcm = np.clip(audio, -1, 1)
    pcm = (pcm * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
