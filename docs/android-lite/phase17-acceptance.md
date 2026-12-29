# P17 版本/检查点真机验收清单（已完成）

设备：Xiaomi 23117RK66C（manet），Android 16 / API 36（serial 11ada726）。  
执行状态：**2026-12-29 已在设备 11ada726 完成下列可执行项**，实测数据见 `phase17-report.md` 第 3–4 节；未覆盖项见第 G 节。  
最终验收 APK：`android/dist/StoryForge-Android-Lite-debug.apk`，54,226,629 bytes（51.71 MiB），SHA-256 `7d55ae7e2f0940a3bec8410f07bb5ac8cb98f1a993e4b141010c923870b607ad`，versionName `0.17.0-p17` / versionCode 18（`verify_apk.py ok:true`），已安装真机完成最终冒烟（版本/面板持久化列表/404 文案/关闭面板后预览 READY）。主要真机交互在最终构建前的同源 APK（仅 404 文案空格差异）上完成并通过。  
清理：测试工程 `project_1c50238783d7` 已删除，仅保留用户项目 `project_ac040235aa4d`；`model_settings.enc` 未改（SHA-256 前缀 `e587a50f3f81`）；adb forward 已移除；应用已强停、logcat 清空；`main` 未动、未 push。

## A. 存储、格式与 PC 兼容

1. 创建命名版本（正式/草稿来源）返回 201，生成 `editing/snapshots/versions/ver_*.json`，索引 `editing/snapshots/index.json` 独立 `revision` 递增，条目含 id/name/description/revision/snapshot_path/sha256/created_by/created_at/session_id/expires_at + source/source_draft_id。（通过）
2. 创建检查点（命名/默认名）返回 201，`snapshots/checkpoints/ckp_*.json`，命名检查点 `expires_at` 恰为 7 天后，`session_id=android`，默认名「检查点」；自动检查点 `created_by=system`、`session_id=restore`、`reason=pre_restore`。（通过）
3. 快照文件不可变，条目 sha256 与实际写入字节一致；5 个版本 + 7 个检查点全部 sha 匹配。（通过）
4. PC `SnapshotIndex` 模型解析真机索引成功（`schema_version=1.0, revision=17, versions=5, checkpoints=7`）；PC `EditingDocument` 校验真机正式文档（revision 6）与版本/检查点快照均 `ok:true`（schema 1.7）。（通过）
5. 检查点 7 天过期、每 session 20 个裁剪、索引损坏备份 `.corrupt-*`、快照路径穿越/损坏 JSON/文档校验失败、索引写失败孤儿清理：仅 JVM 单测覆盖，未真机改时钟/造磁盘满验证。（待补测）

## B. 接口与校验（最终 APK 冒烟 + 前序同源 APK）

1. `GET/POST /editing/versions`、`POST /versions/{id}/restore`、`DELETE /versions/{id}`、`GET/POST /editing/checkpoints`、`POST /checkpoints/{id}/restore`、`DELETE /checkpoints/{id}`、`GET /editing/changes` 均按约定工作。（通过）
2. 空名/121 字名称 422 `EDITING_OP_INVALID`；非法 source 422；无活动草稿选 `source=draft` 422「当前没有活动草稿，无法快照草稿」；`expected_index_revision=999` 409 `EDITING_INDEX_CONFLICT`。（通过）
3. 恢复/删除不存在或非法版本 404 `EDITING_VERSION_NOT_FOUND`（文案「版本不存在：…」）；删除不存在/非法检查点 404 `EDITING_CHECKPOINT_NOT_FOUND`；不存在工程 404 `PROJECT_NOT_FOUND`；`changes` 非法 `since_revision/limit` 422。（通过）
4. 快照文件被篡改（`{broken`）后恢复 422 `EDITING_SNAPSHOT_CORRUPT`「快照 sha256 不一致」，当前 `meta.revision`/`last_write`/条目/版本与检查点数量/revisions 不变。（通过；仅记录到工作台同步时间戳变化）
5. 版本/检查点创建不改当前工作台内容与 `meta.revision`。（通过）

## C. 草稿/正式快照切换与恢复安全

1. 有草稿时创建来源可选「当前草稿」或「正式时间线」：草稿版本/检查点带 `source=draft, source_draft_id`，正式来源带 `source=formal`；无草稿时自动仅正式，草稿来源被 422 拒绝。（通过）
2. 草稿目标恢复（UI）：确认卡展示名称/类型/来源/创建时间/revision 与「覆盖当前草稿、清空撤销/重做、正式时间线不受影响、恢复前自动存为检查点」文案；点「确认恢复」后草稿由 3000ms+文字 1 条回到 6000ms+文字 0，`undo_count=0`；正式 `project.json` 哈希前后一致（`0e185511…`）。（通过）
3. 恢复前强制自动检查点：草稿恢复生成「恢复前自动检查点 · 正式基线 v1」（source draft / reason pre_restore）；恢复该检查点后草稿回到 3000ms+文字 1、撤销 0；正式恢复生成 `ckp_7a48743e16f3`（source formal / reason pre_restore），可用其回滚正式到改动 B（revision 5，文字 1）。（通过）
4. 无草稿正式目标恢复（UI）：确认卡为正式覆盖说明；确认后 revision 4、文字 0，旧正式备份 `revisions/rev_3.json` 生成，`project.json` 哈希变化；`meta.name/created_at/status/app_version` 保留，`last_write.result.operation=restore`；自动检查点 source formal；变更流记录含 `restored_from` 与 `backup_checkpoint_id`；随后再次恢复基线版本为 revision 6。（通过）
5. 防误操作：恢复/删除均为面板内二次确认卡片（非 `window.confirm`）；删除点取消版本数不变，确认后条目与快照文件移除；写操作按钮受 `canEditNow`/busy 禁用。（通过）
6. AI 运行锁 409 `EDITING_LOCKED_AGENT_RUNNING` 与导出期间面板写按钮禁用：沿用既有 `ensureEditable`/`canEditNow` 路径，未在真机单独触发。（待补测）

## D. 最近变更摘要

1. `GET /editing/changes?since_revision=0&limit=100` 返回 1–16 条连续 revision；覆盖添加素材、裁剪片段、添加文字、保留草稿、丢弃草稿、撤销上一步、重做操作、恢复版本/检查点（含 scope、doc_revision、sequence_revision、draft_id、restored_from、backup_checkpoint_id）。（通过）
2. 版本面板「最近变更」倒序显示最近 12 条（#revision 摘要、草稿/正式徽标、actor、时间），刷新按钮可用。（通过）
3. 非法 `since_revision=-1` / `limit=0` 返回 422。（通过）

## E. 版本面板 UI 与交互

1. 工具栏出现「版本」，sheet 标题「版本与检查点」；当前工作状态与恢复目标提示正确；有草稿显示「当前草稿 / 正式时间线」切换，无草稿仅正式时间线。（通过）
2. UI 创建「UI 草稿版本」（草稿源，sha 与草稿快照一致 `6c4d3b84…`）、「UI 检查点」、「UI 正式快照」（切到正式源）；空态/列表项/检查点过期时间/「恢复前自动」徽标显示正常。（通过）
3. UI 恢复草稿/检查点/正式版本/正式检查点后工作台投影、版本/检查点/变更列表与提示文案同步刷新；清空失效选中。（通过）
4. 关闭面板后原生预览重新挂载：`attached=true, state=READY, error=null`。（通过）
5. 创建/恢复/删除过程中按钮 busy 防重复提交、面板输入校验空名/超长提示：代码与 UI 禁用实现，未逐项慢速操作复现。（待补测/代码检查）

## F. 预览与导出对拍

1. 导出 A3（恢复后基线 A）`rnd_dcf06496a3a2` 1,516,780 B、B2（正式改动 B 含文字 0.5–1.5s）`rnd_56a1cd9d6af3` 1,536,368 B、A4（再次恢复基线 A）`rnd_969706659384` 1,508,234 B；均 `succeeded`、warnings `[]`，H.264 1280×720 15fps 90 帧 6.000s + AAC。（通过）
2. 导出帧对比：A3 vs A4 在 1s mean_abs 0.5032 / p95 3 / >30 像素 67，2s 全 0；A3 vs B2 在 1s mean_abs 1.2547 / max 255 / >30 像素 6450，2s mean_abs 0.0056 / >30 像素 0（文字窗口外一致），证明恢复准确。（通过）
3. 原生预览：`previewSeek(1000)` 后 `state=READY、positionMs=lastFramePtsMs=lastSeekResultPtsMs=1000、error=null`。（通过）
4. 预览截图（1370×770 区域）vs A4 1.0s 帧：原始 mean_abs 31.984 / p95 117 / luma correlation 0.8897；用 DOM 8 色校准点三线性前向 LUT 补偿后 mean_abs 4.711 / p95 10.0。（通过；单帧/单时间点）
5. 多时间点/多帧预览对拍未做。（待补测）

## G. 进程恢复与清理

1. 工作台版本数据跨 `am force-stop` 重启保留：新端口 38217，正式 revision 6/6000ms/视频 1，版本 5、检查点 7、变更 12（当时值）仍可列出。（通过）
2. 测试工程 `project_1c50238783d7` 已删除，仅剩用户项目 `project_ac040235aa4d`；`model_settings.enc` SHA-256 未变；adb forward 移除、应用强停、logcat 清空；未 commit/未 push、`main` 未动。（通过）
3. 未覆盖/待补测：AI 锁/导出锁真机触发；检查点过期/20 上限/索引损坏/磁盘满/路径穿越真机；恢复后预览自动重建（仅重新加载/关闭面板后 READY 已测）；多帧对拍；其他机型/竖屏；变更流不含 AI 逐工具修改与版本创建删除（与 PC 语义一致，按范围）。
