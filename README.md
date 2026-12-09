# Organelle Trace Core

Organelle Trace Core 是一套透明、可追溯的 Python 流水线，用于定量分析单个已追踪细胞中细胞器荧光随时间的变化。它的目的是将用于寻找掩膜的图像与用于测量荧光强度的校准灰度图像分离。

Organelle Trace Core is a transparent Python pipeline for quantifying organelle
fluorescence over time in a tracked single cell. It deliberately separates the
image used to find masks from the calibrated grayscale image used to measure
intensity.

0.2 版本的适用范围为二维图像加时间序列（2D + time）：

The 0.2 scope is 2D + time:

- 支持 TIFF/OME-TIFF 输入，并可审查元数据及通过 YAML 手动覆盖；
- TIFF/OME-TIFF input with metadata audit and manual YAML overrides;
- 可选用 Bio-Formats 提取元数据；
- optional Bio-Formats metadata extraction;
- 支持阈值法、导入掩膜、ilastik 概率图或预训练 Cellpose 模型进行细胞分割；
- threshold, imported-mask, ilastik-probability, or pretrained Cellpose cell
  segmentation;
- Cellpose 模型可在界面下拉框中切换（CPDINO / Cellpose-SAM），下载有进度条，
  权重文件会记录 SHA-256 以便复现；
- Cellpose models are selectable from a dropdown (CPDINO / Cellpose-SAM),
  downloads show progress, and weight files are recorded by SHA-256;
- 使用确定性的 IoU/距离算法进行追踪，也可导入外部追踪结果；
- deterministic IoU/distance tracking with an import path for external tracks;
- 每个追踪到的细胞都有一个贯穿整段影像的稳定编号，编号直接画在叠加图上，
  并导出为 `cells.csv`；可用编号挑选要定量的细胞；
- every tracked cell gets one stable number for the whole movie, drawn on the
  overlay and exported to `cells.csv`; a number can select the cell to quantify;
- 支持全细胞、阈值阳性区域或 LoG 斑点三种细胞器测量方式；
- whole-cell, threshold-positive, or LoG-spot organelle measurements;
- 提供背景、焦点、饱和度、分割、追踪和信号质量控制（QC）；
- background, focus, saturation, segmentation, tracking, and signal QC;
- 输出原始值、背景校正值、光漂白校正值和 delta-F/F0 值；
- raw, background-corrected, bleach-corrected, and delta-F/F0 values;
- 输出 CSV 表格、标签 TIFF、解析后的元数据、溯源信息和 HTML 报告。
- CSV tables, label TIFFs, resolved metadata, provenance, and an HTML report.

本工具**不会**追踪单个细胞器、重建三维细胞器网络，也不会推断缺失的采集参数。

It does **not** track individual organelles, reconstruct 3D organelle networks,
or infer missing acquisition settings.

## Windows 最简使用方法 / Easiest Windows use

1. 解压 ZIP 文件。  
   Extract the ZIP.
2. 双击 `START_ORGANELLE_TRACE.bat`。  
   Double-click `START_ORGANELLE_TRACE.bat`.
3. 首次启动时，请等待本地运行环境完成配置。  
   On the first launch, wait while the local environment is prepared.
4. 在窗口中选择 TIFF 文件，只填写你确定的元数据，预览第 0 帧并在目标细胞内部单击，然后选择 **Start analysis（开始分析）**。  
   In the window, choose the TIFF, fill only metadata you know, preview frame 0
   and click inside the target cell, then select **Start analysis**.
5. 在所选结果文件夹中打开 `report.html`。  
   Open `report.html` in the selected results folder.

对于彼此独立的静态帧，请选择 **Choose TIFF sequence（选择 TIFF 序列）**，并选中属于同一次采集的全部 TIFF 文件。文件将按文件名进行自然排序（`frame2.tif` 位于 `frame10.tif` 之前），每个文件都会作为一个时间帧。所有文件必须具有相同的图像尺寸、通道数和像素类型。如果已知采集间隔，请填写 **Frame interval (s)（帧间隔，秒）**。输出文件 `input_sequence.csv` 会记录每一帧与源文件名之间的准确对应关系，以及每张源图像的 SHA-256 哈希值。

For separate static frames, select **Choose TIFF sequence** and choose all TIFF
files belonging to one acquisition. Files are ordered naturally by filename
(`frame2.tif` before `frame10.tif`), and every file becomes one time frame. All
files must have the same image size, channel count, and pixel type. Enter
**Frame interval (s)** if the acquisition interval is known.
The output `input_sequence.csv` records the exact frame-to-filename mapping and
SHA-256 hash of every source image.

## macOS / Linux 最简使用方法 / Easiest macOS and Linux use

macOS 不能运行 `.bat`。仓库提供了等价的 bash 启动器，首次运行会自动创建隔离环境，之后复用：

macOS cannot run `.bat`. The repository ships an equivalent bash launcher that
creates the isolated environment on first run and reuses it afterwards:

1. 解压 ZIP。从浏览器下载的压缩包带有 quarantine 标记，先清一次，否则 Gatekeeper 会拦截启动：
   Unzip, then clear the download quarantine flag once:
   ```bash
   xattr -dr com.apple.quarantine Organelle-Trace-Core
   ```
2. 双击 `START_ORGANELLE_TRACE.command`；或在终端中执行：
   Double-click `START_ORGANELLE_TRACE.command`, or run it from a terminal:
   ```bash
   cd Organelle-Trace-Core
   ./start_organelle_trace.sh
   ```
3. 首次启动会依次提示 `Using Python 3.x`、`Creating the local environment`、`Installing the analysis engine`，完成后自动打开窗口；后续启动直接进界面。
   The first launch prints `Using Python 3.x`, `Creating the local environment`,
   and `Installing the analysis engine`, then opens the window. Later launches
   skip straight to the GUI.
4. 若没有执行权限，先运行 `chmod +x start_organelle_trace.sh START_ORGANELLE_TRACE.command`。
   If the shell reports `permission denied`, run
   `chmod +x start_organelle_trace.sh START_ORGANELLE_TRACE.command` first.

启动器参数 / launcher options:

```bash
./start_organelle_trace.sh --setup-only          # 只建环境，不启动窗口 / set up without launching
./start_organelle_trace.sh --python /path/to/python3.12   # 指定解释器 / pick an interpreter
./start_organelle_trace.sh --reset               # 删掉 .venv 重装 / rebuild the environment
```

手动等价命令 / manual equivalent:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
python -m organelle_trace.gui
```

macOS 常见问题 / macOS troubleshooting:

- **要求 Python 3.10+**：启动器按 `python3.13` → `python3` 顺序查找；系统自带的 3.9 会被拒绝。推荐用 [python.org 的 macOS 安装包](https://www.python.org/downloads/macos/)（自带 Tk），或 Homebrew 的 `python@3.12`。
  Python 3.10+ is required (the system 3.9 is rejected). python.org's macOS
  installer bundles Tk; Homebrew users need `brew install python-tk@3.12`.
- **`ModuleNotFoundError: tkinter`**：Homebrew 的 Python 默认不含 Tk，安装 `python-tk@3.12`，或改用 python.org 版本。
  Homebrew Python ships without Tk by default.
- **Apple Silicon**：Cellpose 的 `gpu: true` 会自动使用 PyTorch 的 MPS 后端（无需 CUDA）；CPU 模式把 `gpu` 设为 `false`。
  On Apple Silicon, `gpu: true` selects PyTorch's MPS backend; set it to
  `false` for CPU.
- **关闭终端窗口会退出界面**：`.command` 是前台进程，日志就显示在该窗口里；需要常驻可改用 `nohup ./start_organelle_trace.sh > /tmp/organelle-trace.log 2>&1 &`。
  Closing the terminal window quits the GUI; use `nohup` to detach.
- **环境位置**：`./.venv`（已在 `.gitignore` 中），删除它即完全重置。
  The environment lives in `./.venv` and is gitignored; delete it to reset.

预览操作还会把 `preview_frame0.png` 写入结果文件夹。如果预览窗口为空白，请直接打开这个 PNG 文件：

The preview also writes `preview_frame0.png` into the results folder. If the
preview window is blank, open this PNG directly:

- 如果 PNG 显示正常，说明 TIFF 已被正确读取，仅 Tk 预览窗口渲染失败；
- a visible PNG means the TIFF was read correctly and only the Tk preview
  window failed to render;
- 如果 PNG 全黑或显示不正确，通常说明 **Axes（轴）**或 **Cell channel（细胞通道）**与 TIFF 不匹配：单张二维图像使用 `YX`，单通道时间序列使用 `TYX`，单张 RGB/通道后置图像使用 `YXC`，多通道时间序列使用 `TCYX`。静态 RGB TIFF 即使没有时间维度，其数组仍有三个维度，分别为高度、宽度和通道。
- a black or incorrect PNG usually means **Axes** or **Cell channel** does not
  match the TIFF (`YX` for one 2D image, `TYX` for a single-channel time stack,
  `YXC` for one RGB/channel-last image, and `TCYX` for a multi-channel time
  stack). A static RGB TIFF has three array dimensions even though it has no
  time dimension; those dimensions are height, width, and channel.

日志会记录所选通道、图像尺寸、强度最小值/最大值及显示范围，以便排查问题。

The log records the selected channel, image size, intensity minimum/maximum,
and display range for troubleshooting.

对于照明不均匀、衍射光晕或大范围环状背景，请将 **Background（背景）**保持为 `rolling_ball`。默认半径为 50 像素；对于约 500 × 500 像素的图像，40–80 像素是实用的起始范围。该半径通常应大于需要保留的前景结构。减小半径可以更贴合局部背景变化，但也可能去除真实的大范围荧光信号。

For uneven illumination, diffraction halos, or broad ring backgrounds, keep
**Background** set to `rolling_ball`. The default radius is 50 pixels; for a
roughly 500 x 500 image, 40-80 pixels is a practical starting range. The radius
should normally be larger than the foreground structure that must be retained.
Reducing the radius follows more local background variation but can also remove
real broad fluorescence.

只需安装一次 Python 3.10 或更高版本。无需激活 PowerShell，也无需手动输入命令。启动器会在解压后的文件夹内创建一个隔离环境，并在之后启动时重复使用。

Python 3.10 or newer must be installed once. No PowerShell activation or typed
commands are required. The launcher creates an isolated environment inside the
extracted folder and reuses it on later launches.

**Install Cellpose（安装 Cellpose）**按钮是可选的。Cellpose 和 PyTorch 的体积远大于 Core，因此只会在用户主动选择时下载。安装完成后启动器会立即下载当前选中的模型权重，进度条显示百分比、已下载字节、速度与剩余时间。

The **Install Cellpose** button is optional. Cellpose and PyTorch are much
larger than Core, so they are downloaded only when requested. After the packages
are installed the launcher immediately fetches the selected model weights; the
progress bar reports percentage, bytes transferred, speed, and ETA.

## 安装 / Installation

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
```

可选后端：

Optional backends:

```bash
pip install -e '.[cellpose]'
pip install -e '.[ilastik]'
```

### CPDINO 的额外依赖 / Extra dependency for CPDINO

`cpdino` 和 `cpdino-vitb` 还需要一个不在 PyPI 上的 `dinov3` 包。缺它时 cellpose 只会抛出一句含义不清的 `NameError: name 'dinov3_vitl16' is not defined`，而模型权重可能早已下载完成——**权重存在不等于能用**。`organelle-trace models list` 会把这种状态标成 `cached, unusable`。

`cpdino` and `cpdino-vitb` additionally need the `dinov3` package, which is not
on PyPI. Without it Cellpose only raises a bare
`NameError: name 'dinov3_vitl16' is not defined`, possibly after the weights were
already downloaded — a cached weight file is not a usable model.
`organelle-trace models list` marks that state as `cached, unusable`.

Windows 下一条命令搞定（会自动选解释器、避开不可写的 `%TEMP%`、失败时回退到复制安装）：

One command on Windows (picks the interpreter, works around an unwritable
`%TEMP%`, and falls back to copying when pip cannot build):

```powershell
.\scripts\install_dinov3.ps1
```

其他平台或其他解释器 / other platforms or interpreters:

```bash
git clone --depth 1 https://github.com/facebookresearch/dinov3
pip install --no-deps ./dinov3
```

`--no-deps` 是必要的：dinov3 声明的依赖会再拖一份 PyTorch 进来。

`--no-deps` matters: dinov3's declared dependencies would pull a second PyTorch.

不想装 dinov3 时，用 `cpsam_v2` 即可。在示例图（1760 × 1760，9 个细胞）上两者结果一致。

When you would rather not install dinov3, use `cpsam_v2`; on the reference
1760 x 1760 example both models found the same 9 cells.

Fiji、TrackMate、ilastik 和 Bio-Formats 仍属于外部应用程序，本项目不对其进行再分发。

Fiji, TrackMate, ilastik, and Bio-Formats remain external applications and are
not redistributed by this project.

## Cellpose 模型 / Cellpose models

权重下载由独立模块 `organelle_trace.model_manager` 负责，不依赖 Cellpose 自身的加载器：它会解析名称、下载到缓存目录、校验可选 SHA-256，并在缺失时明确报错，而不是像 Cellpose 那样静默切换到默认模型。本项目内置的模型名与 Cellpose 4.2.1.1 的 `MODEL_NAMES` 一致：

Weight download is handled by the standalone `organelle_trace.model_manager`
module rather than Cellpose's own loader: it resolves names, downloads into the
cache, verifies an optional SHA-256, and fails loudly instead of silently
falling back to a default model the way Cellpose does. The built-in names match
Cellpose 4.2.1.1's `MODEL_NAMES`:

| 名称 / name | 家族 / family | 主干 / backbone | 说明 / notes |
| --- | --- | --- | --- |
| `cpsam_v2` | cpsam | SAM ViT-L | 默认；无额外依赖 / default, no extra dependency |
| `cpsam` | cpsam | SAM ViT-L | 旧版权重，便于复现历史结果 / original weights for older comparisons |
| `cpdino` | cpdino | DINOv3 ViT-L | 最新的 DINOv3 家族模型 / newest DINOv3 family model |
| `cpdino-vitb` | cpdino | DINOv3 ViT-B | 更省内存的 DINOv3 变体 / smaller DINOv3 variant |

注意：Cellpose 当前并没有发布名为 `cpdino_v2` 的权重；`v2` 后缀属于 `cpsam_v2`，`cpdino` 本身就是 DINOv3 家族的最新命名。若上游以后新增名字，可用 `allow_unknown_model: true` 透传，或在该模块的目录中增加一条记录。

Note: Cellpose does not currently publish weights named `cpdino_v2`; the `v2`
suffix belongs to `cpsam_v2`, and `cpdino` is itself the newest name in the
DINOv3 family. If upstream adds a name later, pass it through with
`allow_unknown_model: true` or add one entry to the catalog.

CPDINO 系列使用 DINOv3 主干，`[cellpose]` 额外依赖不含它，需要先安装：

The CPDINO models use the DINOv3 backbone, which the `[cellpose]` extra does not
include:

```bash
pip install git+https://github.com/facebookresearch/dinov3
```

命令行管理 / CLI:

```bash
organelle-trace models list                       # 目录、缓存状态、大小 / catalog and cache state
organelle-trace models download cpdino            # 带进度条下载 / download with a progress bar
organelle-trace models path cpsam_v2              # 打印本地路径和 SHA-256 / local path plus SHA-256
organelle-trace run movie.ome.tif --config run.yaml --cellpose-model cpdino
```

配置 / configuration:

```yaml
segmentation:
  backend: cellpose
  cellpose:
    model: cpsam_v2            # 目录中的名字，或本地 .pth 绝对路径 / catalog name or local .pth path
    model_directory: null      # 覆盖缓存目录 / override the cache directory
    auto_download: true        # false 时缺权重直接报错 / fail instead of downloading
    expected_sha256: null      # 固定权重，防止上游漂移 / pin the weights
    allow_unknown_model: false # 允许透传上游新名字 / pass through a new upstream name
```

缓存位置依次取 `ORGANELLE_TRACE_MODEL_DIR`、`CELLPOSE_LOCAL_MODELS_PATH`、`~/.cellpose/models`，因此已由 Cellpose 图形界面下载过的权重会被直接复用。下载地址默认是 Hugging Face；若该主机无法连接，会改用环境变量 `HF_ENDPOINT`（例如 `https://hf-mirror.com`）以及 `hf-mirror.com`。空文件或网页错误页不会再被当成“已经下载完成”。下载先写入 `<名称>.part`，校验通过后再原子替换，中断不会留下看似完整的半截文件；支持 `Range` 续传。每次运行的 `provenance.json` 会记录 `segmentation.model`（名称、路径、字节数、SHA-256、是否本次下载），配合 `expected_sha256` 可固定上游模型版本。

The cache is resolved from `ORGANELLE_TRACE_MODEL_DIR`, then
`CELLPOSE_LOCAL_MODELS_PATH`, then `~/.cellpose/models`, so weights already
fetched by the Cellpose GUI are reused. Weights are fetched from Hugging Face.
If that host cannot be reached, the downloader tries `HF_ENDPOINT` (for example
`https://hf-mirror.com`) and then `hf-mirror.com`. An empty file or an HTML
error page is not treated as a finished download. Downloads go to `<name>.part` and are
atomically moved into place after verification, so an interrupted run never
leaves a truncated file that looks cached; `Range` resume is supported. Each run
records `segmentation.model` in `provenance.json` (name, path, bytes, SHA-256,
whether it was downloaded), which together with `expected_sha256` pins the exact
upstream weights.

## 快速开始 / Quick start

创建合成演示数据：

Create synthetic demonstration data:

```bash
python examples/generate_demo.py
organelle-trace inspect examples/demo.ome.tif --config examples/demo.yaml
organelle-trace run examples/demo.ome.tif --config examples/demo.yaml
```

结果将写入 `examples/results/`。

Results are written to `examples/results/`.

除 CSV 和标签图像外，Core 还会写出以下文件：

In addition to CSV and label images, Core writes:

- `overlay.ome.tif`：Fiji 可逐帧打开的 8 位显示用视频；
- `overlay.ome.tif`: an 8-bit display movie that Fiji can open frame by frame;
- `overlay_frame0.png`：第一帧的叠加图；
- `overlay_frame0.png`: first-frame overlay;
- `overlay_last_frame.png`：带有完整历史轨迹的最后一帧，并显示在 `report.html` 中；
- `overlay_last_frame.png`: final frame with the complete trajectory history,
  shown in `report.html`;
- `background_model_frame0.ome.tif`：估算得到的第一帧背景；
- `background_model_frame0.ome.tif`: estimated first-frame background;
- `background_corrected_frame0.ome.tif`：减去背景后的测量通道；
- `background_corrected_frame0.ome.tif`: measurement channel after subtraction;
- `segmentation_input_frame0.ome.tif`：实际传递给分割器的图像；
- `segmentation_input_frame0.ome.tif`: the exact image given to the segmenter;
- 青色表示细胞边界，黄色表示质心/历史轨迹，洋红色表示细胞器测量区域，
  白色数字表示细胞编号（未选中的细胞用灰色细边标出）；
- cyan cell boundary, yellow centroid/track history, magenta organelle
  measurement regions, and white cell numbers (other cells get a thin grey
  outline);

叠加图仅用于可视化。荧光数值始终根据原始灰度/强度平面计算，而不是根据彩色叠加图计算。滚动球实现采用与 Fiji 的 Subtract Background（减去背景）相同的亮目标/背景分离思路，并使用降采样灰度形态学运算来提高速度；它不会覆盖源 TIFF。为数据集采用新的半径之前，请先检查这三张诊断 TIFF。

The overlay is visualization-only. Fluorescence values are always calculated
from the original grayscale/intensity planes, not from the colored overlay.
The rolling-ball implementation follows the same bright-object/background
separation idea as Fiji Subtract Background and uses downsampled grayscale
morphology for speed; it does not overwrite the source TIFF. Review the three
diagnostic TIFFs before accepting a new radius for a dataset.

命令行界面（CLI）也接受包含静态 TIFF 帧的目录：

The CLI also accepts a directory containing static TIFF frames:

```bash
organelle-trace run path/to/tiff_frames --config analysis.yaml
```

## 元数据策略 / Metadata policy

读取器会根据嵌入的 OME/ImageJ/TIFF 元数据、可选的 Bio-Formats OME-XML 以及明确的 YAML 覆盖设置来解析数值，并记录每个数值、单位、来源和冲突。缺失的数值将保持为未知：

The reader resolves values from embedded OME/ImageJ/TIFF metadata, optional
Bio-Formats OME-XML, and explicit YAML overrides. It records the value, unit,
source, and conflicts. Missing values remain unknown:

- 缺少像素尺寸时，输出将继续使用像素作为单位；
- missing pixel size means output remains in pixels;
- 缺少时间间隔时，输出将继续使用帧作为单位；
- missing time interval means output remains in frames;
- 缺少曝光时间/增益信息时，无法对不同文件进行可靠的绝对比较；
- missing exposure/gain prevents defensible absolute comparison across files;
- 如果自动曝光发生变化但未被记录，则无法通过计算方法进行校正。
- a changing but unrecorded auto-exposure cannot be corrected computationally.

手动填写的元数据将保存在分析配置中；原始图像不会被修改。

Manual metadata is stored in the analysis config; the original image is never
modified.

## 后端接口约定 / Backend contract

每个分割器都返回一个标签图像 `uint32[T,Y,X]`，其中 0 表示背景。每个追踪器都返回包含 `track_id`、`frame`、`label_id` 以及连接/QC 信息的数据行。定量过程不依赖于特定后端。

Every segmenter returns a label image `uint32[T,Y,X]`, with zero as background.
Every tracker returns rows with `track_id`, `frame`, `label_id`, and link/QC
information. Quantification is backend-independent.

由于 0.2 版本每次只定量一个选定细胞，包含多条轨迹的视频必须设置 `tracking.target.initial_point_xy: [x, y]` 或 `tracking.target.initial_label`。该坐标点按第 0 帧解释，并且必须位于目标细胞掩膜内部。

Because 0.2 quantifies one selected cell, a movie with multiple tracks must set
either `tracking.target.initial_point_xy: [x, y]` or
`tracking.target.initial_label`. The point is interpreted in frame 0 and must
fall inside the desired cell mask.

Cellpose 是可选组件，初始使用预训练模型。只有在代表性图像显示出系统性的分割失败后，才需要进行微调。训练需要图像及其实例掩膜（0=背景，1..N=目标），仅有未标注的荧光图像是不够的。

Cellpose is optional and starts from a pretrained model. Fine-tuning is only
needed after representative images show systematic segmentation failures.
Training requires images plus instance masks (0=background, 1..N=objects), not
unlabelled fluorescence images alone.

## 与 Fiji、TrackMate 和 ilastik 的互操作性 / Fiji, TrackMate, and ilastik interoperability

- Fiji/Bio-Formats 可将厂商专有文件转换为 OME-TIFF，或用于审查元数据。建议保留原始厂商文件，因为导出为通用 TIFF 时可能已经丢失采集参数。
- Fiji/Bio-Formats may convert a vendor file to OME-TIFF or audit metadata.
  Prefer retaining the original vendor file because a generic TIFF export may
  already have lost acquisition settings.
- Fiji 或其他编辑器可提供整数标签 TIFF。当 TIFF 报告的堆栈轴含义不明确时，请选择 `segmentation.backend: imported` 并明确指定其轴。
- Fiji or any other editor may provide an integer label TIFF. Select
  `segmentation.backend: imported` and provide its axes explicitly when the
  TIFF reports an ambiguous stack axis.
- ilastik 可提供 HDF5 前景概率图。请选择 `segmentation.backend: ilastik`；Core 会记录并应用概率阈值及实例后处理。
- ilastik may provide an HDF5 foreground probability map. Select
  `segmentation.backend: ilastik`; Core records and applies the probability
  threshold and instance post-processing.
- TrackMate 可使用其 Label Image Detector（标签图像检测器）读取 Core 的标签图像。如需将人工检查后的轨迹导回 Core，请导出/转换为至少包含 `track_id,frame,label_id` 的 CSV，然后选择 `tracking.backend: imported`。可选列包括 `link_iou`、`displacement_px`、`area_change_fraction` 和 `gap_frames`。
- TrackMate may consume Core's label image using its Label Image Detector. To
  bring reviewed tracks back, export/convert a CSV with at least
  `track_id,frame,label_id`, then select `tracking.backend: imported`. Optional
  columns are `link_iou`, `displacement_px`, `area_change_fraction`, and
  `gap_frames`.

外部应用程序只是适配器，并非隐藏的测量引擎：最终的强度、QC 和归一化始终由 Core 重新计算。

External applications are adapters, not hidden measurement engines: final
intensity, QC, and normalization are always recomputed by Core.

## 科学性保障 / Scientific safeguards

- 二值掩膜仅用于选择像素；绝不会从二值图像中测量强度。
- Binary masks select pixels; intensity is never measured from a binary image.
- 仅用于分析的去噪不会修改测量分支。
- Analysis-only denoising never modifies the measurement branch.
- QC 只会创建标记，不会在无提示的情况下删除帧。
- QC creates flags and does not silently delete frames.
- 未实现逐细胞最小值—最大值缩放，因为这种处理会破坏振幅差异。
- Per-cell min-max scaling is not implemented because it destroys amplitude
  differences.
- 所有实际生效的参数、软件包版本、输入哈希值和元数据来源都会写入运行溯源记录。
- All effective parameters, package versions, input hashes, and metadata
  sources are written into the run provenance.

## 输出 / Output

```text
results/
├── metadata.json
├── provenance.json
├── measurements.csv
├── cells_by_frame.csv
├── tracks.csv
├── cells.csv
├── qc.csv
├── cell_labels.ome.tif
├── organelle_labels.ome.tif
└── report.html
```

`cells.csv` 为每个细胞占一行，列出编号、出现帧数、首末帧和平均面积，`selected`
列标出实际被定量的那个细胞。

`cells.csv` has one row per cell with its number, frame count, first/last frame,
mean area, and a `selected` column marking the cell that was quantified.

`cells_by_frame.csv` has one row per cell per frame: `cell_number`, `frame`,
`area_px`, `area_um2` (empty when no pixel size or DPI is known), `centroid_x`,
`centroid_y`, `is_target`, and the intensity columns for the quantified target.
`measurements.csv` is still the quantified target series.

Set `input.dpi` when you know dots per inch instead of µm/px. The conversion is
`µm/px = 25400 / DPI`. If `pixel_size_um` (or the x/y fields) is also set, that
pixel size is used and the log says DPI was ignored. Gaussian background
`sigma_px` defaults to 60.

## 细胞编号 / Cell numbering

编号就是追踪 ID，因此同一个编号在整段影像中始终指向同一个细胞。默认只标出正在追踪的那一个细胞（绿边、品红填充、黄字和质心）。需要先认细胞时，把 `label_all` 设为 `true`，每个细胞都会编号。

The number is the tracking id, so it stays on the same cell for the whole movie. The default overlay draws only the cell being followed (green outline, magenta fill, yellow number and centroid). Set `label_all: true` when you still need a number on every cell in order to choose the target.

```yaml
output:
  cell_numbers:
    enabled: true              # false 则不画编号
    color: [255, 230, 0]       # 数字颜色 RGB
    scale: null                # null = 按图像尺寸自动选择 1-6
    label_all: false           # true = 给每个细胞编号，便于挑选目标

tracking:
  target:
    cell_number: 3             # 用编号选细胞，优先于 initial_point_xy
```

在界面中，**Target cell #** 输入框可以代替点击选细胞：先点 **Preview and select
cell** 生成叠加预览、读出编号，再填入该编号即可。编号超出范围时运行会报错并列出
可用的编号。

In the GUI, the **Target cell #** field can replace clicking: use **Preview and
select cell** to see the numbered overlay, then type the number. An unknown
number fails fast and lists the available numbers.

## 作为 AI skill 使用 / Use as an AI skill

`skills/organelle-trace-core/` 是一个自包含的 agent skill：`SKILL.md` 加上参考文档和两个脚本。加载它的 AI 可以直接按流程操作这个流水线，不必先读源码。

`skills/organelle-trace-core/` is a self-contained agent skill: `SKILL.md` plus
reference documents and two helper scripts. An agent that loads it can drive the
pipeline without reading the source first.

- `SKILL.md`：frontmatter（`name`、`description`）与六步工作流程；
- `SKILL.md`: frontmatter (`name`, `description`) and the six-step workflow;
- `references/config-reference.md`：每个配置键的类型、默认值与约束；
- `references/config-reference.md`: every config key with type, default, and constraint;
- `references/outputs.md`：输出文件地图与测量列含义；
- `references/outputs.md`: output file map and the measurement column glossary;
- `references/troubleshooting.md`：症状 → 原因 → 处理；
- `references/troubleshooting.md`: symptom → cause → fix;
- `scripts/check_ready.py`：以 JSON 报告环境与模型缓存状态（不下载任何东西）；
- `scripts/check_ready.py`: JSON readiness report, downloads nothing;
- `scripts/summarize_outputs.py`：以 JSON 概括一个结果文件夹。
- `scripts/summarize_outputs.py`: JSON summary of a results folder.

把这个目录放到你的 agent 读取 skill 的位置即可，例如 `~/.claude/skills/organelle-trace-core` 或所用 harness 的 skills 目录。请保留整个目录：参考文档是按需加载的。

Copy the directory wherever your agent looks for skills, e.g.
`~/.claude/skills/organelle-trace-core` or your harness's skills directory. Keep
the whole directory: the references are loaded on demand.

## 用于生物学研究前的验证 / Validation before biological use

请建立一套具有代表性的验证集，涵盖不同成像日期、信号水平、背景、细胞密度、边缘情况和处理组。将掩膜与轨迹同人工标注的真实值进行比较，并将荧光数值同参数固定的 Fiji 工作流程进行比较。不能把视觉上看似合理的叠加图视为验证结果。

Create a representative validation set spanning imaging days, signal levels,
backgrounds, cell densities, edge cases, and treatment groups. Compare masks
and tracks with manual ground truth and compare fluorescence values with a
locked Fiji workflow. Do not treat a visually plausible overlay as validation.

## 关于人工智能工具的使用 / About the employment of artificial intelligence tools

本项目部分代码借助人工智能辅助生成，整体架构与业务流程由本人独立设计并调试。

This project uses artificial intelligence to assist with partial code writing. The overall architecture and workflow are independently designed and debugged by the author.
