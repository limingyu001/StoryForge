# P11 变换关键帧报告（真机验收通过）

日期：2026-12-28  
分支：`android-lite`（独立 worktree `E:\Project\claude\Storyforge\Storyforge-android-lite`，基线提交 `7b87028` P10；`main` 未改动，未 push）  
状态：**代码、单元测试、PC 契约校验、干净构建与 Android 16 真机验收全部完成**（清单见 `phase11-acceptance.md`，实测数据见第 4 节）。版本：`0.11.0-p11` / versionCode 13。

## 1. 范围（沿用路线图 P11）

- 选中视频/图片 clip、文字、贴纸（overlay）显示 5 个变换属性（x/y/scale/rotation/opacity），4 种缓动（linear/ease_in/ease_out/ease_in_out），读写 `items[].transform` 与 `transform.keyframes`（保持 schema 1.7，未知字段保留）。
- 每属性 ≤200 帧、`at_ms` 严格递增且 ≤ 条目时长、值域与锚点校验；静态变换与关键帧共存（关键帧接管该属性基础值）。
- 编辑链路支持添加/删除/拖动关键帧、缓动选择、时间/数值编辑、重置/应用/取消，以及裁剪/变速/分割时的关键帧规范化与切分。
- 预览/导出共用 Media3 管线：片段（V1 视频/图片）自定义 GL 变换效果；图片叠加 fit 纹理 + 逐帧变换 uniform；文字逐帧 Canvas 变换（无关键帧保留 P7 静态缓存路径）；4 种混合公式保持不变。
- 原生预览单指拖动与双指缩放/旋转手势桥接（详情与限制见第 6 节）。
- 不在本期：文字 `text.style.animation`（仍不渲染）、视频叠加/GIF/艺术字、蒙版/抠像/裁剪框、滤镜参数关键帧。

## 2. 实现内容

### 2.1 纯函数与校验（新增 `editing/TransformSupport.kt`）

- 常量与目录：5 属性/值域（x/y ±100000、scale 0.01..10、rotation ±3600、opacity 0..1）、4 缓动及中文标签、每属性上限 200、`catalogJson()`（供工作台下发）。
- 求值与 PC `editing/animation.py` 对齐：`applyEasing` 三次缓动；`evaluateNumber` 首尾钳制、段左帧 easing、span≤0 取右值；`parse/evaluate` 容错求值。
- 校验：静态数字/范围/anchor；`keyframes` 必须对象、属性仅 5 个、数组 ≤200、帧对象、`at_ms` 整数非负严格递增且 ≤ 条目时长、`value` 有限且值域、`easing` 4 枚举（缺省 linear）。
- 变形：`projectedTransform` 补默认值并保留未知键；`mergeTransform` 浅合并保留未知字段；`normalizeTransform` 丢弃超时长帧/空属性（裁剪/变速）；`sliceTransform` 分割右半平移关键帧并在 0ms 补边界值帧、保留未知 transform 键；`upsertKeyframe/removeKeyframe`。
- `OverlaySupport` 的 transform 校验/投影/合并委托给 `TransformSupport`。

### 2.2 编辑链路、投影与工作台 API

- `EditingSupport`：`validate` 对 clip/text/overlay 全部执行带时长的 transform 校验；`projection` 为 clip/text 增加 `transform` 投影（overlay 原有字段保留，含 `keyframes` 与未知键）。
- `TimelineEditor`：
  - `updateItem` 对 clip/text/overlay 统一处理 `payload.transform`（对象合并后按候选时长校验；`null` 重置为默认 transform 并清空关键帧；非对象/非法值拒绝）；时长变化后自动 normalize。
  - `trimClip`（clip 各分支与 overlay）按新时长 normalize；`splitItem` 左半 normalize、右半 `sliceTransform`（offset=`atMs-start`）；复制保留关键帧。
- `EditingWorkbenchService`：`GET /workbench` 增加 `transform_catalog`；新增 `transform` op（`item_id` + 对象/null 严格类型校验，走单步撤销、草稿与 Agent 锁定）；`update_text` 转发 `transform`；Agent `update_item` 原样透传 payload 自动可用。

### 2.3 渲染（预览/导出共用 `CompositionBuilder`）

- 新增 `render/TransformEffect.kt`：`TransformGeometry` 纯采样几何（输出→源逆映射，含宽高比校正的等距旋转）与 `ClipTransformEffect`（自定义 Media3 `GlEffect` + GLSL ES 2.0）：
  - 按 `presentationTimeUs` 本地毫秒求值；中心缩放→顺时针旋转（在宽高比校正坐标下）→ format 坐标 x/y 平移（按输出/format 比例归一化，GL y 翻转）→ opacity 预乘 RGB/alpha；画面外输出透明；身份变换不挂载，保持既有片段行为；与滤镜按“滤镜→变换”顺序挂在 V1 视频/图片单条目 Effects。
  - 验收首轮暴露并修复：① 归一化坐标直接旋转在 16:9 下产生斜切（补 `uAspect` 宽高比校正）；② 输出 alpha 不使 H.264/预览变暗（改为 RGB/alpha 同时乘 opacity，对齐 PC 黑底合成）。
- `ImageOverlayEffect`：P10 两阶段 fit 改为一次生成 fit 层静态纹理（保留 cover 先裁切经验），zoom/rotate/translate/opacity 改为每帧求值并传逆采样 uniform（同样宽高比校正）；4 种混合与 alpha-aware 公式不变；`release()` 不回收位图。
- `SubtitleOverlay`：`OverlayTextEntry` 携带完整 transform；无关键帧保持 P7 静态缓存位图；有关键帧按 `ms - startMs` 求值并以 Canvas 矩阵（中心缩放/顺时针旋转、按 `style.position.anchor` 水平锚点与中心垂直锚点定位、旋转后包围盒对齐）与 Paint alpha 绘制缓存文字块；`release()` 不回收位图。`text.style.animation` 仍不渲染。

### 2.4 原生预览手势

- `WorkbenchPreviewController`：TextureView 增加触摸处理（仅当 JS 启用时消费触摸，否则保持透传）；单指拖动、双指捏合/旋转（`pointerCount>=2` 计算比例与角度差）累计后在手势结束通过 `MainActivity.dispatchPreviewTransformEvent` 派发 `window` 自定义事件 `sf-preview-transform`（`{phase:'end',dx,dy,scale,rotation}`，dx/dy 为相对预览宽高比例，rotation 为屏幕顺时针角度）。
- `MainActivity`：`SFNative.setPreviewTransformGestures(enabled)` 桥接与原生→WebView 事件派发。

### 2.5 前端工作台

- 新增 `frontend/android/transformKeyframes.ts`：移植 PC `utils/keyframes.ts` 的求值/缓动/upsert/remove/限制纯函数与类型。
- `AndroidEditorView.vue`：
  - 选中视频/图片 clip、文字、贴纸工具栏新增「变换」（音频 clip 不显示）；紧凑底部面板（`max-height=min(42vh,380px)`，保留原生预览）：5 属性行（当前播放头求值显示、滑杆+数字输入、菱形加/删当前时刻关键帧）、4 种缓动、属性切换、关键帧时间条（菱形选中跳转/拖动改 `at_ms`、时间/数值/删除编辑）、重置/取消/应用；受 `canEditNow` 锁定约束。
  - 时间线 clip/text/overlay 有任意关键帧时显示「关键帧」徽标。
  - 预览手势：面板打开且可编辑时启用原生手势；监听 `sf-preview-transform`，播放头在条目内时按求值结果修改静态值或 upsert 当前时刻关键帧（x/y/scale/rotation，不主动生成 opacity 帧），自动提交 `transform` op 并保持面板打开刷新 draft；失败恢复 draft 并显示错误。
  - 版本升级 `0.11.0-p11` / versionCode 13；`App.vue` 阶段徽标与 `AndroidProjectView.vue` 副标题升级 P11。
- 验收中发现并修复：关键帧拖动换算未扣除时间条左右 12px inset，导致拖到 1200ms 落为 1220ms；修正后最终包实测拖到 1200ms 得到 `关键帧 1200 ms`。

## 3. 单元测试与构建校验

- `npx vue-tsc --noEmit -p tsconfig.android.json`：通过（exit 0，最终拖动修正后复跑）。
- `:app:testDebugUnitTest`：**84/84 通过**（既有 78 + 新增 6：`TransformSupportTest` 5 例 + `TransformRenderMathTest` 1 例）：
  - `TransformSupportTest`：4 种缓动/首尾钳制/左帧 easing/多段；校验（未知属性/非数组/非对象/at_ms 类型/负值/超时长/重复/乱序/值域/easing/>200/恰好 200）；投影/合并/规范化/分割（含切点连续性与未知字段）；时间线 clip/text/overlay 读写、非法 422 错误码、null 重置、复制、分割右半 0ms 合成帧；裁剪/变速丢弃超时长关键帧与显式超时长补丁拒绝。
  - `TransformRenderMathTest`：恒等/缩放/90° 旋转/平移/opacity 夹取及 16:9 宽高比旋转采样。
- PC Pydantic 校验（`validate_editing_document.py`）：真机 A/B/C/D 四个草稿均返回 `ok:true, schema_version:"1.7"`：
  - A 片段关键帧：tracks 2、items 1、clip 1、assets 1；
  - B 叠加关键帧：tracks 3、items 2、clip 1、assets 2；
  - C 文字关键帧：tracks 3、items 2、clip 1、text 1、assets 1；
  - D 综合（clip+overlay+text+未知字段 `custom_top`）：tracks 4、items 3、clip 1、text 1、assets 2。
- 干净构建：`build_android.ps1 -Clean`（契约快照检查 + `npm run build:android` + gradle clean/assembleDebug + `verify_apk.py`）通过：
  - `android/dist/StoryForge-Android-Lite-debug.apk`，**53,839,385 bytes / 51.35 MiB**，SHA-256 `eea29e10cb4d39b19f7bf454ef42b081d46a1c2c9b7f6eebceef2930a6008378`，versionName `0.11.0-p11` / versionCode 13，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名）。
- 最终 APK 已安装真机（versionCode 13 / 0.11.0-p11）并完成下述验收项与最终包导出 `rnd_8d9ce2e7d91a`。

## 4. 真机验收结果（Android 16 / API 36，设备 11ada726，Xiaomi 23117RK66C）

> 测试素材（`android/dist/p11-test`，验收后已移除）：1280×720 四象限+网格+方向标记底图（PNG 与 4s H.264 MP4 备用）、480×320 半透明四色象限贴纸、`#FF00FF` 洋红背景“P11”文字（字号 110、内边距 30）。参考帧由 `p11_ref.py` 按 PC `animation.py/layers.py` 公式计算（关键帧求值、PIL/OpenCV 逆映射、alpha-aware 混合）。

### 4.1 片段变换关键帧（P11A，V1 图片片段 3000ms）

配置：`x[0:0 ease_in,1500:180 linear,3000:0 ease_out]`、`y[0:0 ease_in,1500:-100,3000:0]`、`scale[0:1,1500:0.75 ease_in_out,3000:1.15]`、`rotation[0:0,1500:20 ease_out,3000:-15]`、`opacity[0:1 ease_in,1500:0.55,3000:1]`。导出 `rnd_5dd05629eded`（1,932,301 B，1280×720 H.264 90 帧 30fps + AAC 3.033s，warnings=[]）。以同一管线导出无变换基线帧为源计算期望：

| 帧 idx / 时间 | 求值 (x,y,s,r,o) | mean_abs | p95 | bias |
| --- | --- | --- | --- | --- |
| 0 / 0ms | (0,0,1,0,1) | 0.058 | 0 | 0.003 |
| 8 / 267ms | (1.0,-0.6,0.956,3.6,0.997) | 3.426 | 13 | 1.331 |
| 15 / 500ms | (6.7,-3.7,0.917,6.7,0.983) | 3.042 | 11 | 0.987 |
| 22 / 733ms | (21.0,-11.7,0.878,9.8,0.947) | 2.810 | 12 | 0.787 |
| 30 / 1000ms | (53.3,-29.6,0.833,13.3,0.867) | 2.492 | 10 | 0.535 |
| 45 / 1500ms | (180,-100,0.750,20.0,0.550) | 1.591 | 7 | 0.101 |
| 60 / 2000ms | (120,-66.7,0.809,-4.6,0.700) | 1.760 | 6 | 0.279 |
| 75 / 2500ms | (60,-33.3,1.091,-13.7,0.850) | 3.058 | 13 | 0.017 |
| 89 / 2967ms | (4.0,-2.2,1.150,-15.0,0.990) | 3.308 | 13 | 0.081 |

1500ms 帧与未变换源图 mean_abs=92.936（确认变换实质生效）。首轮导出 `rnd_8e40d5d47b62` 对拍曾达 22–40，定位并修复宽高比旋转与 opacity 预乘后得到上表；`t=0` 基线差 0.058 证明逆映射与编码/坐标一致。

### 4.2 叠加（贴纸）关键帧与 P10 静态回归（P11B）

底图 3000ms 不变，贴纸 fit=contain、blend=normal，`x[0:100,1500:-150 ease_in_out,3000:60]`、`y[0:-50,1500:120 ease_in,3000:-50]`、`scale[0:0.6,1500:1.0 ease_in_out,3000:0.75]`、`rotation[0:-25,1500:45 ease_out,3000:180]`、`opacity[0:0.9,1500:0.5,3000:0.9]`。关键帧导出 `rnd_a244e805a90c`（963,832 B，warnings=[]），对同一管线基线 `rnd_6e76a4a698cf`（禁用叠加，550,723 B，warnings=[]）逐帧合成期望：

| 帧 idx / 时间 | 求值 (x,y,s,r,o) | mean_abs | p95 | bias |
| --- | --- | --- | --- | --- |
| 0 / 0ms | (100,-50,0.60,-25,0.90) | 1.995 | 11 | 0.057 |
| 15 / 500ms | (16.7,6.7,0.73,-1.7,0.77) | 3.059 | 12 | 0.067 |
| 30 / 1000ms | (-66.7,63.3,0.87,21.7,0.63) | 3.506 | 12 | -0.042 |
| 45 / 1500ms | (-150,120,1.00,45.0,0.50) | 3.488 | 11 | -0.020 |
| 60 / 2000ms | (-118.9,113.7,0.96,140.0,0.63) | 3.688 | 12 | -0.382 |
| 75 / 2500ms | (28.9,69.6,0.79,175.0,0.77) | 3.831 | 13 | 0.186 |
| 89 / 2967ms | (60,-38.9,0.75,180.0,0.89) | 4.100 | 15 | 0.101 |

P10 静态回归（`transform{x:120,y:-40,scale:0.85,rotation:18,opacity:0.8}`，无关键帧）导出 `rnd_e95f608303f7`（614,406 B，warnings=[]）：1000ms 帧 mean_abs=3.218、p95=13、bias=0.019，证明 shader 改造未破坏 P10 静态叠加几何/透明度/混合。

### 4.3 文字变换关键帧（P11C）

底图 3000ms 不变，文字“P11”（`#FF00FF` 背景 opacity 1 padding 26、白色填充、无描边/阴影）`x[0:-200,1500:200 ease_in_out,3000:-200]`、`y[0:0,1500:-80,3000:0]`、`scale[0:1,1500:1.5,3000:1]`、`rotation[0:0,1500:30,3000:0]`、`opacity[0:1,1500:0.6,3000:1]`。导出 `rnd_9698ee36da50`（655,879 B，warnings=[]）。以洋红色域+最大连通域提取文字块掩码（不依赖字体像素级一致）：

| 帧 idx / 时间 | 期望 (x,y,s,r,o) | 质心实测 / 期望 | 面积实测 / 按 s² 期望 | PCA 角度实测 / 期望 | 掩码平均 BGR |
| --- | --- | --- | --- | --- | --- |
| 0 / 0ms | (-200,0,1.00,0,1.00) | (508.1,359.8) / (506.7,360.0) | 19,935 / 19,935 | -1.0° / 0° | (244,5,233) |
| 15 / 500ms | (-66.7,-26.7,1.17,10,0.87) | (596.9,342.8) / (595.6,342.2) | 27,648 / 27,134 | 9.8° / 10° | (201,7,195) |
| 30 / 1000ms | (66.7,-53.3,1.33,20,0.73) | (685.3,325.4) / (684.4,324.4) | 35,116 / 35,440 | 18.0° / 20° | (157,22,160) |
| 45 / 1500ms | (200,-80,1.50,30,0.60) | (774.3,307.9) / (773.3,306.7) | 42,341 / 44,854 | 26.8° / 30° | (127,55,127) |
| 60 / 2000ms | (140.7,-53.3,1.33,20,0.73) | (735.2,325.5) / (733.8,324.4) | 34,741 / 35,440 | 18.3° / 20° | (157,26,157) |
| 75 / 2500ms | (-140.7,-26.7,1.17,10,0.87) | (547.7,342.6) / (546.2,342.2) | 28,101 / 27,134 | 11.0° / 10° | (198,9,192) |
| 89 / 2967ms | (-200,-1.8,1.01,0.7,0.99) | (508.3,358.8) / (506.7,358.8) | 20,915 / 20,380 | -2.1° / 0.7° | (239,9,229) |

质心误差 1.0–1.5px；面积随 scale² 变化（1500ms 低透明度阈值少计 5.6%，其余 ≤2.5%）；角度随旋转变化（阈值/圆角使实测略低 0–3.2°）；掩码平均 G 通道随透明度 1→0.6→1 由 5 升到 55 再降回（半透明混合生效）。另：早期红色背景版本因近底色掩码混入编码噪声未用于指标，改用洋红背景重导出后以上表为准。

### 4.4 综合项目 D 的预览/导出、面板、校验、锁定与恢复

- **预览 vs 导出**：P11D 含 clip+overlay+text 关键帧；导出 `rnd_2885dc8aef71`（1,863,958 B，warnings=[]）。工作台 seek 1000ms 返回 `READY, lastSeekResultPtsMs=1000`（rect `35,500,1370,874`，视频区实测裁剪 x=35,y=690,1370×770）；设备截屏 Display P3→sRGB、裁剪缩放 1280×720 与导出 1000ms 帧对比：**mean_abs 6.292、p95 18.0、bias 0.323**（裁剪搜索最佳 5.715）。面板打开期间预览保持 `READY/attached`。时间线三轨显示「关键帧」徽标。
- **面板与编辑**：选中 clip 工具栏 `['分割','删除','复制','滤镜','变换','变速','音频','取消选择']`；「变换」面板标题正确、`maxHeight=368px`、top=507 CSS > 预览 host bottom=392.8；5 属性行、4 缓动、菱形状态 x◆/y◇/scale◆/rotation◆/opacity◆、3 个 X 菱形（0/1500/3000ms）。取消不改文档（undo 6 不变）。点 1500ms 菱形跳转播放头 1500 并回显 x=80；改 X=95 选「缓入」应用：undo 7、`x=[(0,0,linear),(1500,95,ease_in),(3000,0,linear)]`、预览 READY。重置后 5 值恢复 0/0/1/0/1、关键帧清空，取消不改文档。文字/贴纸工具栏均有「变换」，面板标题「变换」、5 行、3 个 X 菱形。Y 属性在播放头 1200ms 点菱形新增（◆、菱形 1200ms、值 -3）再点删除（◇、无菱形）。最终包拖动 opacity 1500→1200ms：实测菱形与时间输入为 1200ms，应用后 `opacity=[(0,1),(1200,0.5)]`、undo 13、顶层未知字段 `custom_top=keep-me` 保留、预览 READY。
- **预览手势**：① 前端事件：播放头 1220ms 派发 `sf-preview-transform{phase:'end',dx:0.05,dy:-0.025,scale:1.1,rotation:10}` → undo 9；x 关键帧 1220ms 95→191（+96=0.05×1920），y 静态 0→-27（-0.025×1080），scale 在 1220ms 新增 1.0105（0.9187×1.1），rotation 新增 14.0667（4.0667+10），opacity 未新增，原有关键帧保留并有序，面板保持打开、预览 READY。② 原生单指滑动：`adb shell input swipe 500 1000 700 1000 500` → x 关键帧 191→472.4129（+281.4≈200/1370×1920），undo 10，预览 READY。
- **非法输入（22 类全部 422 且文档/undo 不变）**：非对象 transform、缺 transform、opacity/scale/rotation/x/anchor 越界或类型、keyframes 非对象/未知属性/非数组、帧非对象、at_ms 字符串/负数/超时长/重复/乱序、value 字符串/越界、easing 非法、201 帧过多、文字 opacity 越界、贴纸 scale 越界；错误码 `EDITING_OP_INVALID`（结构类）/ `EDITING_VALIDATION_FAILED`（其余）。
- **未知字段与重置/裁剪**：API 写入 `custom_top="keep-me"`、帧内 `custom_frame="keep-frame"` 与 900ms 帧成功，投影读回保留；随后仅传 `{x:22}` 部分更新保留 `custom_top`、scale 1.05、两帧及帧内 `custom_frame`。P11A 传 `transform:null` 重置为默认 6 字段且无 keyframes；写入 x 帧 0/800/2500 后 right trim 到 1000ms，剩 `[(0,0),(800,20)]`。证据：P11D 最终草稿顶层 `custom_top=keep-me` 保留并通过 PC 校验。
- **导出锁定**：UI 打开「导出 720p」点「开始导出 720p」，120ms 内观察 body 出现「正在导出，编辑已暂时锁定」，工具栏 7/8 按钮 disabled（「取消选择」按既有设计保持可用），面板按钮变为「导出中…」+「取消导出」；导出 `rnd_8d9ce2e7d91a` 成功（1,303,165 B，warnings=[]）；完成后锁定文案消失、工具栏 0 禁用。
- **杀进程恢复**：`am force-stop` 重启进入工作台：stage P11，draft `drf_79ecc67ff3ed` `is_draft=true`、undo 13；clip transform 保留 `x=22,y=-3,scale=1.05,rotation=0,opacity=1,anchor=center`、`custom_top=keep-me`、x 帧 `[(0,0,linear),(900,30,ease_out)]`、opacity 帧 `[(0,1),(1200,0.5)]`；三轨「关键帧」徽标恢复，预览 READY。

## 5. 清理与文档

- 删除测试项目 `project_d3d5f57d3ae3`（A）、`project_3b7a57a9e3c6`（B）、`project_683b31c9eda7`（C）、`project_f67843b601c4`（D），仅保留用户项目 `project_ac040235aa4d`（gqq口播）；`model_settings.enc` 从 `.bak` 恢复并校验 SHA-256 `e587a50f3f81a7caccf796b0935110fa3c74ca25c02bdbf928b1e5f6afe1959d`，删除 `.bak`。
- 设备恢复 `screen_off_timeout=600000`、`svc power stayon false`；移除 adb forward；强停应用；清空 logcat；本地忽略目录 `android/dist/p11-test` 已删除；`main` 未改动，未 push。
- 更新 `docs/android-lite/README.md`，新增本报告与 `phase11-acceptance.md`；按约定提交 `feat(android-lite): P11 变换关键帧`。

## 6. 阶段限制与未验证项（待补测）

- **片段类型**：片段变换真机对拍使用 V1 **图片片段**；视频片段走同一 `ClipTransformEffect` 挂载逻辑（CompositionBuilder 视频分支）但未单独真机导出对拍；视频片段叠加变速/变速曲线时 Media3 单条目 effect 的 `presentationTimeUs` 时间基准（是否已按输出时间线缩放）未验证；音频 clip 不渲染 transform（契约可存）。
- **文字**：字体平台差异，未做与 PC `text_render.py` 的像素级对拍，仅用洋红背景块结构指标（质心/面积/角度/透明度混合）验证；`text.style.animation` 仍不渲染；动画文字逐帧新建全帧位图的长时性能/内存未测；静态无关键帧路径保留 P7 缓存但未单独重跑 P7 模板对拍。
- **混合/叠加**：P11 叠加关键帧真机对拍仅 normal 混合；multiply/screen/overlay 与关键帧组合未逐一导出（shader 混合公式未改，P10 静态 4 混合已在前一版验收）；P10 静态回归仅 normal+contain；多 overlay 轨/多贴纸同时动画、叠加层 effects、GIF/视频/art_text 仍不支持。
- **预览手势**：原生单指拖动已用 `adb input swipe` 验证；**原生双指捏合/旋转未做物理或自动化多点触控真机验证**（前端对 `scale/rotation` 事件的处理已验证）；手势不生成 opacity 关键帧，抬起后才提交并重建预览（无实时逐帧跟手预览）；播放头在条目外/锁定状态下忽略手势仅代码路径验证。
- **未知字段**：后端/API/投影保留 transform 顶层与关键帧帧内未知字段；但经 UI「变换」面板应用会按标准字段重写 keyframes，帧内未知扩展字段（如 `custom_frame`）会丢失，顶层未知字段（如 `custom_top`）保留；未在 UI 层做帧内扩展保留。
- **预览 vs 导出**：综合项目 D 的 1000ms 截屏对拍 mean_abs 6.292（高于 P10 单一贴纸基线 1.154），含屏幕 P3→sRGB 转换、裁剪缩放与 H.264 编码差异，未进一步归因；连续播放帧率/耗时未测。
- **其他**：仅 landscape 1280×720、Android 16 设备 11ada726；portrait/square、其他 Android 版本/GPU、HDR、长工程性能未验证；Agent 运行锁定期间变换 UI 禁用未单独真机测；split 仅 clip（文字/贴纸不可分割沿用既有行为，其裁剪会 normalize 未 slice）；关键帧时间输入框直接改 `at_ms` 未单独真机点测（时间条拖动与删除已验证）；关键帧上限 200 的 UI 满额提示未真机构造。真机验收中设备曾自动锁屏/断连，经人工解锁与重连 USB 后继续完成，非应用缺陷。
