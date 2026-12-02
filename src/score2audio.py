"""谱面 → MIDI → 钢琴音频

用法：
  .venv/Scripts/python.exe src/score2audio.py examples/小星星.txt -o out/小星星
  .venv/Scripts/python.exe src/score2audio.py some.mid -o out/demo

输出：<前缀>.mid  和  <前缀>.wav（加 --mp3 再用 ffmpeg 转一份 mp3）
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import jianpu
import midi_io
import piano_synth
import sampler


def find_ffmpeg() -> str | None:
    """找 ffmpeg：优先项目自带，其次系统 PATH。都没有就返回 None（不生成 mp3）。"""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    local = os.path.join(here, "vendor", "bin", "ffmpeg.exe")
    if os.path.exists(local):
        return local                      # 项目自带的优先，保证换机器也能跑
    return shutil.which("ffmpeg")


def progress(frac: float, text: str) -> None:
    """给图形界面用的进度：@@P 行被界面吃掉，其余照常显示。"""
    print(f"@@P {max(0.0, min(1.0, frac)):.3f} {text}", flush=True)
    print(text, flush=True)


def _fix_timing(items, mode: str) -> list[str]:
    """处理识谱漏音留下的静默缝隙。

    mode = "off"      原样保留（默认）
           "fill"     用前一个音的延音填掉（音符被拉长，听感偏"踩住踏板"）
           "tighten"  把空白整段删掉、后面的音提前（不改任何时值）
    """
    if mode == "off" or not items:
        return []
    import timing_fix
    if mode == "tighten":
        done = timing_fix.tighten_gaps(items)
        return [f"收紧静默缝隙 {len(done)} 处（空白整段删掉，时值不变）"] if done else []
    done = timing_fix.fill_silences(items)
    return [f"补静默缝隙 {len(done)} 处（用延音填掉了）"] if done else []


def load(path: str, timing: str = "off"):
    low = path.lower()
    if low.endswith((".mid", ".midi")):
        events, tempo, meter = midi_io.read_midi(path)
        extra = _fix_timing(events, timing)
        return events, tempo, meter, os.path.basename(path), extra
    if low.endswith((".xml", ".musicxml", ".mxl")):
        import musicxml_io
        notes, tempo, meter = musicxml_io.read_musicxml(path)
        notes = [n for n in notes if n.pitch is not None]
        extra = _fix_timing(notes, timing)
        events = [midi_io.Event(n.start, n.dur, n.pitch, n.vel) for n in notes]
        return events, tempo, meter, os.path.basename(path), extra
    text = open(path, encoding="utf-8").read()
    sc = jianpu.parse(text)
    events = [midi_io.Event(n.start, n.dur, p, 80, n.voice)
              for n in sc.notes for p in n.pitches]
    rests = sum(1 for n in sc.notes if not n.pitches)
    return events, sc.tempo, sc.meter, sc.title, sc.warnings + (
        [f"休止 {rests} 处"] if rests else [])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("-o", "--out", default="out/score")
    ap.add_argument("--mp3", action="store_true")
    ap.add_argument("--no-pedal", action="store_true")
    ap.add_argument("--timing", choices=("off", "fill", "tighten"), default="off",
                    help="识谱漏音造成的静默缝隙怎么处理：off 原样（默认）、"
                         "fill 用延音填掉、tighten 把空白删掉让后面提前")
    ap.add_argument("--tempo", type=int, default=0, help="覆盖速度")
    ap.add_argument("--no-dynamics", action="store_true", help="忽略谱面力度记号，全部用同一力度")
    ap.add_argument("--engine", choices=("auto", "sampler", "synth"), default="auto",
                    help="sampler=采样钢琴(sfizz/SFZ 或 FluidSynth/SF2)，synth=合成音源，auto=优先采样")
    args = ap.parse_args()

    if not os.path.exists(args.input):
        print(f"找不到文件：{args.input}")
        return 1

    t0 = time.time()
    progress(0.05, "读取谱面……")
    events, tempo, meter, title, notes = load(args.input, timing=args.timing)
    if args.tempo:
        tempo = args.tempo
    if args.no_dynamics:
        for e in events:
            e.vel = 80
    if not events:
        print("没有解析出任何音符")
        return 1

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)

    mid_path = args.out + ".mid"
    midi_io.write_midi(events, mid_path, tempo, meter, title)

    wav_path = args.out + ".wav"
    engine = args.engine
    if engine == "auto":
        engine = "sampler" if sampler.available() else "synth"

    progress(0.2, "渲染音频……")
    if engine == "sampler":
        sampler.render_midi(mid_path, wav_path)
        dur = sampler.wav_duration(wav_path)
        engine_desc = sampler.describe()
    else:
        audio = piano_synth.render(events, tempo, pedal=not args.no_pedal)
        piano_synth.write_wav(wav_path, audio)
        dur = len(audio) / piano_synth.SR
        engine_desc = "内置合成音源"
    progress(0.85, "渲染完成")

    print(f"曲名   : {title}")
    print(f"音源   : {engine_desc}")
    print(f"速度   : {tempo} BPM   拍号 {meter[0]}/{meter[1]}")
    print(f"音符   : {len(events)} 个（含和弦各声部）")
    vels = sorted({e.vel for e in events})
    if len(vels) > 1:
        import marks
        names = []
        for v in vels:
            name = next((n for t, n in marks.VEL_TO_DYNAMIC if v <= t), "ffff")
            if not names or names[-1] != name:
                names.append(name)
        print(f"力度   : {' → '.join(names)}（MIDI {vels[0]}~{vels[-1]}）")
    print(f"时长   : {dur:.1f} 秒   音频 {os.path.getsize(wav_path)/1024/1024:.1f} MB")
    print(f"MIDI   : {mid_path}")
    print(f"WAV    : {wav_path}")
    for w in dict.fromkeys(notes):
        print(f"提示   : {w}")

    if args.mp3:
        ff = find_ffmpeg()
        if ff:
            progress(0.92, "转成 MP3……")
            mp3 = args.out + ".mp3"
            subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y",
                            "-i", wav_path, "-codec:a", "libmp3lame",
                            "-b:a", "192k", mp3], check=False)
            if os.path.exists(mp3):
                print(f"MP3    : {mp3}")
        else:
            print("提示   : 没找到 ffmpeg，跳过 mp3")

    progress(1.0, f"耗时 {time.time()-t0:.1f} 秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
