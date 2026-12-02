# score2audio

把「谱面」变成「真实钢琴录音」的桌面工具与命令行管线。

输入 **简谱文本 / MIDI / MusicXML / 五线谱图片 / 多页 PDF**，输出 `.mid` + `.wav` / `.mp3`。
识谱用 [homr](https://github.com/liebharc/homr)，音源用 [sfizz](https://github.com/sfztools/sfizz) 驱动
**Salamander Grand Piano V3**（48 kHz 立体声采样）。**全程离线**，不联网、不做云端推理、不做 AI 音频生成。

> **English**: score2audio converts sheet music into piano audio locally. Accepts jianpu text, MIDI,
> MusicXML, staff images and multi-page PDF; uses homr for optical music recognition and sfizz +
> Salamander Grand Piano for rendering. No network calls, no generative audio models.
> Licensed under **AGPL-3.0** (see [§9](#九许可证与第三方组件)).

---

## 一、它做什么

`score2audio` 不是"把音符放一遍"的播放器，而是尽量把**扫描谱面**还原成**能听的演奏**：

- **识谱后修复**：OMR 模型会漏 `chord` 标记、多认一条符杠、把指法数字读成三连音。项目在 OMR 之上做
  节奏代数修复、Viterbi 逐音八度校正、幽灵撞音清理，让错误停留在"个别音"而不是"整曲跑偏"。
- **力度与速度**：`p` / `mf` / `f` 与 `♩=120`、`Allegro` 由 OCR 识别后写回谱面，音量和速度随谱变化。
- **可交接的中转态**：每页识谱结果落成 `.musicxml`，可以用 [MuseScore](https://musescore.org) 手改错音
  再拖回来渲染，不必重跑识谱。
- **可解释的质量分**：`quality.py` 给每份结果打分并指出哪些小节不可信（时值不整、声部缺失、谱号可疑）。

---

## 二、安装与部署

### 2.1 环境要求

- **Windows 10/11 x64**（`sfizz_render.exe` 与 GUI 的 MCI 试听依赖 Windows）
- **VC++ 2015-2022 x64 运行时**（sfizz 需要）
- Python 3.11（项目自带便携底座 `.python311`，也可用系统 Python 3.11 自建）

### 2.2 Python 环境

项目用**两个独立虚拟环境**，互不干扰：

```bat
:: 渲染 + GUI：只依赖 numpy 与 tkinterdnd2
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

:: 识谱 + OCR：homr / onnxruntime / opencv / rapidocr / PyMuPDF
python -m venv .venv-omr
.venv-omr\Scripts\python.exe -m pip install -r requirements-omr.txt
```

`homr` 首次运行会自动下载三个 ONNX 权重（约 155 MB）。若网络受限，可先从
[homr 仓库](https://github.com/liebharc/homr) 获取权重，放到
`.venv-omr\Lib\site-packages\homr\segmentation\` 与 `...\homr\transformer\` 下即可离线运行。

> 权重属于 homr 项目（AGPL-3.0），**不随本仓库分发**，请勿把 `.venv-omr/` 提交进任何仓库。

### 2.3 vendor 资产（音源与渲染器）

仓库**不包含**任何二进制或采样（合计约 830 MB），需按下面的表自行放置。
程序会按目录自动查找，缺件时逐级降级（sfizz → FluidSynth → 内置基频合成器），不会崩溃。

| 组件 | 版本参考 | 放置位置 | 许可 |
|---|---|---|---|
| [sfizz](https://github.com/sfztools/sfizz/releases) | 1.2.3 | `vendor/sfizz/bin/Release/sfizz_render.exe` + `sfizz.dll` | BSD-2-Clause |
| [Salamander Grand Piano V3](https://github.com/sfzinstruments/SalamanderGrandPiano) | V3 | `vendor/instruments/SalamanderGrandPiano-master/`（`.sfz` + `Samples/`） | CC-BY 3.0，需署名 Alexander Holm |
| [FluidSynth](https://github.com/FluidSynth/fluidsynth/releases) | 2.6.2 | `vendor/fluidsynth/.../bin/fluidsynth.exe`（兜底渲染） | LGPL-2.1 |
| [GeneralUser GS](https://schristiancollins.com/generaluser.php) | 1.4x 系列 | `vendor/soundfonts/GeneralUserGS.sf2`（兜底音色） | 自定义许可，允许免费分发、禁止单独售卖 |
| [FFmpeg](https://www.gyan.dev/ffmpeg/builds/) | 6.1.1 | `vendor/bin/ffmpeg.exe`（WAV → MP3） | GPLv3（gyan.dev 构建） |

`vendor/` 已在 `.gitignore` 中，不会被误提交。

### 2.4 启动

1. 双击根目录 **`启动界面.cmd`**
2. 把谱子**拖进虚线框**（支持 PDF、PNG/JPG/BMP/TIF/WEBP、MID/MIDI、XML/MUSICXML/MXL、简谱 TXT，支持拖整个文件夹批量处理）
3. 点 **开始转换**，成品进入 **成品库** 与 `out/` 目录（`<曲名>_<时间戳>.mp3` + 同名 `.json` 记录）

命令行备用：拖到 **`识别.cmd`**（图片/PDF）或 **`跑.cmd`**（简谱/MIDI/MusicXML）。
`out/` 与 `cache/` 不存在时会自动创建。

---

## 三、使用

### 3.1 界面功能

- **转换页**
  - **速度**：默认「自动识别」（读 `♩=120`、`♪=120`、`Allegro` 等，读不到用 75 BPM 兜底）；可手动指定 BPM。
  - **PDF 页**：支持 `all`、`1`、`1-3`、`1,3,5`，多页自动拼接成一首完整曲子。
  - **识别力度与速度记号**：默认开启；关闭后全曲恒定力度。
  - **仅生成过渡乐谱（`.musicxml`）**：勾选后只识谱不渲染，可用 MuseScore 改错音后再拖回来。
- **成品库**：搜索、内置试听（Windows MCI）、打开文件位置、删除（直接删磁盘文件，不进回收站）。
  - **导出乐谱文件**：选中成品 → 导出 `.musicxml`，微调变音记号后拖回即可重渲染（不重新识谱）。
- **关于页**：一键清理 `cache/` 中间产物（不影响 `out/` 里的成品）。

### 3.2 命令行

```bat
:: 图片 / PDF 一条龙（识谱 + 修复 + 渲染）
.venv\Scripts\python.exe src\omr.py 谱面.png -o out\曲子 --mp3
.venv\Scripts\python.exe src\omr.py 谱子.pdf --pages 1-3 -o out\曲子 --mp3
.venv\Scripts\python.exe src\omr.py 谱面.png --xml-only -o out\曲子

:: 直接渲染（跳过识谱）
.venv\Scripts\python.exe src\score2audio.py examples\小星星.txt -o out\xiaoxingxing --mp3
```

常用参数：

| 参数 | 作用 |
|---|---|
| `--tempo N` | 强制覆盖速度 BPM |
| `--pages` | PDF 页码范围（`all` / `1` / `1-3` / `1,3,5`） |
| `--no-marks` | 不识别力度与速度标记 |
| `--no-rhythm-fix` | 关掉节奏修复（虚假三连音 / 双手脱节 / 符杠减半 / 多余短休止） |
| `--no-octave-fix` | 关掉 Viterbi 逐音八度校正与幽灵撞音清理 |
| `--fix-register` | 左右手音区重叠时，按 12 级自然音阶下移左手（默认只报警不改） |
| `--timing {off,fill,tighten}` | 静默缝隙后处理（默认 `off`） |
| `--engine {auto,sampler,synth}` | 音源选择（默认 `auto`，优先采样） |
| `--workdir` / `--json-out` | 指定中间产物目录与结果 JSON（GUI 调用用） |

### 3.3 简谱文本语法

```text
@title  小星星
@tempo  96
@meter  4/4
@key    C          # 1 = C，可用 bB / bE / bA ...
@octave 5          # 1 所在八度（4 = 中央 C）
@voice  RH         # 换 @voice 另起声部，最后合并
```

| 写法 | 含义 |
|---|---|
| `1 2 3 4 5 6 7` / `0` | 音级 / 休止 |
| `#4` `b7` | 升 / 降 |
| `1'` `1''` `1,` `1,,` | 高八度 / 高两八度 / 低八度 / 低两八度 |
| `1_` `1__` `1___` | 八分 / 十六分 / 三十二分音符 |
| `1.` | 附点（1.5 拍） |
| `1-` `1--` | 延长一拍（共 2 拍）/ 延长两拍（共 3 拍） |
| `[1 3 5]` | 和弦，时值写在括号外：`[1 3 5]-` |
| `1~1` | 连音线，两个同音高合并 |
| `\|` / `# 开头` | 小节线（计拍校验）/ 注释 |

### 3.4 能力边界

| 支持 | 说明 |
|---|---|
| 五线谱图片 / 多页 PDF | homr 识谱 + 节奏代数修复 + Viterbi 八度校正 + 力度/速度 OCR |
| MusicXML / MXL | 多声部、和弦、休止、延音线合并、倚音 `<grace/>`、速度、拍号、力度 |
| MIDI | SMF format 0/1，含 running status |
| 简谱文本 `.txt` | 自定义语法（§3.3），双声部、和弦、附点、八分/十六分/三十二分、连音 |

**不支持**：手写谱、简谱图片、吉他六线谱、渐强渐弱斜坡（只在力度记号处跳变）、中途变速
（`rit.` / `accel.` 一律忽略，全曲按首个速度）、反复记号跳回（线性演奏一遍）、颤音展开、踏板记号。

---

## 四、架构

```text
             ┌─ 简谱 .txt ──────────────┐
输入 ────────┼─ MIDI .mid ──────────────┤
             ├─ MusicXML .musicxml ─────┤
             └─ 图片/PDF ──┐            │
                           ▼            │
                   homr（OMR，子进程）    │
                     图像 → MusicXML     │
                           │            │
              ┌────────────┼──────┐     │
              ▼            ▼      ▼     │
       rhythm_fix.py  note_fix.py analyze_marks.py
       节奏/拍号修复   Viterbi八度  OCR 找力度/速度
              │       + 幽灵音清理        │
              └────────┬──────────┘     │
                       ▼                │
                  quality.py  ← 体检：哪些小节不可信
                       │                │
                       ▼                ▼
                  score2audio.py（读谱 → 延音合并/倚音 → 事件表）
                       │
                       ├→ midi_io：写 .mid（时间单位 = 拍）
                       └→ sampler：sfizz 渲染（Salamander → 48 kHz WAV → ffmpeg MP3）
```

**代码地图**

| 模块 | 职责 |
|---|---|
| `src/omr.py` | 图片/PDF 识谱总入口，串联后续全部修复与渲染 |
| `src/rhythm_fix.py` | 节奏代数修复：虚假三连音、双手脱节重排、符杠减半翻倍、多余短休止 |
| `src/note_fix.py` | Viterbi 逐音八度平滑、幽灵撞音清理、12 级自然音阶谱号移位 |
| `src/analyze_marks.py` | `cv2` + OCR 提取力度记号与速度标记（含 `♪=120` 换算与老字体纠错） |
| `src/marks.py` | 把力度与速度写回 MusicXML `<direction>`（按 system 行内相对比例定位） |
| `src/quality.py` | 结果体检打分，区分真实全休止与真漏声部 |
| `src/musicxml_io.py` | MusicXML/MXL 解析（`backup/forward` 跨小节累加、弱起判定、延音线合并、倚音） |
| `src/musicxml_merge.py` | 多页结果按首页 `divisions` 换算并合并重编号 |
| `src/midi_io.py` | `Event(start, dur, pitch, vel, voice)` 与 SMF 0/1 读写（时间单位统一为**拍**） |
| `src/timing_fix.py` | 静默缝隙检测与可选后处理（`fill` / `tighten`） |
| `src/sampler.py` | sfizz / FluidSynth / 内置合成器三级降级渲染 |
| `src/jianpu.py` `src/pdf_pages.py` `src/portable.py` | 简谱解析 / PyMuPDF 300 DPI 拆页 / 搬目录后修 venv 路径 |
| `gui/` | tkinter 界面，通过子进程 + `@@P <0-1>` 协议驱动 CLI，界面与渲染完全解耦 |
| `refs/` | 自写的引擎对比报告与逐小节比对脚本 `compare_omr.py` |

**三条不要碰的红线**

1. **不要给 `sfizz_render` 加 `--use-eot`**：加了会在最后一个 note-off 处立刻截断，切掉钢琴尾音。
   现在让它自然多渲染约 2.5 秒，后处理去直流 + 末 150 ms 淡出 + 峰值归一化到 `0.88`。
2. **不要直接调 `Scripts\homr.exe` / `Scripts\pip.exe`**：这些启动器写死了绝对路径，目录一搬就废；
   一律用 `.venv-omr\Scripts\python.exe -m homr.main` / `python -m pip`。
3. **OpenCV 在 Windows 上不认中文路径**：图片送进 homr 前必须经 `ascii_name()` 转纯 ASCII 名进 `workdir`。

---

## 五、识别质量：四个根因与对策

在真实扫描件上，早期版本会出现"速度时快时慢、突然卡顿、高音尖刺"。逐层排查后定位到四个根因，
都不是靠调参能解决的：

**根因 1｜把 OMR 的输出当成可信的，其实它只是一份"读错的草稿"。**
模型漏一个 `<chord/>`，左右手就会从小节内并行变成串行，小节膨胀到 5/6/8.25 拍；下游只能把整小节
等比压回 4 拍，听感上就是突然加速。一只手多认一条符杠（8 分 → 16 分），前半段就会快一倍、后半段死白。
指法数字 `3` 紧贴符杠时，12 个十六分音符会被读成 `[3/2]` 虚假三连音，整小节快 1.5 倍再空一拍。

**对策**：`rhythm_fix.py` 用 `fractions.Fraction` 做精确算术，只在**修改后能严格恢复拍号**时才落盘。
判据是代数不变量而非阈值：去掉 `[actual/normal]` 后本声部正好凑满拍号 → 判定为虚假三连音；
缺口严格满足 `Δ = k · d_min` 且 `d_min ≤ 1/4` 拍 → 判定为符杠减半，翻倍这 `k` 个最短实音。
正常小节零改动。

**根因 2｜高八度错位是"部分音"而非"整小节"。**
加线附近的高八度误判往往只影响一小节内的几个音，整小节用中位数降八度会把对的高音一起拉错，
单音阈值又抓不到孤立跳变。

**对策**：`note_fix.py` 改为 Viterbi 逐音平滑，状态 `{0, -1}`，代价函数包含 E6+ 高音区先验、
非线性大跳惩罚、跨长休止换句断开。真实的高音 `C6/D6/F6` 完整保留。

**根因 3｜谱号误判会整段跑调，而两个引擎犯错的段落不同。**
低音谱号被读成高音谱号时，左手整段高 21 个半音撞进右手音区。这是 OMR 的共性弱点，
不是分辨率或参数问题。

**对策**：新增"左右手音区重叠"检测，**默认只报警不改**（日志提示第 X 小节左手与右手挤在一起）。
确认后可用 `--fix-register` 按 12 级自然音阶下移。不默认改，因为实测有些小节本来就那么高，
硬改会引入新错。

**根因 4｜只盯一页调阈值必然过拟合。**
所有规则都提炼为通用乐理/代数不变量，在多份不同来源的谱面上联合验证零误杀后才定稿。

---

## 六、历史踩坑

| 结论 | 原因与现状 |
|---|---|
| MIDI 往返丢音 | `midi_io.py` 改用 `dict[(ch, pitch)] -> list[(tick, vel)]` 队列配对，46 音往返零丢失 |
| 合成音源音色发闷/粘黏 | 已放弃合成作为默认路线，`piano_synth.py` 只留基频作兜底；主链路走 sfizz + Salamander |
| 自研几何法 / 图像 2× 放大 | 已废弃。homr 自带去畸变，放大 2× 实测符号数完全一致，分辨率不是瓶颈 |
| 力度与速度 OCR | RapidOCR 的 `use_det` 状态会粘滞，必须每步显式传 `True/False`；`mp`→`np`、`♩=120`→`d=18e` 有白名单与标准 BPM 纠错 |

更完整的引擎横向测试记录见 `refs/对比报告.md` 与 `refs/SMT-试跑结论.md`。

---

## 七、便携性、重建与自检

### 7.1 整个目录搬走

Windows venv 的 `pyvenv.cfg` 会写死底座 Python 路径。目录改名或移动后，
`启动界面.cmd` / `识别.cmd` / `跑.cmd` / `omr.py` 会自动调用 `src/portable.py` 修复，也可手动执行：

```bat
.python311\python.exe src\portable.py
```

### 7.2 回归自检

```bat
:: 1. 三个内置示例（公有领域旋律）跑通，WAV 峰值应 ≈ 0.880 且零削波
.venv\Scripts\python.exe src\score2audio.py examples\小星星.txt -o out\t1 --mp3
.venv\Scripts\python.exe src\score2audio.py examples\欢乐颂.txt -o out\t2 --mp3
.venv\Scripts\python.exe src\score2audio.py examples\xml-test.xml -o out\t3 --mp3

:: 2. 图片端到端（自备一张五线谱图片）
.venv\Scripts\python.exe src\omr.py examples\your-score.png -o out\t_img --mp3
```

```python
# 3. MIDI 往返无损
import sys; sys.path.insert(0, "src")
from midi_io import read_midi, write_midi, Event
ev = [Event(i * 0.5, 0.5, 60 + i % 12, 80) for i in range(46)]
write_midi(ev, "t.mid", 100)
got, _, _ = read_midi("t.mid")
assert len(got) == 46
```

---

## 八、已知限制

- 只在 **Windows** 上验证过；`sfizz.dll`、MCI 试听、批处理都绑定 Windows。代码层面除 GUI 外基本可移植。
- OMR 精度受扫描质量影响很大：倾斜、阴影、手写标记都会显著降低准确率。请优先用平整、正拍、≥300 DPI 的图。
- **乐谱版权**：本工具只做格式转换与渲染，不改变输入乐谱本身的版权状态。请确保你有权使用所输入的谱面；
  对受版权保护的出版物做批量转换与传播，责任在使用者。
- 渲染结果用于练习、校对、无障碍朗读等场景；不保证达到出版级演奏效果。

---

## 九、许可证与第三方组件

**本项目以 [GNU AGPL-3.0](LICENSE) 发布。**

选择 AGPL 而非 MIT 是依赖决定的，不是偏好：

- `PyMuPDF`（`import fitz`，PDF 拆页）是 **AGPL-3.0**，且在**同一进程内**被导入 —— 这构成衍生作品，
  MIT 发布即侵权。
- `homr`（OMR 推理）是 **AGPL-3.0**。本项目通过**子进程**调用、以 MusicXML 文件交换数据，属于聚合；
  但既然已有 PyMuPDF 的强约束，统一为 AGPL-3.0 最清晰。

如果你需要 MIT/闭源商用，可行路径是把 PDF 拆页替换为许可宽松的实现（如 `pypdfium2`，
Apache-2.0/BSD-3），并把 homr 保持为外部可选依赖。

### 分发时请注意

| 组件 | 许可 | 分发义务 |
|---|---|---|
| PyMuPDF | AGPL-3.0 | 同一进程引用 |
| homr（含 ONNX 权重） | AGPL-3.0 | 若随包分发，须提供完整源码与权重来源 |
| Salamander Grand Piano V3 | CC-BY 3.0 | **必须署名 Alexander Holm**，保留许可文本 |
| GeneralUser GS | 自定义 | 允许免费分发，禁止单独售卖音色本身 |
| FluidSynth | LGPL-2.1 | 动态链接分发需说明替换方式并提供源码链接 |
| sfizz | BSD-2-Clause | 保留版权声明 |
| FFmpeg（gyan.dev 构建） | GPLv3 | 分发二进制需提供对应源码获取方式 |
| numpy / opencv / rapidocr / tkinterdnd2 | BSD / Apache-2.0 / Apache-2.0 / MIT | 保留声明 |

本仓库**不分发**上述二进制与权重，只通过 `pip` 与官方发布页引用，因此不承担再分发义务。
若你制作整合包对外分发，请自行补齐上表的义务。

---

## 十、贡献

欢迎 issue 与 PR。提交前请：

1. 跑通 §7.2 的三项自检；
2. 新规则必须是**通用乐理/代数不变量**，不接受针对单一谱面的硬编码阈值；
3. 改动 `src/` 时保持"只在能严格恢复拍号时才落盘"的保守策略 —— 宁可少修，不要改坏。
