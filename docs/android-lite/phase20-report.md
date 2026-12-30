# P20 进入空间 · 第一期空间壳报告（真机验收通过；头显注视物理转动待人工复测）

日期：2026-12-30  
分支：`android-lite`（独立 worktree `E:\\Project\\claude\\Storyforge\\Storyforge-android-lite`，基线提交 `be6065a` P19；`main` 未改动，未 push）  
状态：**已实现并通过单元测试、类型检查、干净构建与 Android 16 真机验收；手持模式全交互、素材墙翻页、视频播放/切换/暂停、同项目环绕、原路返回、注视/点按门退出、回正、空素材、校准持久化与杀进程恢复均已实测。头显模式完成横屏双眼/畸变/60fps/返回退出真机检查，头部转动注视停留的物理动作待人工佩戴复测（设备固定桌面，无法通过 adb 转动传感器）。2026-12-30 真机试用发现的两项问题（中央大屏偏小、连续切换视频卡住）已在同阶段修复并完成单元测试、干净构建与真机复测（见 5.1 节）。** 版本：`0.20.0-p20` / versionCode 21。
最终 APK（含试用问题修复）：`android/dist/StoryForge-Android-Lite-debug.apk`，**57,372,083 bytes / 54.71 MiB**，SHA-256 `565d771a73f2990d005685ed93e3bc0aef46ecf0d654184961d2a69be572f96d`，`verify_apk.py ok:true`（arm64-v8a、dex 1、契约资产 4 项、debug 签名；首轮验收构建为 57,355,699 B / SHA-256 `c009beb61db4f5954b09409f215ebf0616e8a1057ee7e7c769f444ee417bf702`）。

## 1. 范围

- 故事墙（Android 壳 `home` 路由）新增「进入空间」按钮；点击弹出模式选择：头显模式（横屏双眼）/ 手持模式（单屏）/ 空间校准。
- 正面墙是素材墙：读取现有 `projects` / `media_files`，按项目顺序（`listProjects()`：`updated_at DESC, created_at DESC`）、项目内上传顺序（`created_at ASC, id ASC`）铺开全部图片/视频；过滤 `audio`、`art_text` 等非图片/视频行，不另建数据与字段。
- 每页 12 项（`SpaceCatalog.PAGE_SIZE`），墙上只画当前页，默认停最新页；正面墙顶部提供「上一页 / 第 X / Y 页 · 共 N 项素材 / 下一页」牌，不画项目分区、不强调项目归属。
- 素材命中后飞向中央大屏（图片高清放大 / 视频播放），同项目其他素材错峰飞向环绕轨道；环绕素材可切换中央对象，返回时沿原路径飞回墙面。
- 舞台下方按钮牌：播放/暂停（图片时暗显不可用）、返回素材墙；四面墙均有回正牌（任意朝向可找到）；退出通过身后工作室门（注视 1.3 秒 / 手持点按），不设退出牌。
- 房间环境重写为「有人用的工作室」：门、门垫、窗户与窗外天光/窗帘、书桌/抽屉柜/台灯/书本/杯子、窗边绿植、地毯、海报、挂钟、木地板、踢脚线、顶角线与串灯/浮尘动态层；全部程序化生成，无几何模型与外部美术素材。
- 校准沿用 AlbumPro 的瞳距 / 水平偏移 / 垂直偏移 / FOV / 畸变参数、默认值、范围与 SharedPreferences 持久化；普通模式可从模式选择进入校准页。
- 本期不接 AI、语音、分析信息/处理进度展示与空间内剪辑。

## 2. 代码结构与移植

全部空间代码位于新包 `com.storyforge.lite.space`（30 个源文件），不修改数据库 schema、`EditingDocument 1.7` 契约与 PC 共享 `frontend/src` 页面。

### 2.1 从 AlbumPro 搬运/改写

- 直接搬运并适配包名：`Vec3`、`Mat4`、`Fx`、`GlUtil`、`GlPrograms`（新增手持淡入淡出全屏着色器 `fadeProgram`）、`StereoWarpMath`、`OrientationMath`、`HeadTracker`、`CalibrationStore`、`EnvironmentCache`、`EnvironmentLayer`、`AtmosphereLayer`（增加窗口天光/台灯暖光/地面阳光斑呼吸光）、`WallLayout`、`FocusLayout`（新增 `peerOrbitTiles` 同项目环绕与舞台按钮位置）。
- 改写：`GazeController`（新增门、翻页、环绕切换、播放/暂停、舞台按钮、手持点按、锁输入、返回键/回正关闭舞台；停留 1.3s，墙面命中按最近距离）；`MediaLayer`（AlbumPro `PhotoLayer` 的通用形变改写为 OPEN/SWITCH/CLOSE 姿态插值，支持分页、同项目轨道、图片高清纹理、视频 FBO 纹理、占位卡与跨页 peers 墙面起点）；`MediaTextureCache`（封面复用现有 `MediaCacheManager.thumbnail` 240px 缓存，图片详情解码原图长边 2048，占位卡「图片/视频」）；`OverlayLayer`（重写牌面：回正、上一页/页码/下一页、播放/暂停、返回素材墙、空状态、门牌与门高亮；删除 AlbumPro 的退出牌与左右全息信息大面板）；`SpaceRenderer`（原 `HeadsetRenderer`：双模式输出、视频帧桥接、舞台状态机、日志）；`SpaceActivity`（原 `HeadsetActivity`：双模式、沉浸式、返回回调、音量键长按回正、手持拖动/点按）；`RoomSpec`（工作室门/窗/牌位/翻页控件几何）。
- 未搬运：`CorkEnvironment`（环境重写）、`PhotoRepository`/`PhotoAdapter`/`MainActivity`（数据源替换为现有项目存储）、普通页动效 UI 视图。

### 2.2 新增文件

- `StudioEnvironment.kt`：新的程序化工作室 cubemap 生成器（纯 Kotlin/JVM，512×512/面 ×6，1024 方案首测 11.6s 太慢后改为 512 + 方向剔除，真机首次生成 `envMs=1574`，缓存后 `envMs=0`；缓存文件 `files/env/studio_room_v1_512.rgba` 6,291,456 B）。射线与房间盒/书桌 AABB/台灯与花盆圆柱/叶片球体求交，绘制门（门框/门板/把手/电灯开关/相框/门垫）、左墙窗（窗框/窗棂/窗台/窗帘/天光云层与绿意）、书桌+抽屉柜+桌腿、台灯、书本、杯子、绿植、地毯、右墙两张海报与挂钟、木地板拼缝/纹理与窗光投影、踢脚线、顶角线、天花板吸顶柔光；门矩形与 `RoomSpec` 一致。
- `SpaceCatalog.kt`：纯 Kotlin 排序/过滤/分页规则（`PAGE_SIZE=12`、默认最新页、越界夹紧、`cacheKey=sha256 ?: mediaId`）。
- `SpaceMedia.kt` / `SpaceDataSource.kt`：现有项目/素材存储到渲染层的适配，读取 `ProjectRepository.listProjects()/listMedia()` 并探测图片/视频宽高与旋转；源文件缺失时保留条目并标记空路径用于占位卡。
- `SpaceVideoPlayer.kt` / `VideoTextureBridge.kt`：全空间唯一 Media3 `ExoPlayer`（`REPEAT_MODE_ONE`），`SurfaceTexture` OES 帧每帧拷入 1024×1024 FBO 2D 纹理供现有 `photoProgram` 绘制；切换 hero/返回/退出时停止旧媒体，同一时刻只有一个视频在播。
- `HandheldLookTracker.kt` / `HandheldLookMath.kt`：手持模式无横滚偏航/俯仰跟踪：旋转向量（优先 GAME_ROTATION_VECTOR）+ 重力/加速度确定世界竖直轴，增量投影为偏航/俯仰（忽略横滚），启动 12 帧预热 + 单步 ±0.25rad 限幅，静止零漂移；手指拖动/传感器增量统一叠加到 yaw/pitch。
- `CalibrationActivity.kt`：普通模式空间校准页（5 个滑杆、恢复默认、取消、保存）。
- 测试（12 个测试类、110 项）：移植/适配 AlbumPro 69 项（`OrientationMathTest` 9、`OrientationCalibrationTest` 6、`StereoWarpMathTest` 9、`Mat4Test` 4、`FxTest` 10、`WallLayoutTest` 11、`SingleWallLayoutTest` 7、`FocusLayoutTest` 13），新增/重写 41 项（`GazeControllerTest` 11、`SpaceCatalogTest` 13、`StudioEnvironmentTest` 12、`HandheldLookMathTest` 5）。

### 2.3 修改文件

- `android/app/src/main/AndroidManifest.xml`：注册 `.space.SpaceActivity`（横竖屏/尺寸/uiMode configChanges）与 `.space.CalibrationActivity`。
- `MainActivity.kt`：`NativeBridge.openSpaceChooser()` 原生 `AlertDialog`（头显模式/手持模式/空间校准/取消）并启动对应 Activity。
- `frontend/android/App.vue`、`frontend/android/android.css`：仅在 `home`（故事墙）路由顶栏显示「进入空间」按钮；阶段徽标 P20。
- `android/app/build.gradle.kts`：版本 `0.20.0-p20` / versionCode 21。
- 文档：本报告、`phase20-acceptance.md`、`docs/android-lite/README.md`。

## 3. 关键实现说明

- **素材墙与分页**：`MediaLayer.setPage` 用 `WallLayout.layoutSingleWall` 对当前页 12 项面积最优网格排布；`drawWall` 使用悬停暖金边/柔光/抬升与翻页淡入；`pageFade` 250ms。墙面卡片显示上限 1.60m×1.20m（`WallLayout.limitCardSize`，保持中心与宽高比，渲染与命中矩形共用）。
- **中央大屏与舞台布局（试用修复后）**：英雄大屏上限放大至 `HERO_MAX_WIDTH=1.42m`×`HERO_MAX_HEIGHT=1.26m`，展台距离 1.74→1.55m（16:9 视角约 49.2°、9:16 高度角约 44.2°）；墙面卡片上限 `WALL_CARD_MAX_WIDTH=1.60m`×`WALL_CARD_MAX_HEIGHT=1.20m`（16:9 墙卡约 36.0°、9:16 墙卡约 27.5°，中央明显更大）。三条环绕轨道改为 `RING_RX=[0.88,0.97,1.04]`、`RING_RY=[0.80,0.81,0.82]`、单张上限 `[0.22,0.19,0.16]`，统一只铺 50°..310° 的 260° 弧，右侧保留分析牌预留区 `[u=0.96±0.18, v=0±0.30]`；返回/播放按钮牌下移至 `v=-1.02m`；渲染与 `GazeController` 共用 `FocusLayout` 常量，命中区域同步更新；手持竖屏最小水平视场补到约 76°（tan 38°）以容纳预留区。
- **舞台形变**：`MediaLayer` 以统一 `Pose(start→end)` 插值——OPEN 从墙面（含跨页 peers 自身页面布局位置）错峰飞向舞台（延迟 `FocusLayout.orbitDelay`），SWITCH 以旧舞台姿态到新舞台姿态 0.40s 重排（新英雄飞中央、旧英雄回轨道），CLOSE 沿反向错峰飞回墙面 0.55s；基向量 Gram-Schmidt 正交化，飞行带 3.5cm 朝向观察者弧线与就位 6mm 悬浮呼吸；非活跃墙卡随形变淡出/淡入，背景径向压暗 0.58。
- **中央视频**：`SpaceRenderer.startHeroMedia` 记录当前 hero 类型；视频打开自动播放；`TOGGLE_PLAY` 控制唯一 `SpaceVideoPlayer.wantsPlay`；图片时按钮暗显不可用且不启动播放器；返回/切换/退出停止并清帧；hold 上暂停后保留最后一帧。
- **注视/点按**：墙壁命中顺序按最近射线距离综合素材卡、翻页牌、四面回正牌、门；舞台命中环绕素材、返回、播放/暂停。头显模式停留 1.30s（1.2–1.5s 区间），移开清零；手持模式不累计停留，中心准星 + 点按直接触发；从舞台返回后原英雄素材屏蔽立即重新停留直到移开视线；关闭动画期间锁输入。
- **门与回正**：门命中矩形 `RoomSpec.DOOR_CENTER/HALF`（x=0.35m，宽 0.92m，高 2.05m，+Z 墙）；注视 1.3s/点按触发 360ms 淡出后结束 Activity；四面墙均有回正牌（正面右上，其余墙居中）；手持回正重置 yaw/pitch 到正面墙并弹「视角已回正」Toast，头显内沿用 AlbumPro 回正牌参考方向完整姿态校准与音量键长按 500ms。
- **头显/手持细节**：头显沿用离屏 FBO（2048 上限）→ 桶形畸变/色差/暖调/暗角/抖动去色带（`StereoWarpMath`）；手持单视口不做畸变，竖屏时把水平视场补到约 76°（避免只能看到中间两三张卡并容纳右侧分析牌预留区）；手持方向 `FULL_SENSOR`，初始朝正面墙水平视角；Android 16 预测性返回注册 `OnBackInvokedCallback`（舞台先回墙，墙面退出）。

## 4. 单元测试、类型检查与构建

- `:app:testDebugUnitTest`：**319/319 通过**（42 个测试类，0 失败/错误/跳过；既有 209 + space 110：移植 69 + 新增/重写 41；第二轮修复后 `FocusLayoutTest` 仍为 13 项，测试内容更新为放大/避让/命中几何）。
- `npx vue-tsc --noEmit` 与 `npx vue-tsc --noEmit -p tsconfig.android.json` 均 exit 0；`npm run build:android` 成功。
- 干净构建（`build_android.ps1 -Clean -Python main/backend/.venv/Scripts/python.exe`，含契约快照 `export_contracts.py --check`）通过；`verify_apk.py` 返回 `ok:true`；最终 APK（含试用问题修复）：57,372,083 bytes / 54.71 MiB，SHA-256 `565d771a73f2990d005685ed93e3bc0aef46ecf0d654184961d2a69be572f96d`，`versionName=0.20.0-p20`、`versionCode=21`，已安装真机复测；首轮构建为 57,355,699 bytes / SHA-256 `c009beb61db4f5954b09409f215ebf0616e8a1057ee7e7c769f444ee417bf702`。

## 5. 真机验收结果

设备：Xiaomi 23117RK66C / Android 16 / API 36（serial `11ada726`），1440×3200 屏。验收使用验收前拉取的原始数据库备份；临时创建 `project_p20testa`（14 项：13 图 + 1 视频，A13 含 440Hz AAC）与 `project_p20testb`（8 项：B00 视频含 880Hz AAC + 7 图），并将媒体文件推送至应用私有目录，测试数据库合计 20 图 + 4 视频（含现有 2 个视频记录）+ 现有 1 音频 + 1 艺术字，用于验证过滤与分页。证据截图/脚本保存在忽略目录 `android/dist/p20-test/`。

- **入口与模式选择**：故事墙顶栏出现「进入空间」按钮；点击弹出原生选择框「头显模式（横屏双眼）/ 手持模式（单屏）/ 空间校准 / 取消」；三入口均可启动（截图 `shot_home.png`、`shot_chooser.png`）。
- **素材墙与过滤/分页**：默认最新页显示「第 2 / 2 页 / 共 24 项素材」，12 张素材卡按现有缩略图缓存显示（testsrc2、smptebars、12 张标记图、用户真实视频），现有 `audio` 与 `art_text` 行未出现；点击/点按「上一页」翻到第 1 / 2 页（A00–A11 共 12 张旧图，上一页暗显、下一页高亮），日志 `page=1/2 items=12`（截图 `shot_page1c.png`）。缺失源文件的现有 P19 视频行显示「视频」占位卡，符合「没有就占位卡」。
- **手持模式（拖动/点按）**：进入即正面墙水平视角、60fps；手指拖动可左右/上下环视并命中素材卡、翻页牌、回正牌、门；小位移不再误触发点按（>0.4×slop 视为拖动）。中心准星点按打开/切换/翻页/回正/门均通过日志与截图确认（日志 `action=PAGE_PREV/RECENTER/OPEN_MEDIA/SWITCH_HERO/TOGGLE_PLAY/BACK_TO_WALL/EXIT_DOOR`）。
- **打开与同项目联动**：点按 A03 图片 → `action=OPEN_MEDIA`、`hero image key=...:A03`；中央放大 A03，同项目 13 个其他素材（含不在当前页的 A00–A12 与 A13 视频）错峰飞入环绕轨道展开；播放按钮暗显不可用（截图 `shot_stage_img.png`）。打开 B00 视频 → 中央播放 smptebars 视频，环绕仅显示同项目 B01–B07 共 7 个素材，不混入 A 项目（截图 `shot_stage_video_b.png`）。
- **视频单播放器与播放/暂停**：A13 视频切换为中央后 `hero video start`，中央显示 testsrc2 实时帧（含时间码）；点按暂停 → `action=TOGGLE_PLAY`，按钮切换为「播放」，两帧间隔 1.2s 画面时间码冻结在 00:00:00.651；再次点按恢复播放（`action=TOGGLE_PLAY`）。整个流程仅一个 ExoPlayer 实例；播放/切换期间 60fps 日志稳定（`fps=59.6–61.3`），MediaCodec 视频/音频解码器正常出帧。
- **切换中央对象**：准星瞄准环绕轨道中的 A13 视频并点按 → `action=SWITCH_HERO target=OrbitItem(13)`、`hero video start ...p20_a_13.mp4`；A13 飞至中央播放，原英雄 A03 回到环绕轨道，其他同项目素材重排（截图 `shot_stage_video1.png`）。
- **返回素材墙原路飞回**：点按「返回素材墙」→ `action=BACK_TO_WALL`；点击后立即截图可见卡片在半空沿返回路径飞行、按钮与压暗幕布同步淡出，约 0.7s 后回到素材墙且 A03 回到原位（截图 `shot_back_mid.png`、`shot_back_done.png`），无硬切；返回后视频停止。
- **系统返回键两级行为**：舞台态返回键仅关闭舞台回素材墙（日志 `back consumed: closing stage to wall`，焦点仍在 SpaceActivity）；墙面态返回键退出空间（日志 `back exits space`，焦点回 MainActivity）。
- **注视/点按门退出**：从正面墙向左拖动约 940px 转向身后墙，准星一次命中门（`target=GazeTarget$Door`，截图 `shot_door_aim4.png` 可见门板、门框、把手、门垫、「推门离开」门牌与门上回正牌）；点按门 → `action=EXIT_DOOR target=...Door`，Activity 结束回到 MainActivity（焦点确认）。门高亮暖光与门牌可见。
- **回正**：准星瞄准正面墙「视角回正」牌（`target=Recenter(wall=0)`）点按 → `action=RECENTER`，视角回到正面墙水平中心，显示「视角已回正」Toast（截图 `shot_recenter.png`）。
- **工作室环境（视觉）**：截图核对到窗户（蓝天/云/绿意/窗棂/窗帘/窗台）、窗边绿植（花盆+叶团）、地毯、木地板拼缝、踢脚线、身后木门/门垫/开关/相框、右侧书桌（桌面/抽屉柜/桌腿）、发光台灯、红蓝书本、马克杯、两张几何海报、挂钟、天花板与顶角线，以及串灯/浮尘/暖色光点；`AtmosphereLayer` 新增窗口天光、台灯暖光与地面阳光斑呼吸光。环境首次生成（512）`envMs=1574`，后续缓存 `envMs=0`。动态闪烁/浮尘为视觉存在性确认，未做亮度/帧率曲线量化。
- **头显模式**：进入后切换为横屏 3200×1440 沉浸式，日志 `mode=HEADSET surface=3200x1440 eyeFBO=2048x1843`、`fps=59.7–61.3`；截图 `shot_headset.png` 可见左右眼双画面（有 IPD 视差）、桶形畸变、素材墙第 2/2 页与按钮牌；墙面态返回键退出回 MainActivity。
- **校准**：校准页默认显示 63 mm / +0% / +0% / 75° / 100%；点按三条滑杆改为 65 mm / 80° / 120% 并保存，`shared_prefs/headset_calibration.xml` 写入 `ipd_mm=65.0, fov_y_deg=80.0, distortion_percent=120.0, h_offset_percent=0.0, v_offset_percent=0.0`；重新打开校准页回显 65 mm / 80° / 120%；点「恢复默认」并保存后 XML 回到 63/0/0/75/100（截图 `shot_calibration.png`、`shot_calibration_edit.png`、`shot_calibration_reopen.png`）。
- **空素材**：临时清空 `media_files`（保留 4 个项目）后进入手持空间，日志 `space load: media=0`，正面墙显示「还没有素材 / 先在项目中上传图片或视频，再回到这里」空状态卡，不显示翻页/页码，回正牌、门与房间正常渲染（截图 `shot_empty.png`）；验收后恢复数据库并核对 26 条 media 行。
- **杀进程恢复**：在手持空间运行时 `am force-stop`，重新打开应用进入空间：`space load: media=24`、默认第 2/2 页、环境缓存命中、校准偏好仍为默认值，无崩溃（截图 `shot_after_kill_space.png`）。清理恢复原始数据后再次进入：`media=2`（用户真实视频 + P19 缺失文件占位卡）、第 1/1 页、共 2 项素材，`audio` / `art_text` 未显示（截图 `shot_clean_original_space.png`）。
- **验收中发现并修复的问题**：
  1. Android 16 预测性返回绕过 `onBackPressed()`，舞台态返回键直接退出 Activity → 注册 `OnBackInvokedCallback` 并保留 `onBackPressed` 兜底，复测两级返回通过。
  2. 手持模式在设备竖屏锁定/横置时画面横滚 90°，且原始姿态在地面平放场景不可用 → 新增无横滚偏航/俯仰 `HandheldLookTracker`（重力确定竖直轴 + 旋转向量增量 + 12 帧预热/限幅），手持初始始终水平朝正面墙；静止日志 `yaw=-0.000 pitch=0.000`；竖屏增加约 72° 水平视场。
  3. 转身 180° 后俯仰方向反转（`Ry*Rx` 使俯仰轴随朝向翻转）→ 改为 `Rx*Ry`，转身一次拖动即命中门并退出。
  4. 校准页初始进度二次减最小值、数值格式化二次加最小值导致默认显示 100mm/120° 且滑块错位 → 修正为 progress=initial、format 直接使用实际值，默认/编辑/恢复默认均通过。
  5. 点按判定阈值过大，微调准星的小拖动误触发点按 → 阈值降为 0.4×scaledTouchSlop（最小 8px）。
  6. 环境生成 1024 全量求交首测 11.6s → 降为 512/面并对书桌/绿植做方向剔除，首测 1.57s。
- **清理**：恢复验收前原始 SQLite 数据库（项目 `project_c6a59af52b6b` P19真机验收 与 `project_ac040235aa4d` gqq口播；4 条 media 原样保留）；删除临时项目目录 `project_p20testa`/`project_p20testb`、临时校准偏好（默认值已回写后删除）、过时 1024 环境缓存（25MB）与 `/data/local/tmp/p20*` 临时文件；保留新 512 环境缓存（6,291,456 B）；未改动 `model_settings.enc`；最终应用已强停、logcat 已清、无 adb forward；`main` 未动、未 push。

### 5.1 真机试用问题修复与复测（2026-12-30 第二轮）

**问题 1：中央大屏偏小。** 原布局英雄上限 0.94×0.64m、展台距离 1.74m，墙面稀疏页卡片接近安全区宽度，竖屏/横屏墙卡看起来比中央大屏还大。修复：`FocusLayout` 放大英雄上限至 1.42×1.26m、展台前移至 1.55m（16:9 视角约 49.2°、9:16 高度角约 44.2°）；`RoomSpec` 新增 `WALL_CARD_MAX_WIDTH/HEIGHT=1.60/1.20m`，`WallLayout.limitCardSize` 在保持中心与宽高比的前提下等比缩小稀疏页大卡，`SpaceRenderer.layoutPage` 与 `MediaLayer.wallPoseForIndex` 共用；三条环绕轨道改为 `RING_RX=[0.88,0.97,1.04]`、`RING_RY=[0.80,0.81,0.82]`、单张上限 `[0.22,0.19,0.16]`，统一只铺 50°..310° 260° 弧并留出右侧分析牌预留区 `[u=0.96±0.18, v=0±0.30]`；按钮牌下移至 `v=-1.02m`；渲染与 `GazeController` 共用常量，命中区域同步。`FocusLayoutTest` 更新为 13 项（移除旧全息面板常量测试，新增环绕避让预留区与视场内、英雄/轨道/按钮/预留区互不重叠、横竖屏英雄视角明显大于墙卡上限的断言）。真机对比（手持 1440×3200 同一视场）：6 项页 16:9 墙卡按布局约 542×305px（页面中央 4:3 卡实测约 431×322px），打开 `p20_vid_08.mp4` 后中央 16:9 大屏实测约 832×468px，宽/高约 1.54×（面积约 2.4×）于 16:9 墙卡；另临时加入 9:16 竖屏测试视频 `p20_vid_portrait.mp4`（180×320），墙上竖屏卡约 181×322px、中央竖屏大屏约 421×749px（约 2.3×），均明显更大（截图 `fix_open_vid08_center.png`、`fix_portrait_wall_page2.png`、`fix_portrait_hero_hd.png`）。打开后右侧中部保持空出（分析牌预留区无遮挡），环绕缩略图只分布在上方/左侧/下方，按钮牌位于轨道下方且不重叠；真机点按环绕切换、播放/暂停、返回素材墙均命中新区域（`OrbitItem`/`PlayPause`/`BackButton` 动作日志）。设备原有素材不含实际竖屏视频，9:16 对比用临时合成测试视频完成并已清理。

**问题 2：连续切换视频后卡住/放不出来。** 根因两条：
1. `SpaceVideoPlayer.hasMedia` 初始为 false 且从未赋值 true，导致暂停后 `resume()` 的 `hasMedia && ...` 条件永不成立（手动恢复无效）；
2. 旧实现切换视频时只对同一个 ExoPlayer 执行 `stop()/clearMediaItems()` 并复用同一个 `SurfaceTexture/Surface/OES 纹理`，旧解码器/渲染器、旧缓冲队列与旧监听回调残留，连续切换若干视频后新视频无帧或卡住；`VideoTextureBridge` 在 GL 上下文重建时误删旧 GL 资源，Activity 销毁顺序也未先释放播放器/GL 资源。

修复：`SpaceVideoPlayer` 每次 `playMedia` 先完整释放旧 ExoPlayer（置空引用、摘除 Surface、移除监听守卫、stop、clearMediaItems、release），再新建播放器；`VideoTextureBridge.beginNewVideo` 为每个视频会话新建 OES 纹理 + SurfaceTexture + Surface，通过 `VideoSurfaceHandoff` 在旧播放器释放后释放旧 Surface/SurfaceTexture，并通过 GL 队列在旧 ST 释放后删除旧 OES 纹理（`glSession` 校验）；旧播放器回调按 `player !== p` 丢弃；`hasMedia` 在 `STATE_READY` 置 true，`resume()` 检查播放器/媒体项/当前路径；新增 `renderedFirstFrame/playbackState/lastError` 与日志；EGL 上下文重建/Activity 销毁按 GL 线程顺序释放；手持 `ACTION_UP` 补发最后一段拖动位移。

真机复测（设备 11ada726，测试库 18 项可见素材 = 测试项目 16 项 + P19 1 项 + gqq 1 项）：
- 从第 2 页打开 `p20_vid_08.mp4`（index 12），按 15 步切换序列 `13(图)→14(vid09)→15(图)→0(vid00)→8(图02)→1(vid01)→9(图03)→2→3→4→5→6→7→10→11` 连续切换（图片与视频交替）；随后点按「返回素材墙」并重新打开 `p20_vid_09.mp4`（index 14）。共 **13 次视频播放会话、12 个不同视频**（0,1,2,3,4,5,6,7,10,11,12,14；含返回墙面后重复打开 14），每次日志均具备 `playMedia → state=READY → firstFrame → firstGlFrame → isPlaying=true`，`releasePlayer` 与下一次 `createPlayer` 紧邻（session 1..14），全程无 `error path=` 与 `updateFrame failed`，`fps=60.1–60.2`。
- 截图运动对比（中央大屏左半区，间隔 0.35s）：打开视频 12 运动差 9.26（紧裁 13.23）；切换视频 14/0/10/11 分别 14.54/17.04/10.31/13.81（紧裁 19.60/20.39/11.85/16.85）；暂停后两帧时间码均冻结在 `00:00:01.467`、按钮「播放」，恢复后按钮「暂停」且时间码变化、运动差 13.90（紧裁 19.90）对比暂停 4.63（紧裁 5.51，含浮尘动态）；返回墙面重开视频 14 复测运动差 12.91（紧裁 16.69）。9:16 测试视频日志/画面同样通过（`p20_vid_portrait.mp4`）。
- 退出回归：在恢复后的原始数据（`media=2`）下打开用户视频，系统返回键先关闭舞台回墙、再次返回退出 Activity，日志出现 `back consumed: closing stage to wall` 与 `SpaceVideoPlayer: release`，无 FATAL/AndroidRuntime 异常，焦点回到 MainActivity（通过）。\n- 清理（第二轮及竖屏补测后）：恢复原始 SQLite 数据库（SHA-256 `67d944cbf890288064e7c34f50682dae5a98e87594c9e00e85488cffa37cb826`，仅 `project_c6a59af52b6b` 与 `project_ac040235aa4d`、4 条 media）、删除 `project_p20vid` 及临时测试素材、`/data/local/tmp/p20*` 与临时 DB、临时校准偏好 `headset_calibration.xml`、孤立测试项目目录；保留原始 512 工作室环境缓存；复核进入空间日志 `space load: media=2`；应用强停、logcat 清空；`main` 未动、未 push。证据截图与结果保存在忽略目录 `android/dist/p20-test/`（`fix_video_results.json`、`fix_portrait_device.json`、`fix_shots/`）。

## 6. 限制与待补测

- **头显注视物理交互待人工复测**：设备固定桌面无法转动，头显模式仅验证了横屏双眼渲染、畸变、分辨率、60fps、素材墙与返回键退出；佩戴后转头注视打开/切换/返回、注视门 1.3s 退出、注视回正牌/长按音量键回正需人工补测。1.3s 停留/移开取消/门/翻页/回正/环绕切换/返回屏蔽逻辑由 `GazeControllerTest` 11 项覆盖，且手持模式复用同一目标与动作链路。
- **手持“转手机看”物理转动待人工补测**：传感器已注册（日志 `hasSensor=true`）、静止零漂移（yaw/pitch 0.000）且增量数学由 `HandheldLookMathTest` 5 项覆盖；设备固定桌面未做物理转动实测。
- **校准对头显画面的效果**：已确认默认/编辑/重开/恢复默认与 SharedPreferences 持久化；修改 FOV/IPD/畸变后的头显画面未做修改前后 A/B 截图或像素对拍。
- 视频声音听感/音画同步未录音对拍（MediaCodec 日志确认 AAC 音频解码输出）；循环播放长时稳定性、切后台/来电打断未测；手动暂停/恢复已在第二轮真机验证通过；onPause 暂停后 onResume 不自动续播（需点播放）未做切后台实测。
- 大量素材（>48 项 / 多页频繁切换）性能与纹理 LRU 未压测；仅验证 24 项两页与原始 2 项。
- 环境动态层（串灯闪烁、浮尘、窗口/台灯呼吸光）为视觉存在性确认，未量化；512 环境贴图在贴近墙面时可能偏软；环境不包含门可开启动画（门为静态贴图 + 门牌/高亮 + 退出淡出）。
- 仅 Xiaomi 23117RK66C / Android 16 竖屏手持与横屏头显验证；其他机型、Android 14、横屏手持（FULL_SENSOR 横置）、折叠屏与高刷未测。
