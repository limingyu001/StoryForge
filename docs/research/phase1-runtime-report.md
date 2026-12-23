# 阶段一报告：运行时统一 + OpenCV 审计 + 黄金样本回归

> 日期：2026-12-23 · 对应方案：`docs/research/packaging-release-plan.md` 阶段一 · 本报告不含任何真实密钥。
> 后续状态注记（文档审查更新）：本报告是阶段一的**历史快照**。① `requirements-lock.txt` 已在阶段二重新生成为 39 行（sha256 `8da4e4ce6c881df436f66eb32005755f2dd48eddff3d3b9baa78eccd5a4e23c3`）；② `psycopg2-binary`、`pgvector` 已从 `backend/requirements.txt` 移除（`psycopg2-binary` 仅保留在 `requirements-dev.txt` 供迁移/测试）；③ 打包用 `python312._pth` 现写入 `site-packages`、`..\\app\\backend`、`..\\app\\analysis_engine`、`import site`（`scripts/package-windows.mjs`）；④ 文中测试通过数为阶段一时点数据，未在本轮复跑。

## 1. 结论摘要

| 项目 | 结果 |
| --- | --- |
| 统一运行时 | 后端与分析引擎合并为一套 Python 3.12.4 依赖（numpy 统一为 2.5.5），单一 venv 与单一 embeddable `site-packages` 均验证可用 |
| 依赖清单 | `backend/requirements.txt`（统一运行依赖，显式 `certifi`，移除 `pytest`）；`backend/requirements-dev.txt`（仅测试）；`backend/requirements-lock.txt`（阶段一时点 41 行精确锁定，sha256 `42a608ab…`；阶段二已重新生成为 39 行，sha256 `8da4e4ce…`） |
| OpenCV 审计 | **保留 `opencv-python==4.11.0.86`**：`scenedetect 0.7.3` 包入口强制 `import cv2`，`AdaptiveDetector`/`SceneManager` 依赖 `cv2.cvtColor/cv2.resize`；移除必须替换场景检测实现，无法保证确定性产物不变 |
| 兼容性 | 旧环境、统一 venv 与 embeddable 运行时下引擎 191 项测试通过（14 跳过）；旧环境与统一 venv 后端 591 项通过（1 跳过）；`--check-env` 在 embeddable 运行时下全部 OK |
| 黄金样本回归 | 3 个样本严格差异 0、结构差异 0；仅 12–19 处浮点噪声（最大绝对差 `2.27e-13`，numpy 2 归约顺序）；抽帧/场景边界/VAD/帧差/文件哈希全部一致 |
| 实测体积 | embeddable 含 OpenCV 统一运行时原始 **311.8 MiB**（清理 `__pycache__` 后 270.7 MiB）；不含 OpenCV 原始 203.5 MiB（清理后 162.5 MiB）；OpenCV 净贡献 108.3 MiB |

## 2. 依赖与运行时统一

- 新建干净环境（`build/phase1/unified-venv`、`build/phase1/runtime-venv`、`build/phase1/runtime/with-opencv`），**未复用**旧的 `backend/.venv` 与 `backend/analysis_engine/.venv`。
- 统一运行依赖（`backend/requirements.txt`）：
  - 后端：fastapi 0.115.6、uvicorn[standard] 0.34.0、SQLAlchemy 2.0.36、pydantic 2.10.4、pydantic-settings 2.7.1、python-multipart 0.0.20、Pillow 11.3.0、fonttools 4.69.1、brotli 1.2.1、httpx 0.28.1、numpy 2.5.5；显式声明 `certifi==2026.11.20`。（原文“`psycopg2-binary==2.9.10`、`pgvector==0.3.6` 按阶段计划暂留”已被阶段二覆盖：二者已从运行时依赖移除。）
  - 引擎：numpy 2.5.5（与后端统一）、opencv-python 4.11.0.86（审计后保留）、scenedetect 0.7.3、onnxruntime 1.31.0、requests 2.34.2。
  - `pytest==8.3.4` 移至 `backend/requirements-dev.txt`（`-r requirements.txt`），不再进入运行依赖。
- `backend/analysis_engine/requirements.txt` 改为 `-r ../requirements.txt`；`backend/analysis_engine/requirements-lock.txt` 改为指向统一 lock 的说明，避免残留旧的 numpy 1.26 快照。
- `backend/analysis_engine/storyforge/doctor.py`：
  - 取消强制 venv 检查，改为报告 `venv` 或 `unified/embeddable`，依赖继续用 `importlib.metadata` 校验；
  - 移除 `numpy < 2` 限制（numpy 2.5.5 已通过测试与黄金回归）。
- 组装方式（按方案 2.4）：Python 3.12.4 embeddable（`python-3.12.4-embed-amd64.zip`，10.6 MiB）解压后，`python312._pth` 写入 `python312.zip / . / site-packages / import site`，用 `pip install --no-deps --target site-packages -r backend/requirements-lock.txt` 安装单一依赖集，不安装 pip。
- 同一套 embeddable Python 验证：
  - 引擎黄金回归全流程运行并 PASS；
  - 引擎全量测试 191 项通过（14 跳过；验证用 `python312._pth` 以相对路径追加 `../../../../backend/analysis_engine` 与 `../../../../backend`，阶段四按 `resources/app` 布局配置）；
  - `import app.main` 成功（`StoryForge API`）；
  - 引擎 `--check-env` 全部 OK（含 `Python runtime: unified/embeddable`）。

## 3. OpenCV 审计结论与证据

**结论：保留 `opencv-python`，本阶段不做替代改造。**

1. `scenedetect 0.7.3` 强制依赖 cv2：
   - `scenedetect/__init__.py:25` 顶层 `import cv2`（失败即 `ModuleNotFoundError`）；`platform.py:29`、`common.py:72`、`scene_manager.py:84`、`detectors/content_detector.py:22` 等均顶层导入；pip 元数据声明 `Requires-Dist: opencv-python`；
   - 当前 `AdaptiveDetector` 继承 `ContentDetector`，实际调用 `cv2.cvtColor(frame, COLOR_BGR2HSV)`；
   - `SceneManager` 默认自动降采样（宽度 ≥256 触发 `cv2.resize(..., INTER_LINEAR)`），场景边界依赖该数值路径；
   - 所谓 `pyav` 只是可选后端，不能绕过包顶层 `import cv2`，`SceneManager`/`ContentDetector` 仍调用 cv2；0.7.3 无 ffmpeg backend。
2. 引擎内 cv2 直接调用点：
   - `storyforge/visual.py`：`scan_frame_stats`（`cv2.imread` 灰度、`cv2.Laplacian`）、`_prepare_model_frame`/`_compose_grid`（`INTER_AREA` 缩放、`cv2.imencode` JPEG、`FONT_HERSHEY_SIMPLEX` 标注）、`_near_duplicate_signature`（灰度解码 + 32×32 `INTER_AREA`）、`_write_jpeg`；
   - `storyforge/image_analysis.py`：`cv2.imdecode` 仅取宽高（Pillow 可低风险替代，但需 `ImageOps.exif_transpose` 才与 OpenCV 自动方向一致）；
   - `storyforge/doctor.py` 与 4 个测试文件（夹具生成/尺寸断言）。
3. 等价性评估：JPEG 解码/编码、灰度转换、`INTER_AREA` 缩放、Hershey 字体、近重复判定均**不能保证像素级一致**，可能改变 `FrameStat.diff/std/blur`、`excluded_ranges`、`change_signals`、抽帧时间点与场景边界；仅 Laplacian 本身可用 NumPy `reflect` 卷积逐值复现。
4. 因此按方案“不能替代则记录原因”与用户约束（不接受确定性产物变化），保留 OpenCV；净体积成本 **108.3 MiB**（`cv2` 目录 108.1 MiB + dist-info 0.2 MiB），已计入下表。

## 4. 黄金样本回归

**工具**：`backend/analysis_engine/scripts/golden_regression.py`（新增，`record` / `compare`）。在进程内绑定 `model_gateway` 的 `MockTransport`，按请求内容回放固定响应（帧描述、镜头摘要、汇总、ASR），不访问云端；模型输出不参与语义对比。

**样本**：`backend/analysis_engine/vedio/` 的 3 个 mp4（`gqq视频1`、`gqq视频3`、`重邮自由搏击`，本地忽略文件）。

**严格对比项**（任何差异即失败）：
- 原始场景切分与精修后片段边界（`detect_segments`、最终 segments spans/ids）；
- 逐点帧统计 `diff / std / blur`（数值容差 `max(1e-6, 1e-9*max(|a|,|b|))`，仅接受浮点噪声）；
- 抽帧结果：帧 id/时间点/`requested_ms`/`extracted_ms`/`approximate`/`reason`/`change_signal_id`/`near_duplicate_of`；
- 变化信号（峰值、区间、强度、选中帧）、排除区间；
- 音频：CED 事件（标签、分数、区间、备选）、音频片段、VAD 区间、utterance 区间/ASR 区间/状态；
- 产物文件 sha256 与大小：`frames/`、`frames_model/`、`frames_grid/`、`media/`、`clips/`。

**结构校验项**（只比结构不比语义）：`analysis_detail.json` / `search_index.json` 的 key/类型/列表长度与条目 key 集合、`index_bytes`、`validate_outputs.validate()` 结果、结果状态与 warning code。

**结果**（旧引擎 venv：numpy 1.26.4 / opencv 4.11.0.86 → 统一 embeddable 运行时：numpy 2.5.5 / opencv 4.11.0.86 / Pillow 11.3.0）：

| 样本 | 严格差异 | 浮点容差项 | 最大绝对差 | 结构差异 | 结果 |
| --- | --- | --- | --- | --- | --- |
| gqq视频1 | 0 | 18 | 2.27e-13 | 0 | PASS |
| gqq视频3 | 0 | 12 | 1.14e-13 | 0 | PASS |
| 重邮自由搏击 | 0 | 19 | 2.27e-13 | 0 | PASS |

浮点容差项均为 `frame_stats[].blur/std` 的末位差异（numpy 2 归约顺序），所有帧图像、`frames_model` JPEG、音频片段与媒体文件的 sha256 完全一致。

**哈希清单**（产物在本地 `build/phase1/golden/`，已被 `.gitignore` 忽略；每个目录含 `sha256_manifest.json` 与 `MANIFEST.sha256`）：

| 文件 | sha256 |
| --- | --- |
| `baseline/MANIFEST.sha256` | `2df0f3ebb13810724576122c5ae56e646cdaff704452574c476b86a5ae2b6c16` |
| `baseline/sha256_manifest.json` | `3db76269b6fbf6adcee4acb8ca260b382b94bebdb9bc346cd49ca6ed139c5b4a` |
| `baseline/index.json` | `3b0170a8eacc7a51da567d47766f800068c7cdd69f79513672e311e6f923d2c6` |
| `unified/MANIFEST.sha256` | `60f942286eaaabdc13643e0d0f2606b4423a64f45a17467659b2c2533c5c22a9` |
| `unified/sha256_manifest.json` | `5012b9f3f7b8c0c2a8ff5e968bf0912545a818a08fdfb22307d98edd4ead5951` |
| `unified/index.json` | `3fc97179d82638432386c50eb42c138b68de62e7e277bf2c12298f6495da8474` |
| `compare-report/compare_report.json` | `f14b22f9f90b648e3a286b9198f6bf2a68484aa9f0e395250cf10759132f6bb2` |
| `compare-report/compare_report.md` | `115a5ddc0f579c8e1e3600c40e4980227fb2270721a64f075fd4c3eb22e36ad8` |
| `compare-report/MANIFEST.sha256` | `4c502353d08cb997c4187fdda4edf6c23a0c179a32eca59b639622c532d64a9b` |

## 5. 统一运行时组装体积实测

完整数据见 `build/phase1/runtime-size-report.json`（sha256 `6f793e3eee728259b4218d1168b14621f2b431904de4dbf9cb98552dd6a23dcf`）。

| 组成 | 实测（MiB，1 MiB = 1,048,576 B） |
| --- | --- |
| embeddable Python 3.12.4 + 启动器（不含 site-packages） | 21.3 |
| site-packages（含 OpenCV，原始） | 290.5 |
| **统一运行时合计（含 OpenCV，原始）** | **311.8**（326,930,435 B，5592 文件） |
| 其中 `__pycache__` 可清理 | 41.1 |
| 统一运行时合计（含 OpenCV，清理 `__pycache__` 后） | 270.7 |
| OpenCV 净贡献（`cv2` 108.1 + dist-info 0.2） | 108.3 |
| site-packages（不含 OpenCV，原始） | 182.2 |
| 运行时合计（不含 OpenCV，原始 / 清理后） | 203.5 / 162.5 |
| embeddable zip 下载包 | 10.6 |

已知随包组件（同机实测，供阶段四参考）：

| 组件 | 大小（MiB） |
| --- | --- |
| CED 目录（`ced-cli.exe` + `ced-base-f16.gguf` 等，完整内嵌不量化） | 165.6 |
| Silero VAD `silero_vad.onnx` | 2.1 |
| `backend/bin/resvg.exe` | 3.8 |
| `frontend/dist` | 8.9 |
| 内置 effect manifests | 0.1 |
| `storage/asset_library` 种子 | 0.1 |
| 当前本机 FFmpeg full（`ffmpeg.exe` 217.3 + `ffprobe.exe` 217.1，阶段四将换精简构建） | 434.4 |

按含 OpenCV、清理 `__pycache__` 的统一运行时（270.7 MiB）+ CED（165.6）+ 上述其他已知组件估算，解压安装体积会明显高于原 2.5 表“含 OpenCV 约 638–803 MB”的上限，阶段四以精简 FFmpeg 后实测为准；300 MB 仍仅作参考目标、非硬指标。

## 6. 改动文件

- `backend/requirements.txt`（统一运行依赖，显式 certifi，去 pytest）
- `backend/requirements-dev.txt`（新增，pytest）
- `backend/requirements-lock.txt`（新增，统一运行 lock）
- `backend/analysis_engine/requirements.txt`（指向统一依赖）
- `backend/analysis_engine/requirements-lock.txt`（指向统一 lock）
- `backend/analysis_engine/storyforge/doctor.py`（放宽 venv / numpy 2 检查）
- `backend/analysis_engine/README.md`（环境与依赖说明更新）
- `backend/analysis_engine/scripts/golden_regression.py`（新增，离线黄金回归工具）
- `.gitignore`（忽略 `build/`）
- `docs/research/packaging-release-plan.md`（2.5 节补充阶段一实测体积）
- 本报告

## 7. 遗留与下一阶段接口

- ~~`psycopg2-binary`、`pgvector` 仍在统一运行依赖中……~~ **阶段二已完成**：二者已从 `backend/requirements.txt` 移除（`psycopg2-binary` 仅保留在 `requirements-dev.txt`），lock 已重新生成 39 行。
- ~~embeddable `python312._pth` 目前只含 `site-packages`……~~ **阶段四已完成**：`scripts/package-windows.mjs` 写入 `site-packages`、`..\\app\\backend`、`..\\app\\analysis_engine`、`import site`。
- OpenCV 保留结论不支持“为瘦身移除”；若后续仍要移除，需要另行批准替换/分叉 `scenedetect` 场景检测并接受重新校准。
