# P16 录音/TTS 真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）。  
执行状态：**2026-12-29 已在设备 11ada726 完成下列可执行项**，实测数据见 `phase16-report.md` 第 3–4 节；未覆盖项见第 G 节。  
最终验收 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，54,140,617 bytes（51.63 MiB），SHA-256 `b102ba8e296aa0f6279ca0747788833620b8712625fa7a6e5e2d5262773f7214`，versionName `0.16.0-p16` / versionCode 17（`verify_apk.py ok:true`），已安装真机完成 UI/导出验收。  
清理：测试工程已删除，仅保留用户项目 `project_ac040235aa4d`；`model_settings.enc` 已恢复（SHA-256 前缀 `e587a50f3f81`）；`sf_prefs.xml` 恢复；`RECORD_AUDIO` 已撤销；mock 云端/端口转发已清理；`main` 未动、未 push。

## A. 设置与探针

1. TTS 用途可配置并可测试：`POST /api/mobile/settings/models/test {purpose:"tts"}` 对 mock MiMo 返回 `ok:true, supported:true, message:"连接成功 · mimo-v2.5-tts"`；设置页 TTS 说明已更新、测试按钮可用。（通过）
2. 设置页 TTS 行展示已配置/未配置状态；保存/清除 Key 生效。（通过）

## B. 接口与校验（最终 APK）

1. 临时录音试听：`GET /api/mobile/recordings/rec_aaaaaaaaaaaa/file` → 200、`audio/wav`、`no-store`、192,044 B、RIFF；保存后同 URL 404。（通过）
2. 保存录音：`POST /editing/recordings` → 201，duration 2000ms / 48kHz / 1ch；非法字符名清理为 `______.wav`；重名生成 `______-2.wav`；临时文件删除；资产写入当前文档且 probe/analysis 时长为 2000。（通过）
3. 录音错误码：非法编号 422、临时文件不存在 404、44.1kHz 415、8-bit 415、空 PCM 415；超 100MB 413 仅单测/静态覆盖（设备未构造稀疏文件，待补测）。（通过/1 项待补测）
4. TTS：空文本/2001 字/音色 65 字/风格 501 字 422 `TTS_VALIDATION_FAILED`；清空 Key 503 `TTS_NOT_CONFIGURED`；不可用端口 502 `TTS_FAILED`；有效请求 201（`voice=冰糖, style=温柔, duration=1000, file_name=配音-…wav`）。（通过）
5. `add_audio`：A1 首落、重叠新建 A2、紧邻复用 A1、视频资产 422 `EDITING_OP_INVALID`、负起点 422、撤销/重做恢复均通过；生成音频资产在重新加载后保留时长。（通过）
6. PC Pydantic 校验最终真机草稿：`ok:true, schema_version:"1.7", assets:4, sequences:1, tracks:4, items:5, clip_items:4, text_items:1`。（通过）

## C. 权限与降级（最终 APK）

1. 首次点「开始录音」弹出系统麦克风权限对话框（仅在使用中允许/本次使用允许/拒绝），状态 `requesting_permission`，面板显示等待授权。（通过）
2. 首次拒绝：状态 `permission_denied`、`permission=denied, can_ask_again=true`；面板显示提示 +「去设置」「重新授权」+ 降级说明「无法录音时仍可使用「配音」或添加已有音频素材」。（通过）
3. 再次请求并选「拒绝且不再询问」：`permission=permanently_denied, can_ask_again=false`；面板仅显示「去设置」+ 永久拒绝说明 + 降级说明；系统 flags 为 `USER_SET|USER_FIXED`。（通过）
4. 权限恢复后返回/刷新：控制器复位为 `idle`，面板显示「开始录音」；录音不可用时配音/现有添加素材不受影响。（通过）
5. 「去设置」按钮实际跳转系统应用设置页：按钮显示已验证，跳转点击未单独验证。（待补测）

## D. 录音 UI 与后台（最终 APK）

1. 授权后开始录音：状态 `recording`，实时 elapsed/level/peaks 更新，`RecordingService` 前台服务运行（`isForeground=true`）。（通过）
2. 录音中切后台（Home）2s：仍保持 `recording`，elapsed 2280→4660ms、size 218,924→447,404 B；回前台 5860ms。（通过）
3. 停止录音：状态 `stopped`，duration 5920ms、size 568,364 B；试听 200/RIFF/48kHz/1ch/16-bit/568,364 B；`<audio>` src 指向试听接口；默认名称 `录音-20261229-150728`。（通过）
4. 改名「真机录音测试」保存：提示「录音已插入音频轨（5.9 秒）」；与 A1 TTS 重叠自动落新建 A2（0–5920ms）；工作台计数与资产正确；提取 WAV 为 48kHz/1ch/16-bit/5920ms，RMS 0.0022、peak 0.0819。（通过）
5. 重录/取消/关闭清理/杀进程孤儿清理/10 分钟或 100MB 自动停止/来电打断：代码已实现，未在真机逐项实测。（待补测）

## E. 配音 UI（最终 APK）

1. 无选中「配音」面板：9 个音色 chips + 风格输入；选「冰糖」+「温柔」生成「P16真机配音测试」→ 提示「配音已插入音频轨（1.0 秒）」，A1 0–1000ms，资产 `配音-P16真机配音测试.wav`。（通过）
2. 新增文字「真机文字配音」（2500–4000ms）选中后点「配音」：文本预填、插入位置 00:02（文字起点）；生成后落 A1 2500–3500ms。（通过）
3. 清空 TTS Key 生成：显示未配置错误与「去设置」按钮，点击跳转 `#/settings`；恢复配置成功。（通过）
4. 生成/关闭时迟到响应、锁定态禁用等边界仅代码审查，未逐一真机验证。（待补测）

## F. 导出、音频与预览对拍（最终 APK）

1. 导出草稿 `drf_b6bf66b7fdb8` → `rnd_e5dda8bee2c8` 成功，warnings `[]`，1,481,641 B；ffprobe H.264 1280×720 15/1 6.000s + AAC 44100Hz 单声道 6.033s。（通过）
2. 导出音频分析：TTS1 0.15–0.85s 440Hz 分量 0.2996（mock 约 0.3）、主频 440Hz；TTS2 2.65–3.35s 440Hz 0.2995、主频 440Hz；间隔/录音窗口主频 660Hz（视频源原声），440Hz 分量为 0；录音轨低电平未单独隔离对拍。（通过/隔离对拍待补测）
3. 原生预览：草稿状态 `READY`；seek 1000/3000ms 后 `lastSeekResultPtsMs/lastFramePtsMs` 一致、`error=null`。（通过）
4. 预览/导出帧对拍：设备截屏存在全局显示色彩变换（DOM 色块校准证明）；8 色三线性 LUT 补偿后 1000ms mean_abs 6.199 / p95 20.165，3000ms mean_abs 7.137 / p95 20.247（未补偿 35.225/36.045）。（通过，方法见报告 4.6）
5. 干净构建 APK 校验与安装版本：`verify_apk.py ok:true`，设备安装 `0.16.0-p16` / 17。（通过）

## G. 未验证/待补测汇总

- 真实 MiMo 云端 TTS（真实 Key）合成与探针。
- 麦克风被来电/其他应用抢占的中断回调真机触发。
- 录音 10 分钟/100MB 自动停止、重录音、取消/关闭清理、杀进程孤儿临时文件清理。
- 超 100MB 录音端点 413 真机构造。
- 「去设置」按钮跳转系统应用设置页、Agent/导出锁下录音/TTS 409 真机路径。
- 已录声源与导出音频的逐样本隔离对拍（当前仅 TTS 440Hz 强信号对拍与录音文件有效性统计）。
- 其他机型、竖屏、蓝牙/外接麦克风；按确认不含系统 TTS 兜底。
