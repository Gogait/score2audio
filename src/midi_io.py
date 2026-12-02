"""最小 MIDI 读写（只处理本工具需要的部分）

- write_midi: 把音符事件写成 SMF format 1（轨道0=速度/拍号，轨道1=音符）
- read_midi : 读取任意 SMF（支持 running status、note on/off、tempo），
              供 Audiveris / oemer / dolce 等 OMR 工具输出的 .mid 直接渲染
"""

from __future__ import annotations

import struct
from dataclasses import dataclass


@dataclass
class Event:
    start: float   # 拍
    dur: float     # 拍
    pitch: int
    vel: int = 80
    voice: str = "1"


def _varint(n: int) -> bytes:
    if n < 0:
        n = 0
    out = bytearray([n & 0x7F])
    n >>= 7
    while n:
        out.insert(0, (n & 0x7F) | 0x80)
        n >>= 7
    return bytes(out)


def write_midi(events: list[Event], path: str, tempo: int = 100,
               meter: tuple[int, int] = (4, 4), title: str = "", ppq: int = 480) -> None:
    tempo_us = int(60_000_000 / max(tempo, 1))

    # --- 轨道 0：元事件 ---
    t0 = bytearray()
    t0 += _varint(0) + b"\xff\x03" + _varint(len(title.encode("utf-8"))) + title.encode("utf-8") if title else b""
    t0 += _varint(0) + b"\xff\x51\x03" + struct.pack(">I", tempo_us)[1:]
    t0 += _varint(0) + b"\xff\x58\x04" + bytes([meter[0], meter[1].bit_length() - 1, 24, 8])
    t0 += _varint(0) + b"\xff\x2f\x00"

    # --- 轨道 1：音符 ---
    raw = []
    for ev in events:
        on = int(round(ev.start * ppq))
        off = int(round((ev.start + ev.dur) * ppq))
        raw.append((on, 1, ev.pitch, ev.vel))
        raw.append((off, 0, ev.pitch, 0))
    raw.sort(key=lambda x: (x[0], x[1]))   # 同一 tick 先关后开，避免叠音

    t1 = bytearray()
    t1 += _varint(0) + b"\xff\x03" + _varint(4) + b"Melo"
    last = 0
    for tick, kind, pitch, vel in raw:
        t1 += _varint(tick - last)
        last = tick
        t1 += bytes([0x90 if kind else 0x80, pitch & 0x7F, vel & 0x7F])
    t1 += _varint(0) + b"\xff\x2f\x00"

    with open(path, "wb") as f:
        f.write(b"MThd" + struct.pack(">IHHH", 6, 1, 2, ppq))
        f.write(b"MTrk" + struct.pack(">I", len(t0)) + bytes(t0))
        f.write(b"MTrk" + struct.pack(">I", len(t1)) + bytes(t1))


def read_midi(path: str) -> tuple[list[Event], int, tuple[int, int]]:
    data = open(path, "rb").read()
    if data[:4] != b"MThd":
        raise ValueError("不是标准 MIDI 文件")
    _, fmt, ntrks, ppq = struct.unpack(">IHHH", data[4:14])
    pos = 14
    tempo = 100
    meter = (4, 4)
    events: list[Event] = []
    open_notes: dict[tuple[int, int], list[tuple[int, int]]] = {}

    def read_varint(p: int) -> tuple[int, int]:
        val = 0
        while True:
            b = data[p]
            p += 1
            val = (val << 7) | (b & 0x7F)
            if not b & 0x80:
                return val, p

    for _ in range(ntrks):
        if data[pos:pos + 4] != b"MTrk":
            break
        length = struct.unpack(">I", data[pos + 4:pos + 8])[0]
        p, end = pos + 8, pos + 8 + length
        tick = 0
        status = 0
        channel = 0
        while p < end:
            delta, p = read_varint(p)
            tick += delta
            if data[p] == 0xFF:
                meta = data[p + 1]
                ln, q = read_varint(p + 2)
                payload = data[q:q + ln]
                if meta == 0x51 and ln == 3:
                    tempo_us = (payload[0] << 16) | (payload[1] << 8) | payload[2]
                    tempo = int(60_000_000 / tempo_us)
                elif meta == 0x58 and ln >= 2:
                    meter = (payload[0], 2 ** payload[1])
                p = q + ln
                continue
            if data[p] & 0x80:
                status = data[p]
                p += 1
            # else: running status，沿用上一个 status
            kind = status & 0xF0
            channel = status & 0x0F
            if kind in (0x80, 0x90):
                pitch, vel = data[p], data[p + 1]
                p += 2
                key = (channel, pitch)
                if kind == 0x90 and vel > 0:
                    open_notes.setdefault(key, []).append((tick, vel))
                elif open_notes.get(key):
                    on, v = open_notes[key].pop(0)      # 先开的先关
                    events.append(Event(on / ppq, (tick - on) / ppq, pitch, v, str(channel)))
            elif kind in (0xA0, 0xB0, 0xE0):
                p += 2
            elif kind in (0xC0, 0xD0):
                p += 1
            else:
                p += 1
        pos = end

    # 没关掉的音按最后一个 tick 收尾
    for (ch, pitch), stack in open_notes.items():
        for on, v in stack:
            events.append(Event(on / ppq, 1.0, pitch, v, str(ch)))
    events.sort(key=lambda e: e.start)
    return events, tempo, meter
