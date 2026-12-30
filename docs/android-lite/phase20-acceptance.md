# P20 进入空间 · 第一期空间壳真机验收清单（已完成；头显注视物理转动待人工复测）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726，1440×3200）。验收临时创建的 `project_p20testa`（14 项）与 `project_p20testb`（8 项）及测试数据库已在验收后清理并恢复原始数据；`model_settings.enc` 未改动；最终应用已强停、logcat 已清、无 adb forward；`main` 未动、未 push。  
执行状态：**2026-12-30 已在设备 11ada726 完成 A–H 全部可执行项；头显头部转动注视、手持物理转手机与校准 A/B 目视按第 I 节待人工补测；试用发现的两项问题（中央大屏偏小、连续切换视频卡住）已修复并完成 J 节真机复测**。

最终验收 APK（含试用问题修复）：`android/dist/StoryForge-Android-Lite-debug.apk`，57,372,083 bytes（54.71 MiB），SHA-256 `565d771a73f2990d005685ed93e3bc0aef46ecf0d654184961d2a69be572f96d`，versionName `0.20.0-p20` / versionCode 21（`verify_apk.py ok:true`），已安装真机复测（首轮验收构建 57,355,699 bytes / SHA-256 `c009beb61db4f5954b09409f215ebf0616e8a1057ee7e7c769f444ee417bf702`）。

## A. 入口与模式选择

1. 故事墙（`home` 路由）顶栏显示「进入空间」按钮；其他页签不显示；阶段徽标为 P20。（通过，`shot_home.png`）
2. 点击按钮弹出原生选择框：头显模式（横屏双眼）/ 手持模式（单屏）/ 空间校准 / 取消。（通过，`shot_chooser.png`）
3. 三个入口分别启动 SpaceActivity（headset/handheld）与 CalibrationActivity。（通过）

## B. 素材墙、排序过滤与翻页

1. 项目顺序沿用项目列表（更新倒序），项目内按上传顺序（`created_at ASC, id ASC`）；不显示项目分区/归属标记；`audio`、`art_text` 不出现在墙上。（通过：页面标签「共 24 项素材」= 20 图 + 4 视频；现有 1 音频 + 1 艺术字被排除）
2. 每页 12 项，默认停在最新页：24 项显示「第 2 / 2 页」，12 张卡片；`上一页` 高亮可用、`下一页` 暗显禁用。（通过，`shot_handheld5.png`）
3. 准星瞄准「上一页」点按 → 翻到「第 1 / 2 页」，显示 A00–A11 共 12 张旧素材；`上一页` 禁用、`下一页` 高亮；日志 `page=1/2 items=12`。（通过，`shot_page1c.png`）
4. 封面复用现有缩略图缓存：图片/视频显示缩略图；源文件缺失的 P19 视频行显示「视频」占位卡（清理后原始数据中同样显示占位卡，用户真实视频正常显示）。（通过，`shot_clean_original_space.png`）

## C. 打开素材、同项目环绕与视频

1. 点按 A03 图片 → `OPEN_MEDIA`；A03 飞向中央放大，同项目其他 13 项（含跨页素材）错峰飞入环绕轨道；播放按钮暗显。（通过，`shot_stage_img.png`）
2. 点按 B00 视频 → 中央播放视频；环绕只出现 B 项目其余 7 项 B01–B07，无 A 项目素材；播放按钮显示「暂停」。（通过，`shot_stage_video_b.png`）
3. 环绕切换：准星命中 A13（`OrbitItem(13)`）点按 → `SWITCH_HERO`、`hero video start ...p20_a_13.mp4`；中央变为 testsrc2 视频播放，原英雄 A03 回到轨道，其他素材重排。（通过，`shot_stage_video1.png`）
4. 播放/暂停：点按暂停 → `TOGGLE_PLAY`、按钮显示「播放」、时间码两帧间隔 1.2s 冻结在 00:00:00.651；再点按恢复播放；整个空间仅 1 个 ExoPlayer，墙与轨道始终封面。（通过，`shot_video_pause.png`）
5. 帧率：手持/头显运行日志持续 59.6–61.5fps。（通过）

## D. 返回、退出、回正

1. 点按「返回素材墙」→ `BACK_TO_WALL`；点击瞬间截图可见卡片在半空飞回、按钮/压暗幕布淡出，约 0.7s 后回墙且 A03 回原位；视频停止。（通过，`shot_back_mid.png`、`shot_back_done.png`）
2. 舞台态系统返回键仅关闭舞台回墙（焦点仍在 SpaceActivity）；墙面态返回键退出到 MainActivity。（通过，日志 `back consumed: closing stage to wall` / `back exits space`）
3. 转向身后 +Z 墙，准星命中门（`target=GazeTarget$Door`）点按 → `EXIT_DOOR`，Activity 结束回 MainActivity；门板/门框/把手/门垫/门牌可见。（通过，`shot_door_aim4.png`）
4. 准星命中正面墙「视角回正」牌点按 → `RECENTER`，视角回到正面墙水平中心并弹「视角已回正」Toast；四面墙均有回正牌（正面右上、其余居中，背墙牌位于门上方）。（通过，`shot_recenter.png`、`shot_door_aim.png`）

## E. 工作室环境

1. 身后门 + 门框/门板/把手/开关/相框/门垫/门牌；左墙窗（窗框/窗棂/窗台/窗帘/蓝天云/绿意）、窗边绿植、地面阳关投影；右墙书桌/抽屉柜/桌腿、台灯、书本、杯子、两张海报、挂钟；地板木纹/拼缝/地毯、踢脚线、顶角线、天花板；串灯/浮尘/暖色呼吸光。（通过，截图 `shot_desk.png`、`shot_door_aim4.png`、`shot_handheld5.png`、`shot_recenter.png`）
2. 环境首次生成 512 版本 `envMs=1574`，缓存命中 `envMs=0`；无外部模型/美术资源。（通过，日志与 6,291,456 B 缓存文件）
3. 动态层仅视觉存在性确认；闪烁/浮尘/亮度未量化。（部分验证，量化待补测）

## F. 头显模式

1. 进入头显：横屏 3200×1440 沉浸式，`mode=HEADSET`、`eyeFBO=2048x1843`、60fps，左右眼双画面（可见 IPD 视差）与桶形畸变，素材墙第 2/2 页与按钮牌正常渲染。（通过，`shot_headset.png`）
2. 墙面态系统返回键退出回 MainActivity。（通过）
3. 头显内注视停留 1.3s、移开取消、注视环绕切换、注视门退出、注视回正牌、音量键长按回正：**待人工佩戴复测**（设备固定桌面无法转动；`GazeControllerTest` 11 项覆盖逻辑，手持模式复用同一目标/动作链路）。

## G. 校准、空素材、杀进程恢复

1. 校准页默认值 63 mm / +0% / +0% / 75° / 100%；编辑为 65 / +0% / +0% / 80° / 120% 保存后 `shared_prefs/headset_calibration.xml` 写入一致；重开回显一致；「恢复默认」保存后回 63/0/0/75/100。（通过，`shot_calibration_edit.png`、`shot_calibration_reopen.png`）
2. 校准参数在新进入空间时由 `CalibrationStore.load` 读取；修改头显画面效果未做 A/B 目视/像素对拍。（待补测）
3. 空素材（清空 `media_files` 保留项目）：`media=0`，墙面显示「还没有素材 / 先在项目中上传图片或视频，再回到这里」，无翻页/页码，回正牌/门/房间正常；恢复数据库核对 26 条 media。（通过，`shot_empty.png`）
4. 手持空间内 `am force-stop` 后重启进入空间：`media=24`、默认第 2/2 页、环境缓存命中、校准偏好保留，无崩溃。（通过，`shot_after_kill_space.png`）
5. 清理后原始数据进入：`media=2`、第 1/1 页、共 2 项素材，用户真实视频显示、P19 缺失文件占位卡显示，音频/艺术字未显示。（通过，`shot_clean_original_space.png`）

## H. 构建、测试与清理

1. 全量单测：319/319 通过（42 个测试类；space 110 项 = 移植 69 + 新增/重写 41；第二轮修复后 `FocusLayoutTest` 仍 13 项但更新为放大/避让/命中几何），0 失败/错误/跳过。（通过）
2. 两套 `vue-tsc` exit 0，`npm run build:android` 成功，干净构建 APK 与 `verify_apk.py ok:true`，真机版本 0.20.0-p20 / versionCode 21；最终修复 APK 57,372,083 bytes / SHA-256 `565d771a73f2990d005685ed93e3bc0aef46ecf0d654184961d2a69be572f96d`。（通过）
3. 清理：恢复原始 SQLite DB（P19真机验收 + gqq口播，4 条 media 原样），删除 `project_p20testa`/`project_p20testb` 与临时文件/校准偏好/过时 1024 环境缓存；第二轮后又恢复原始 DB（SHA-256 `67d944cbf890288064e7c34f50682dae5a98e87594c9e00e85488cffa37cb826`）、删除 `project_p20vid`/竖屏临时素材/临时 DB/孤儿测试项目/校准偏好 `headset_calibration.xml` 并复核 `space load: media=2`；保留 512 环境缓存；应用强停、logcat 清空；`main` 未动、未 push。（通过）

## J. 试用问题修复复测（2026-12-30 第二轮）

1. 中央大屏放大：英雄上限 1.42×1.26m、展台距离 1.55m、墙卡上限 1.60×1.20m；16:9 中央大屏实测约 832×468px，6 项页 16:9 墙卡布局约 542×305px（中央 4:3 卡实测约 431×322px）；临时 9:16 测试视频中央约 421×749px vs 墙上竖屏卡约 181×322px；均明显更大。（通过，`fix_open_vid08_center.png`、`fix_portrait_wall_page2.png`、`fix_portrait_hero_hd.png`）
2. 放大后环绕轨道、按钮牌、分析牌预留区不遮挡：截图确认环绕只铺 50°..310° 弧、右侧中部预留区留空、按钮牌位于轨道下方；点按环绕/播放暂停/返回均命中新区域（`OrbitItem`/`PlayPause`/`BackButton` 日志）。（通过）
3. 连续切换视频：从 vid08 打开，15 步图片/视频交替切换（4 图 + 11 视频，含跨页 peers），再返回素材墙重开 vid09，共 13 次播放/12 个不同视频；每次 `playMedia→state=READY→firstFrame→firstGlFrame→isPlaying=true`，session 1..14 释放/创建配对，无 error/updateFrame failed，fps 60.1–60.2。（通过，`fix_video_results.json`、`fix_logcat_full.txt`）
4. 暂停/恢复与返回墙面重开：暂停两帧时间码均 `00:00:01.467`、恢复后变化且运动差 13.90 vs 暂停 4.63（紧裁 19.90 vs 5.51）；返回墙面重开 vid09 运动差 12.91（紧裁 16.69）。（通过）
5. 竖屏视频补测：临时 9:16 测试视频 `p20_vid_portrait.mp4` 日志全通过、运动差 4.92、中央 421×749px 明显大于墙卡 181×322px；测试后已清理。（通过）
6. 退出回归：原始数据（media=2）打开用户视频，返回键先关舞台回墙、再返回退出 Activity，日志 `back consumed` 与 `SpaceVideoPlayer: release`，无 FATAL，焦点回 MainActivity。（通过）
7. 构建与清理：单测 319/319、两套 `vue-tsc` 0、干净构建新 APK、`verify_apk.py ok:true`；设备恢复原始 DB 与项目（仅 2 个原始项目）、删除测试目录/临时文件/校准偏好，`space load: media=2`，应用强停、logcat 清空。（通过）

## I. 未验证/待补测

- 头显佩戴后头部转动注视停留（打开/切换/返回/门退出/回正牌）与音量键长按回正。
- 手持模式物理转动手机（传感器注册与静止零漂移已验证，`HandheldLookMathTest` 5 项覆盖增量数学；设备固定桌面无法物理转动）。
- 校准参数修改后的头显画面 A/B 目视/像素对拍。
- 视频音频听感/音画同步对拍、循环长时稳定性、后台/来电打断、onPause 后 onResume 自动续播（当前需手动播放；手动暂停/恢复已在 J 节真机通过）。
- 大量素材（>48 项/多页频繁切换）性能与 LRU；环境动态层量化；其他机型/Android 14/横屏手持/折叠屏/高刷。
