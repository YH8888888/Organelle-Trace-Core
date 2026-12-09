# Changelog

All notable changes to Organelle Trace Core are documented here.

## Unreleased

## 0.3.0 - 2026-12-09

自 v0.2.0 以来：下载会真正开始并核对完整性，镜像按顺序兜底，叠图默认只跟随一个细胞，并增加高斯 σ、DPI 和按细胞 CSV。

Since v0.2.0: downloads actually start and are checked, mirrors fall back in order, the overlay follows one cell by default, and gaussian σ, DPI, and a per-cell CSV were added.

### 亮点 / Highlights

- **高斯背景 σ 默认 60 px。** GUI 可以单独设置 sigma。原先选择 gaussian 时静默使用 25，样图只分出 8 个细胞；σ = 60 时为 9 个。滚动球半径仍是独立字段，只在对应方法下可编辑。
- **Gaussian background σ defaults to 60 px.** The GUI has its own sigma field. Choosing gaussian used to keep the hidden value 25, which found 8 cells on the sample instead of 9. Rolling-ball radius stays a separate field and is enabled only for that method.
- **DPI 与真实面积。** `µm/px = 25400 / DPI`。同时填写像素尺寸时以像素尺寸为准，并写入日志。两者都没有时，`area_um2` 留空。
- **DPI and real area.** `µm/px = 25400 / DPI`. An explicit pixel size wins and is logged. With neither, `area_um2` stays empty.
- **按细胞 CSV。** `cells_by_frame.csv` 每个细胞每一帧一行。分析结束时，GUI 日志和完成对话框显示找到了多少个细胞。`measurements.csv` 仍是被定量的那条轨迹。
- **Per-cell CSV.** `cells_by_frame.csv` is one row per cell per frame. The GUI log and completion dialog report how many cells were found. `measurements.csv` is still the quantified target.
- **叠图默认只标正在追踪的一个细胞**（绿边、品红填充、跨帧稳定的编号和质心）。需要认细胞时把 `label_all` 设为 true。Fiji 宏 `scripts/fiji_overlay.ijm` 与 Python 叠图一致。
- **The overlay follows one cell by default** (green outline, magenta fill, stable number and centroid). Set `label_all: true` to number every cell. `scripts/fiji_overlay.ijm` matches the Python overlay.
- **权重下载会开始，并且能发现残缺文件。** 远小于公布体积的文件是未完成，不是已缓存。公开下载核对体积和 SHA-256。
- **Weight downloads start, and a stub is not treated as cached.** Public downloads check size and SHA-256.

### 变更详情 / What changed

- **下载与镜像 / Downloads and mirrors.** Hugging Face 失败后依次尝试 `HF_ENDPOINT`、sufy CDN 和 hf-mirror；已经失败的主机上的重定向不再跟随。PyPI 依次尝试官方源、清华 TUNA、阿里云和中科大。dinov3 源码 zip 依次尝试 GitHub、ghfast 和 gh-proxy，并核对 `backbones.py` 的 SHA-256。可用 `ORGANELLE_TRACE_MODEL_URL`、`ORGANELLE_TRACE_MODEL_URLS`、`ORGANELLE_TRACE_PYPI_INDEXES`、`ORGANELLE_TRACE_DINOV3_URLS` 替换默认列表。
- **Downloads and mirrors.** After Hugging Face fails, the client tries `HF_ENDPOINT`, the sufy CDN, and hf-mirror, and does not follow a redirect back onto a host that already failed. pip tries PyPI, Tsinghua TUNA, Aliyun, and USTC. dinov3 zips try GitHub, ghfast, and gh-proxy, and `backbones.py` must match its SHA-256. `ORGANELLE_TRACE_MODEL_URL`, `ORGANELLE_TRACE_MODEL_URLS`, `ORGANELLE_TRACE_PYPI_INDEXES`, and `ORGANELLE_TRACE_DINOV3_URLS` replace those lists.
- **Windows 安装 / Windows install.** GUI 的 Install Cellpose 在 `pythonw` 下改用旁边的 `python.exe`，丢弃无效标准输入，并按 UTF-8 读取 pip 输出。启动失败会弹出错误，而不是进度条一直转、权重却从未下载。
- **Windows install.** Install Cellpose under `pythonw` uses the sibling `python.exe`, discards the invalid stdin handle, and reads pip output as UTF-8. A failure to start pip is shown, instead of a spinner that never fetches weights.
- **DINOv3.** `models list` 和 GUI 在权重已缓存但缺少 dinov3 时标明不可用（界面状态为 `dinov3 is missing`），下载按钮也会先检查。`scripts/install_dinov3.ps1` 和 `python -m organelle_trace.dinov3_setup` 安装经过校验的源码 zip，并修正 `torch.__version__` 与元组比较的错误。`--help` 只打印帮助，不会开始安装。
- **DINOv3.** `models list` and the GUI say the model is unusable when the weight is cached but dinov3 is missing (the GUI status is `dinov3 is missing`). The download button checks first. `scripts/install_dinov3.ps1` and `python -m organelle_trace.dinov3_setup` install a verified source zip and patch the `torch.__version__` comparison. `--help` prints help and does not install.
- **单细胞叠图与编号 / One-cell overlay and numbers.** 编号是追踪 ID，跨帧不变。`cells.csv` 每个细胞一行（编号、帧范围、平均面积、是否被选中），`report.html` 有同样的表。`tracking.target.cell_number` 和 GUI 的 Target cell # 按编号选择，优先于点击坐标。大半径滚动球不再在平滑背景上压出同心环。显示使用 ImageJ Enhance Contrast 0.35% 和 gamma 0.60。
- **One-cell overlay and numbers.** The number is the track id and stays on the same cell. `cells.csv` is one row per cell, and `report.html` has the same table. `tracking.target.cell_number` and the GUI Target cell # field win over a click. A large rolling-ball radius no longer paints concentric rings. Display uses ImageJ Enhance Contrast 0.35% and gamma 0.60.
- **面积、DPI 与按帧表格 / Area, DPI, and the per-frame table.** `cells_by_frame.csv` 含 `cell_number`、`frame`、`area_px`、`area_um2`、`centroid_x`、`centroid_y`、`is_target`，以及已定量细胞的强度列。CLI 增加 `--dpi` 和 `--background-sigma`。
- **Area, DPI, and the per-frame table.** `cells_by_frame.csv` has `cell_number`, `frame`, `area_px`, `area_um2`, `centroid_x`, `centroid_y`, `is_target`, and intensity columns for the quantified cell. The CLI adds `--dpi` and `--background-sigma`.
- **界面修正 / GUI fixes.** 换一张 TIFF 会清空上次的 Target X/Y 和细胞编号。模型下拉框每个目录名只出现一次（`cpsam_v2 — Cellpose-SAM v2`）。预览里点在偏暗像素上会立刻警告，正式分析前还会再问一次。没有选择图像时，Start / Preview / Inspect 不会创建结果目录和 `analysis.generated.yaml`。Linux 上缺少 tkinter 时，启动脚本会提示 `apt install python3-tk`，或用 uv 的 Python 配合 `--python`。系统有文泉驿或 Noto CJK 字体时，文件框可以显示中文目录名。
- **GUI fixes.** Choosing a new TIFF clears the previous Target X/Y and cell number. Each catalog model appears once (`cpsam_v2 — Cellpose-SAM v2`). A dim preview click warns immediately, and Start asks again before the long run. With no image, Start / Preview / Inspect do not create the results folder or `analysis.generated.yaml`. If tkinter is missing, the Linux launcher names `apt install python3-tk` and a uv `--python` interpreter. WenQuanYi or Noto CJK, when installed, is used for the file dialog.
- **基线 / Baseline.** GUI 基线默认从 `0,1,2,3,4` 改为 `0`。超出影片的帧会被丢掉；如果基线覆盖了每一帧，则去掉最后一帧并在日志里警告，避免把处理后的那一帧算进自身基线。
- **Baseline.** The GUI baseline default changed from `0,1,2,3,4` to `0`. Frames past the movie are dropped. If the baseline would cover every frame, the last frame is removed and a warning is logged, so an after frame is not its own reference.
- **其它 / Also.** 版本号在 `pyproject.toml` 和 `organelle_trace.__version__` 中同为 0.3.0（v0.2.0 发布时溯源记录曾写成 0.1.0）。新增 `skills/organelle-trace-core/`，供代理读取配置、输出和排错说明。
- **Also.** `pyproject.toml` and `organelle_trace.__version__` are both 0.3.0 (the v0.2.0 package had briefly recorded 0.1.0 in provenance). `skills/organelle-trace-core/` documents config, outputs, and troubleshooting for an agent.

### 升级注意 / Upgrade notes

- 未写 `sigma_px` 时，高斯背景从 25 px 改为 **60 px**。GUI 打开时的背景方法现在是 **gaussian**（σ = 60，半径框禁用）。YAML 里如果完全不写 `background.method`，配置默认仍是 `rolling_ball`；要和界面一致，请写成 `gaussian`。
- When `sigma_px` is omitted, gaussian background changes from 25 px to **60 px**. A freshly opened GUI now starts on **gaussian** (σ = 60, radius disabled). A YAML file that omits `background.method` still defaults to `rolling_ball`; set `method: gaussian` to match the GUI.
- GUI 基线默认是 `0`，不再是 `0,1,2,3,4`。两帧的处理前/处理后堆栈不会再把处理后的那一帧放进基线。
- The GUI baseline default is `0`, not `0,1,2,3,4`. A two-frame before/after stack no longer treats the after frame as baseline.
- 新增 `cells_by_frame.csv`。`measurements.csv` 和 `cells.csv` 仍在。
- `cells_by_frame.csv` is new. `measurements.csv` and `cells.csv` are unchanged.
- 同时设置像素尺寸和 DPI 时，**像素尺寸优先**，日志会写明 DPI 被忽略。都没有时，µm² 列为空，而不是 0。
- If both a pixel size and a DPI are set, **the pixel size wins** and the log says DPI was ignored. With neither, the µm² column is empty, not zero.
- 叠图默认只画目标细胞。要给每个细胞编号，设置 `output.cell_numbers.label_all: true`，或勾选 Label every cell。
- The overlay draws only the target cell unless `output.cell_numbers.label_all` is true (or the GUI box Label every cell is checked).

### 安装 / Install

```bash
./start_organelle_trace.sh
pip install -e '.[cellpose]'
organelle-trace models download cpsam_v2
python -m organelle_trace.dinov3_setup   # 仅 cpdino / cpdino-vitb 需要
```

### 验证 / Verification

- `pytest`：75 通过。/ `pytest`: 75 passed.
- 样图 `user_sample_01.tif`（YXC，细胞通道 2，`cpsam_v2`，gaussian，σ 使用默认 60）：**9 个细胞**。DPI 300 的示例换算写入 `cells_by_frame.csv` 的 `area_um2`。
- Sample `user_sample_01.tif` (YXC, cell channel 2, `cpsam_v2`, gaussian, sigma left at the new default 60): **9 cells**. An example DPI of 300 fills `area_um2` in `cells_by_frame.csv`.

## 0.2.0 - 2026-12-07

- independent `model_manager` module for Cellpose weights: catalog, cache lookup,
  resumable streaming download, optional SHA-256 pinning, and progress callbacks;
- selectable Cellpose model (`cpdino`, `cpdino-vitb`, `cpsam_v2`, `cpsam`) in the
  GUI dropdown, YAML config, and `--cellpose-model` CLI flag;
- determinate download progress bar in the GUI and a single-line CLI reporter;
- model name/checksum validation instead of Cellpose's silent fallback;
- `provenance.json` now records the exact weight file, size, and SHA-256;
- macOS/Linux bash launchers (`start_organelle_trace.sh`,
  `START_ORGANELLE_TRACE.command`) with the same first-run setup flow as the
  Windows `.bat`, plus `--setup-only`, `--python`, and `--reset` options.

## 0.1.0 - 2026-07-13

First usable public alpha release.

- TIFF/OME-TIFF and naturally sorted static-TIFF sequence input;
- automatic axes and RGB signal-channel suggestions;
- threshold, imported-mask, ilastik, and optional Cellpose segmentation;
- selected-cell tracking, fluorescence quantification, QC, and normalization;
- Fiji-style rolling-ball background separation and preprocessing diagnostics;
- CSV, OME-TIFF label images, track/organelle overlays, and HTML reports;
- Windows graphical launcher and reproducible YAML/JSON provenance outputs.
