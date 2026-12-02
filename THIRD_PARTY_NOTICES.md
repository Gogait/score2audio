# 第三方组件与许可声明

本项目（score2audio）以 **GNU AGPL-3.0** 发布，见 [LICENSE](LICENSE)。
本仓库**不分发**下表任何第三方二进制、模型权重或采样，仅通过包管理器或官方发布页引用。

## 运行时依赖（Python，经 pip 安装）

| 组件 | 许可 | 用途 | 链接 |
|---|---|---|---|
| [homr](https://github.com/liebharc/homr) | AGPL-3.0 | 光学乐谱识别（子进程调用） | https://github.com/liebharc/homr |
| [PyMuPDF](https://github.com/pymupdf/PyMuPDF) | AGPL-3.0 | PDF 逐页渲染（同进程导入） | https://github.com/pymupdf/PyMuPDF |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | MIT | homr 模型推理 | https://github.com/microsoft/onnxruntime |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) | Apache-2.0 | 力度与速度记号 OCR | https://github.com/RapidAI/RapidOCR |
| [OpenCV (headless)](https://github.com/opencv/opencv-python) | Apache-2.0 | 图像预处理 | https://github.com/opencv/opencv-python |
| [NumPy](https://github.com/numpy/numpy) | BSD-3-Clause | 数值处理 | https://github.com/numpy/numpy |
| [tkinterdnd2](https://github.com/pmgagne/tkinterdnd2) | MIT | GUI 拖放 | https://github.com/pmgagne/tkinterdnd2 |

### 关于 homr 的模型权重

homr 在首次运行时会下载三个 ONNX 权重（segnet + transformer encoder/decoder，合计约 155 MB）。
这些权重属于 homr 项目，随其以 **AGPL-3.0** 提供。本项目不打包、不再分发这些权重；
若你制作整合包对外分发，须同时满足 AGPL-3.0 的源码提供义务。

## 音源与渲染二进制（需自行放置于 vendor/，不入仓）

| 组件 | 许可 | 用途 | 链接 |
|---|---|---|---|
| [Salamander Grand Piano V3](https://github.com/sfzinstruments/SalamanderGrandPiano) | **CC-BY 3.0** | 主音源（48 kHz 采样） | 作者：Alexander Holm |
| [sfizz](https://github.com/sfztools/sfizz) | BSD-2-Clause | SFZ 采样渲染 | https://github.com/sfztools/sfizz |
| [FluidSynth](https://github.com/FluidSynth/fluidsynth) | LGPL-2.1 | 兜底渲染（SF2） | https://github.com/FluidSynth/fluidsynth |
| [GeneralUser GS](https://schristiancollins.com/generaluser.php) | 自定义许可 | 兜底音色库 | 允许免费使用与分发，禁止单独售卖音色本身 |
| [FFmpeg](https://www.gyan.dev/ffmpeg/builds/) | GPLv3 | WAV → MP3 编码 | 使用 gyan.dev 的 GPL 构建 |

### 署名要求（重要）

**Salamander Grand Piano V3 采用 CC-BY 3.0，任何分发其音频输出或整合包的行为都必须署名：**

> Salamander Grand Piano V3 by Alexander Holm — licensed under CC BY 3.0.
> https://github.com/sfzinstruments/SalamanderGrandPiano

若你仅在本机使用、不分发产物，则无需额外署名；一旦对外发布由该音源渲染的音频，请保留上述署名。

## 参考资料

`refs/` 下仅包含本项目作者自写的测试报告与逐小节比对脚本。
文中提及的第三方项目（homr、oemer、SMT 等）代码与权重均未包含在本仓库中，
相关目录（`refs/SMT/`、`refs/SMT-legacy/`、`refs/oemer-渲染结果/`、`refs/smt-试跑/`）已在 `.gitignore` 中排除。

## 示例乐谱

`examples/` 中的《小星星》《欢乐颂》旋律均为公有领域作品，仅包含本项目自定义简谱语法下的旋律与和声编排。
