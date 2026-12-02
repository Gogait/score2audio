# 试跑：Sheet Music Transformer（SMT）能不能替掉 homr 的识别模型

日期：2026-11-07
结论：**本项目暂不替换**。在本次测试样本上，结构与节奏均未优于现有链路。以下为单一样本、
单一模型版本的实测记录，不代表 SMT 项目的整体能力。

---

## 为什么试

本项目（`score2audio`）的识别链路是 homr，里面的符号识别模型是
**Polyphonic-TrOMR（2023）**。学界这两年已经换代，其中 SMT（ICDAR 2024）
在 GrandStaff 上 SER 只有 5.1%。所以想试试"homr 负责版面分割 +
SMT 负责符号识别"的混搭。

实测证明 homr 的版面分割是**对的**（12 个谱表、6 个系统、大谱表合并正常、
送去识别的图都是完整的两行大谱表），所以这个混搭思路本身成立。

## 怎么跑的

- 代码：SMT 仓库（commit `d25acd4`，本地目录 `refs/SMT-legacy/`，未随仓库分发）
  > 注意：SMT 仓库 master 的 `smt_model` 已经改过内部命名
  > （`input_attention` → `self_attn`、`ffNet` → `ffn`、`out_layer` → `vocab_projection`），
  > 和 HuggingFace 上发布的权重**对不上**，直接加载会导致整个 decoder 被随机初始化、
  > 输出全是 `<pad>`。必须用 `d25acd4` 这一版代码。
- 权重：`antoniorv6/smt-grandstaff`（85 MB，21.4M 参数），本地目录 `refs/smt-weights/`（未随仓库分发）
  > 若直连 HuggingFace 不稳定，可用镜像手动下载到本地目录，再用 `local_files_only=True` 加载。
  > 该库下载时会在系统临时目录做批量清理，某些受限环境下会被拦截（EPERM），curl 直下可绕开。
- 环境：独立 venv（Python 3.11 + torch 2.5.1+cpu + transformers 4.46.3 + music21）
  > transformers 5.x 要求 torch ≥ 2.6，必须钉在 4.46.3。
  > 整个 venv 约 1.8 GB，与主流程（`.venv` / `.venv-omr`）完全隔离，不需要时直接删除即可。
- 推理脚本：`refs/smt-试跑/smt_infer.py`（未随仓库分发）
  输入就是 homr 产出的 `mozart_staff-N_input.jpg`（256×1280）。

## 实测结果（同一张莫扎特谱）

| 指标 | homr（现用） | SMT |
|---|---|---|
| 系统数 | 6 | 6（输入相同） |
| 每系统小节数 | 4,4,3,4,2,2 = 19 | 4,4,3,3,**1**,3 = 18 |
| 第 5 系统 | 完整 | **只出 1 小节**（解码提前结束） |
| 节奏 | 16 分音符正常 | 大量 `12`（三连音八分）——谱面是规矩的十六分，判错了 |
| 输出格式 | MusicXML | `**ekern`，还要再过一层 music21 / humlib 才能用 |

系统 0 的贝斯声部对比（原谱是一串均匀十六分音符 C-G-E-G）：

```
SMT: 12cL / 12c 12gL / 12g / 12e / 12e 12g / 12g / 12gJ / 8dL / 8g / 8e / 8e 8g / 8gJ
```

12 分音符（三连音）和 8 分音符混在一起，时值对不上 4/4。

## 判断

SMT-grandstaff 是在**合成的干净乐谱渲染图**（GrandStaff 数据集）上训练的，
换到真实扫描件精度下降明显（作者论文自报 SMB 基准上 pianoform SER 从 5.1% 升至 31.4%）。
homr 的 TrOMR 模型较老，但在真实拍摄/扫描件上更稳。

**所以当前的瓶颈不是"模型太老"，而是"缺少在真实扫描件上足够强的开源模型"。**
就本项目试过的样本而言，这一代（含 2026 年的 Transcoda）均未达到可直接替换主链路的水平 ——
Transcoda 论文自报的真实历史扫描件 OMR-NED 仍有 64%。

下一步如果要再试，优先试 Transcoda（NeurIPS 2026，59M，有公开权重和 GGUF），
它的架构是整页端到端，绕开了"逐谱表识别"这条链；但按上面的经验，
别指望它一次就能替代主流程，务必先在 `refs/` 里独立跑通再谈接入。
