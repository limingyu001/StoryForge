# 外部模型调用统一层 + 模型设置面板 · 设计方案（v2 · 已按拍板修订）

> 状态：**设计已实现**（`backend/model_gateway/**`、`/api/settings/models` 与前端 `/settings` 已落地；本文件保留为设计与实施记录）。
> v1 → v2 修订依据：用户 4 条修正 + 9 项确认。修订点集中在 **单一配置源 / 视觉一律 data URI 且去 SDK / ASR endpoint 退役 / 聚合失败显式标记**。
>
> **文档审查更新（当前实现要点；正文历史口径以此为准）**：
> - **首启不自动迁移旧 Key**：数据目录缺少 `model_settings.json` 时，`ensure_model_gateway` 写入 `build_default_settings()` 默认模板（六用途预置默认 base_url/模型、API Key 为空、`legacy_migrated_at=None`）；`migrate_legacy_model_settings` 只供显式导入流程/测试调用（`backend/app/core/model_gateway_runtime.py`、`backend/model_gateway/legacy_migrate.py`）。
> - **文件跟随数据目录**：`<data_dir>/model_settings.json`（`data_dir` 默认 `%LOCALAPPDATA%\\StoryForge`），不是固定 `PROJECT_ROOT/storage/model_settings.json`；文件名由 `Settings.model_settings_file` 派生。
> - **schema_version = 2**，并新增 `asset_library` 段（`base_url` / `agent_key` / `sources` / 时间戳）；在线素材库配置由 `/api/settings/asset-library` 维护（`model_gateway/settings_store.py`）。
> - **向量存储已变更**：`analysis_chunks.embedding` 与 `embedding_cache.embedding` 为 SQLite BLOB（`EmbeddingBlob`，1024×float32 = 4096 字节），不再是 `Vector(1024)`。
> - **单一 Python 运行时**：后端与分析引擎共用一个 Python 3.12 环境与 `backend/requirements.txt`，不再有独立引擎 venv/依赖；`dashscope` 依赖已删除。
> - **运行时读取范围**：`Settings` 不读取 `backend/.env`；模型用途只从 `model_settings.json` 解析。旧 `agent_*`/`tts_*`/`mimo_*`/`embedding_*` 字段仅作兼容声明，不参与运行时解析。
> - 前端设置页路由为 `/settings`；接口为 `GET/PUT /api/settings/models`、`GET /api/settings/models/catalog`、`POST /api/settings/models/test`。

## 修订记录

| # | v1 写法 | v2 定稿 |
|---|---|---|
| R1 | 多级回退链：新设置 → `Settings`(.env) → `config.json` → `api_keys.json` → 预设 | **单一真值**：`storage/model_settings.json` 是运行时唯一配置源。`.env`(`Settings`)、`analysis_engine/api_keys.json`、`analysis_engine/config.json` 的模型相关项**只在首次启动迁移一次**，迁移后运行期**不再读取**；无回退链 |
| R2 | 视觉保留 `dashscope_sdk` 适配器 + `file://` | 视觉**一律 base64 data URI**，只走 OpenAI 兼容 `/chat/completions`；**删除 `dashscope_sdk` 适配器**，迁移完成后从 `requirements.txt` / `requirements-lock.txt` 删除 `dashscope` 依赖 |
| R3 | ASR endpoint 来自 `config.json speech.endpoint`（写死整条 URL），可覆盖 | ASR/TTS URL 一律由 `base_url` + `/chat/completions` 推导；`speech.endpoint` **退役**，不留覆盖口（`config.json` 里该键删除，`config.py` 的校验删除） |
| R4 | 聚合失败 → `_fallback_result(code="aggregation_failed")`，无显式状态 | 保留 fallback 产物，但**必须显式** `aggregation.status="failed"`（契约补字段）+ `AnalysisResult.status="partial"` + `warnings[code="aggregation_failed"]`，run 不再把它当 `ok`；不允许静默 |
| R5 | 9 项待确认 | 全部拍板，见 §13（含：汇总跟随「视觉」用途、ASR 缺 Key 硬报错、清 Key=未配置报错、测试连接对 ASR/TTS 发真实小请求、embedding 维度锁定 1024） |

---

## 0. 本阶段报告

- 改动文件：仅 `docs/model-gateway-design.md`（v1→v2 重写）。
- 盘点依据：两个只读子 agent 并行全仓扫描（`backend/app`、`backend/analysis_engine`、`frontend/src`）。
- 测试结果：`backend/.venv/Scripts/python.exe -m pytest tests/test_editing_tts.py tests/test_embedding_service.py -q` → **7 passed**（基线可用，尚未改代码）。

---

## 1. 现状盘点结论（事实）

> 以下为方案编写时的代码盘点（含当时的 `Vector(1024)`、两套 venv、`.env`/`api_keys.json` 读取等），不代表当前实现；当前实现要点见文首「文档审查更新」。

| # | 用途 | 调用点 | 当前协议 |
|---|---|---|---|
| 1 | 导演 / 剪辑 decision loop | `backend/app/agent/llm.py:75-189`（`OpenAICompatibleClient`）；调用方 `loops.py:193,448`、`orchestrator.py:925,999` | httpx 手拼 `/chat/completions`，Bearer，`response_format` json_schema→json_object 降级，`enable_thinking:false` |
| 2 | Turn planner | `backend/app/agent/turn_planner.py:99-122`（复用同一 client） | 同上，`max_tokens=800` |
| 3 | 视觉（逐帧/批量/拼图/镜头汇总） | `analysis_engine/storyforge/visual.py:1191,1198,1244,1264,1316,1325,1574` → `_vision_client` :1584 | `dashscope` SDK `MultiModalConversation`，图片传 `file://` URI |
| 4 | 跨模态汇总 | `analysis_engine/storyforge/aggregation.py:261-279,665-717` | 同上 SDK，`call_text`；失败静默 fallback（:789-797） |
| 5 | ASR | `analysis_engine/storyforge/asr.py:29-128`（`MimoASRClient`） | `requests` 手拼 MiMo `/chat/completions`，`api-key` header，`input_audio`（data_uri / raw_base64 自动回退）；endpoint 写死 `config.json:116` |
| 6 | TTS | `backend/app/services/tts_service.py:131-185` | httpx 手拼 MiMo `/chat/completions`，`api-key` header，`audio:{format,voice}`，文本在 assistant 消息 |
| 7 | 向量 | `backend/app/services/embedding_service.py:81-212` | httpx 调 DashScope **原生** `services/embeddings/text-embedding/text-embedding`（`input.texts` + `parameters.text_type`） |

收敛问题（设计要解决的）：`/chat/completions` 手拼 3 处；chat 客户端 2 套；JSON 宽容解析 3 套；"未配置 Key" 判定 4 套；重试 4 套（TTS 无）；`qwen3.8-flash` 出现 4 个字段；MiMo base_url 默认值 4 处字面量；无模型能力/上限建模；**3 处静默降级**（ASR 缺 Key → `status="unavailable"`；聚合失败 → `_fallback_result`；planner 异常 → 关键词路由）；前端无设置入口也不存 Key；后端无设置表、无 Alembic（最相近模板：`asset_library/installs.py` 的 `RLock + 原子写 JSON`）；`main.py:48` / `db/session.py:8` 模块级 `settings` + `deps.py` 全 `@lru_cache`（改配置不会自动生效）。

关键数据现状（v2 迁移会用）：
- `backend/analysis_engine/config.json` 模型相关键：`visual.dashscope_model / model_temperature / model_max_retries / model_retry_backoff_ms`、`aggregation.model / temperature / max_tokens / max_retries`、`speech.endpoint / model / language / payload_style / timeout_s / max_retries / concurrency / max_base64_bytes`；非模型键（`media/audio/vad/visual 采样与压缩/output`）留在原地。
- `backend/.env` 模型相关键：`AGENT_BASE_URL / AGENT_API_KEY / AGENT_DIRECTOR_MODEL / AGENT_EDITOR_MODEL / AGENT_*_TEMPERATURE / AGENT_MAX_OUTPUT_TOKENS / AGENT_LLM_TIMEOUT_SECONDS / AGENT_ENABLE_THINKING / AGENT_JSON_MODE`、`TTS_MODEL / TTS_VOICE / TTS_TIMEOUT_SECONDS / TTS_MAX_CHARS / MIMO_API_KEY / MIMO_BASE_URL`、`EMBEDDING_PROVIDER / EMBEDDING_MODEL / EMBEDDING_DIM / EMBEDDING_BATCH_SIZE / EMBEDDING_REGION / EMBEDDING_BASE_URL / EMBEDDING_API_KEY / EMBEDDING_INSTRUCT`。
- `backend/analysis_engine/api_keys.json`：`dashscope.api_key`、`mimo.api_key`、`mimo.base_url`（`REPLACE_ME` 视为空）。
- `vector` 列固定 `Vector(1024)`（`models/analysis.py:167,184`）；`api_keys.json` 已被 `.gitignore` 的 `**/api_keys.json` 忽略；`storage/model_settings.json` 目前不存在、未被跟踪，**需新增 `.gitignore` 行**。

---

## 2. 目标 / 非目标

**目标**：① 设置面板按 6 用途配置 provider / baseURL / API Key / 模型（含自定义），Key 只落后端、前端脱敏，提供"测试连接"；② 统一调用层（业务只声明用途+参数）；③ 能力建模 + 参数自动钳制 + 未知模型保守默认 + 面板提示。

**非目标**：不改 agent 的"严格 JSON decision"协议（不引入 native tool calling）；不改 embedding 存储列；不引入 Alembic；不重写 `analysis_engine/config_panel.html`（保留并标注"旧"）；不改提示词与业务流程；不改非模型类引擎参数（采样、VAD、output 等）。

---

## 3. 总体架构

### 3.1 共享包 `backend/model_gateway/`（纯标准库，HTTP 传输可注入）

```
backend/model_gateway/
  purposes.py        # Purpose: DIRECTOR / EDITOR / VISION / EMBEDDING / ASR / TTS（汇总复用 VISION）
  types.py           # ModelCapability, ResolvedEndpoint, ChatResult, EmbedResult, ClampRecord, CallMeta, ProbeResult
  catalog.py         # PROVIDERS 预设 + 内置模型能力表 + UNKNOWN_CAPABILITY（保守默认）
  clamp.py           # 纯函数钳制规则
  settings_store.py  # storage/model_settings.json：原子写 / mtime 热加载 / 脱敏 / 首次迁移 / .gitignore 说明
  legacy_migrate.py  # 一次性迁移器（Settings + api_keys.json + config.json → model_settings.json）
  resolve.py         # 只读 JSON + catalog：→ ResolvedEndpoint 或 ModelNotConfiguredError
  transport.py       # Transport 协议 + HttpxTransport(FastAPI，共享 client) + RequestsTransport(引擎 venv 有 requests)
  adapters/
    chat_openai.py   # OpenAI 兼容 /chat/completions：文本 + 图片 data URI（唯一 chat 适配器）
    embeddings.py    # openai (/embeddings) 与 dashscope_native (services/embeddings/text-embedding/text-embedding)
    asr_mimo.py      # MiMo /chat/completions，input_audio
    tts_mimo.py      # MiMo /chat/completions，audio 字段
  errors.py
  gateway.py         # Gateway 门面
```

- **没有 `chat_dashscope_sdk.py`**：`DashScope` 视觉/文本也走 `chat_openai`（compatible-mode `https://dashscope.aliyuncs.com/compatible-mode/v1` + base64 data URI）。迁移完成后 `analysis_engine/requirements.txt` 与 `requirements-lock.txt` 删除 `dashscope`，引擎 `storyforge/llm.py` 不再 `import dashscope`。
- 依赖注入：FastAPI 侧复用 `agent/llm.py:28-49` 的共享 `httpx.Client`（`verify=certifi.where()`、`trust_env=False`、连接池 20/10）；引擎侧注入 `RequestsTransport`（引擎 venv 有 `requests`=2.34.2，**不要依赖 dashscope 传递进来的 httpx**）。
- 引擎通过 `backend/` 在 `sys.path` 上 `import model_gateway`（`main.py` 头部插入，路径由 `--model-settings` 反推 `backend/`，或由启动器显式传 `--gateway-root`）。

### 3.2 请求链路

```
业务代码 → gateway.chat(purpose=..., messages=..., temperature=..., max_output_tokens=..., response_format=...)
  1) store.snapshot()    # mtime 热加载，读 storage/model_settings.json（唯一真值）
  2) resolve(purpose)    # JSON 显式字段 + catalog 预设默认 → ResolvedEndpoint；缺 base_url 或 key → ModelNotConfiguredError
  3) capabilities        # 内置表命中 known=True；否则 UNKNOWN_CAPABILITY + warnings
  4) clamp               # 钳到模型可接受范围，产出 ClampRecord 列表（不报错）
  5) adapter             # 组 body/header
  6) transport           # 超时 + 重试（Retry-After / 指数退避 / 只重试瞬时错误）
  7) parse               # ChatResult(content, model, tokens_in, tokens_out, finish_reason, clamped, raw)
```

### 3.3 配置写入与两进程

- **FastAPI 进程是唯一写者**：`PUT /api/settings/models` → `RLock` + 临时文件 + `os.replace`（照 `asset_library/installs.py:58-66`）；写入后 `mtime` 变。
- **读**：`settings_store` 每次 `stat().st_mtime` 比较，变了才重解析 → 保存后下一次模型调用立即生效；`Gateway` **不缓存解析结果**（只缓存"已降级能力记忆" `(base_url, model)`，保存后清空）。
- **引擎子进程**：`AnalysisEngineRunner.build_command`（`app/services/analysis_engine.py:58-77`）与 `TimelineSubtitleService`（`app/services/timeline_subtitles.py:107-112`）追加 `--model-settings <路径>`；`main.py` 接收并传给 `load_config`；子进程同样 `mtime` 热加载 → 运行中的 run 下一次调用即用新配置，无需重启。
- 写后清理：`invalidate_model_clients()` 清 gateway 降级记忆 + 相关 `@lru_cache`（`get_turn_orchestrator` / `get_tts_service` / `get_embedding_service`），避免"保存了却还是旧 Settings 实例"。

---

## 4. 配置数据结构（单一来源）

### 4.1 `storage/model_settings.json`（运行时唯一真值）

路径：`Settings.model_settings_file`，当前实现为由 `data_dir` 派生的 `<data_dir>/model_settings.json`（`data_dir` 默认 `%LOCALAPPDATA%\\StoryForge`；显式设置 `MODEL_SETTINGS_FILE` 可覆盖）。文件只承载模型/素材库配置，不承载其他 Settings。

```jsonc
{
  "schema_version": 1, // 设计稿示例；当前实现为 2，并含 asset_library 段
  "legacy_migrated_at": "2026-12-21T10:00:00+08:00",
  "legacy_sources": ["backend/.env", "analysis_engine/api_keys.json", "analysis_engine/config.json"],
  "purposes": {
    "director": {
      "provider": "dashscope",                    // 预设 id，或 "custom"
      "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
      "api_key": "sk-...",                        // 只落后端；GET 永不返回明文
      "model": "qwen3.8-flash",
      "custom_model": false,
      "params": { "temperature": 0.7, "max_output_tokens": 4096, "timeout_seconds": 120, "max_retries": 1 },
      "capability_overrides": null,
      "updated_at": "2026-12-21T10:00:00+08:00"
    },
    "editor":    { "params": { "temperature": 0.2, "max_output_tokens": 4096 } },
    "vision":    {
      "provider": "dashscope",
      "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
      "model": "qwen3.8-flash",
      "params": {
        "temperature": 0.0, "max_output_tokens": 8192, "timeout_seconds": 120, "max_retries": 3,
        "model_retry_backoff_ms": 1000,
        "describe_concurrency": 4, "segment_concurrency": 3,
        "describe_batch_size": 4, "describe_layout": "separate",
        "enable_model_frame_compression": true, "model_frame_max_width": 960,
        "model_frame_jpeg_quality": 4, "enable_near_duplicate_filter": true
      }
    },
    "embedding": {
      "provider": "dashscope",
      "protocol": "dashscope_native",            // dashscope_native | openai
      "base_url": "https://dashscope.aliyuncs.com",
      "model": "qwen3.7-text-embedding-flash",
      "params": { "embedding_dim": 1024, "batch_size": 16, "timeout_seconds": 60, "max_retries": 3,
                  "region": "beijing", "instruct": "" }
    },
    "asr": {
      "provider": "xiaomimimo",
      "base_url": "https://api.xiaomimimo.com/v1",
      "model": "mimo-v2.5-asr",
      "params": { "language": "auto", "timeout_seconds": 120, "max_retries": 3, "concurrency": 3,
                  "max_base64_bytes": 9500000, "payload_style": "data_uri" }
    },
    "tts": {
      "provider": "xiaomimimo",
      "base_url": "https://api.xiaomimimo.com/v1",
      "model": "mimo-v2.5-tts",
      "params": { "voice": "mimo_default", "timeout_seconds": 120, "max_chars": 2000, "max_retries": 1 }
    }
  }
}
```

字段语义：

| 字段 | 说明 |
|---|---|
| `provider` | `dashscope / openai / deepseek / moonshot / zhipu / siliconflow / openrouter / xiaomimimo / ollama / custom`。只决定预设默认（base_url 建议值、认证 header、能力初值、embedding protocol） |
| `base_url` | 规范化（去尾斜杠；缺 scheme 拒绝保存）。请求路径由适配器拼：chat/asr/tts `{base_url}/chat/completions`，embedding 按 `protocol`：`openai` → `{base_url}/embeddings`；`dashscope_native` → `{region host}/api/v1/services/embeddings/text-embedding/text-embedding` |
| `api_key` | **只存在后端**。`""`/缺失 = 该用途**未配置**（不回退任何旧源，直接报错） |
| `model` | 任意字符串；`custom_model=true` 或未命中内置表 → `capability_known=false` → 保守默认 |
| `params` | 该用途单次调用的默认业务参数；可被单次调用覆盖；每次调用按能力钳制 |
| `capability_overrides` | 高级：仅覆盖 `ModelCapability` 字段 |
| `protocol` | 仅 embedding 用途：`dashscope_native` / `openai` |
| `updated_at` | 面板保存时写入；仅用于展示与审计 |

### 4.2 解析规则（**无回退链**）

```
resolve(purpose):
  entry = json.purposes[purpose]              # 文件缺失/该用途缺失 → 视为未配置
  base_url = entry.base_url or preset.base_url   # "空" 只允许落在预设默认上，不读环境
  api_key  = entry.api_key                      # 空 → ModelNotConfiguredError（不回退 .env / api_keys.json）
  model    = entry.model                        # 空 → 保存时拒绝
  params   = preset_defaults ⊕ entry.params
  capability = catalog.lookup(entry.provider, model) or UNKNOWN_CAPABILITY
```

**运行期禁止**：读 `Settings.agent_api_key / agent_base_url / agent_*_model / tts_* / mimo_* / embedding_* / resolved_* / _analysis_api_keys`、读 `analysis_engine/api_keys.json`、读 `analysis_engine/config.json` 的模型字段。这些字段在 `config.py` 里**只允许迁移器在首次启动时读**（迁移完成后代码路径无引用；`config.py` 保留字段只为兼容 `.env` 不被 pydantic 拒绝，加 `# legacy: first-start migration only` 注释）。

### 4.3 旧配置迁移（设计稿；当前实现不自动触发）

**当前实现**：启动时不再调用迁移器；缺少 `model_settings.json` 时写入空 Key 默认模板。迁移器 `migrate_legacy_model_settings` 仅由显式导入流程/测试调用（例如 `backend/scripts/import_legacy_data.py`）。以下是原设计的迁移口径（历史）：原设计在 lifespan 中 `if not model_settings_file.exists(): migrate_legacy(...)`。迁移器 `legacy_migrate.py` 读：

| 用途 | 旧来源 → 新字段（等价于现有默认值，行为不变） |
|---|---|
| `director` | `Settings.agent_base_url`、`resolved_agent_api_key`、`agent_director_model`、`agent_director_temperature`、`agent_max_output_tokens`、`agent_llm_timeout_seconds`；`agent_enable_thinking`/`agent_json_mode` → 记为 `capability_overrides` 之外的运行时开关 **不迁移**（改由能力决定） |
| `editor` | 同源，用 `agent_editor_model`/`agent_editor_temperature` |
| `vision` | `config.json visual.dashscope_model`、`visual.model_temperature`、`visual.model_max_retries`、`visual.model_retry_backoff_ms`、`describe_concurrency/segment_concurrency/describe_batch_size/describe_layout/enable_model_frame_compression/model_frame_max_width/model_frame_jpeg_quality/enable_near_duplicate_filter`；key = `api_keys.json dashscope.api_key`；base_url = `Settings.agent_base_url`（DashScope compatible）；max_output_tokens = `config.json aggregation.max_tokens`（8192，与现状一致） |
| `embedding` | `Settings.embedding_provider` → `provider`（`fake` 时写 `provider="fake"`，仅测试路径）；`embedding_base_url`/`embedding_endpoint`、`resolved_embedding_api_key`、`embedding_model`、`embedding_dim`、`embedding_batch_size`、`embedding_region`、`embedding_instruct`、`embedding_dim` |
| `asr` | `config.json speech.model/language/timeout_s/max_retries/concurrency/max_base64_bytes/payload_style`；base_url = `api_keys.json mimo.base_url` → 否则 `https://api.xiaomimimo.com/v1`；key = `api_keys.json mimo.api_key`；**`speech.endpoint` 不迁移、退役**（新旧 base_url 等价：`…/v1` + `/chat/completions` 恰好等于现在写死的 URL） |
| `tts` | `Settings.tts_model/tts_voice/tts_timeout_seconds/tts_max_chars`、`resolved_mimo_base_url`、`resolved_mimo_api_key`；`max_retries=1`（现行为无重试） |

迁移细则：A. `REPLACE_ME` 视为空；B. 写入 `legacy_migrated_at`、`legacy_sources`；C. **不删除、不改写** `api_keys.json` / `config.json` / `.env`（旧代码可回滚；运维可自行清）；D. 迁移只读一次，日志 `logger.info("model settings migrated from legacy sources ...")`，不打印任何 key；E. 若旧值全空（新装环境）→ 仍写出一份 `purposes` 为空的 JSON 并打日志"未配置任何模型，请在设置面板填写"；后续调用即`未配置`报错。

### 4.4 对外数据结构（HTTP）

GET `/api/settings/models`：

```ts
export type ModelPurpose = 'director' | 'editor' | 'vision' | 'embedding' | 'asr' | 'tts'

export interface PurposeModelSettings {
  purpose: ModelPurpose
  label: string                 // 导演 / 剪辑 / 视觉 / 向量 / ASR / TTS
  description: string
  provider: string
  protocol?: 'dashscope_native' | 'openai'   // 仅 embedding
  base_url: string
  model: string
  custom_model: boolean
  api_key_set: boolean
  api_key_masked: string | null     // 'sk-…a1b2'；未配置 null
  params: Record<string, number | string | boolean | null>
  capability: ResolvedCapability
  capability_known: boolean         // false → 保守默认，面板黄色提示
  warnings: string[]
  updated_at: string | null
}
export interface ModelSettingsRead {
  purposes: PurposeModelSettings[]
  storage_path: string
  migrated_at: string | null
}
```

PUT `/api/settings/models`（按用途提交；未提到的用途不动）：

```jsonc
{ "purposes": [
  { "purpose": "vision", "provider": "dashscope", "base_url": "...", "model": "qwen3.8-flash",
    "params": { "temperature": 0, "max_output_tokens": 8192 },
    "api_key": "sk-new",          // 省略 / null = 不改；"" 非法（要清空用 clear_api_key: true）
    "clear_api_key": false,
    "custom_model": false,
    "capability_overrides": null }
] }
```

保存校验（422）：`base_url` 必须 http(s)；`model` 非空；`embedding.params.embedding_dim` 必须 1024；数值范围（`temperature` 0..2、`max_output_tokens` ≥64、`timeout_seconds` ≥5、`max_retries` 0..5）；`provider` 必须在预设表或 `custom`。

POST `/api/settings/models/test`（不落盘，可测试未保存值）：

```jsonc
// 请求
{ "purpose": "asr", "provider": "xiaomimimo", "base_url": "...", "model": "mimo-v2.5-asr",
  "api_key": "sk-temp",            // 省略 → 用已保存的 key
  "params": { "language": "auto" } }
// 响应 200（失败也是 200，ok=false）
{ "ok": true, "kind": "chat|embedding|asr|tts", "elapsed_ms": 842, "echo_model": "...",
  "capability": { ... }, "capability_known": true,
  "clamped": [ { "field": "max_output_tokens", "requested": 99999, "applied": 8192, "reason": "model_max_output" } ],
  "message": "连接成功", "error": null }
```

探测动作：chat 用途发最小请求（`max_output_tokens` ≤16、temperature 0、"回复 OK"）；embedding 1 条短文本并校验返回维度 == 1024（否 → `ok:false` + "维度不符"）；**ASR 发 1 段 0.5s 生成音做真实识别**；**TTS 发 2 字文本做真实合成**（两者会产生少量调用费用，面板在按钮旁注明）。错误归类：`auth / not_found / unsupported_param / timeout / network / dim_mismatch`，各带建议（如"该模型不支持 temperature，已自动忽略"）。

---

## 5. 能力模型与厂商预设

### 5.1 `ModelCapability`（`types.py`）

```python
@dataclass(frozen=True)
class ModelCapability:
    provider: str
    model: str
    known: bool
    context_window_tokens: int
    max_output_tokens: int
    temperature_supported: bool
    temperature_min: float
    temperature_max: float
    top_p_supported: bool
    max_tokens_field: Literal["max_tokens", "max_completion_tokens"]
    json_modes: tuple[Literal["json_schema", "json_object"], ...]   # 空 = 不支持
    tool_calling: bool
    thinking_switch: str | None            # "enable_thinking" | "reasoning_effort" | None
    vision_input: tuple[Literal["data_uri", "http_url"], ...]        # 无 "dashscope_sdk"
    max_images_per_request: int
    image_max_edge_px: int
    image_max_bytes: int
    embedding_dim: int | None
    embedding_dimensions_param: bool
    embedding_text_type: bool
    embedding_style: Literal["openai", "dashscope_native"]
    embedding_max_batch: int
    embedding_max_input_tokens: int
    auth_header: Literal["bearer", "api-key"]
    asr_payload_styles: tuple[str, ...]     # ("data_uri", "raw_base64")
    tts_audio_style: str | None
```

### 5.2 厂商预设（`catalog.py` `PROVIDERS`，初版取值，联调校正）

| preset | 默认 base_url | 认证 | max_tokens 字段 | 温度 | JSON | tools | 视觉输入 | embedding |
|---|---|---|---|---|---|---|---|---|
| `dashscope` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | Bearer | `max_tokens` | 0–2（`qwen3.8` 有 thinking → `enable_thinking:false`） | `json_object`、`json_schema` 视模型（400 降级） | 有 | `data_uri` | `dashscope_native`（`text_type`，batch ≤10） |
| `openai` | `https://api.openai.com/v1` | Bearer | 普通 `max_tokens`；o 系/gpt-5 系 → `max_completion_tokens` 且不支持 temperature | 普通 0–2 | `json_schema`+`json_object` | 有 | `data_uri`,`http_url` | `openai`（`dimensions` 可调） |
| `deepseek` | `https://api.deepseek.com/v1` | Bearer | `max_tokens` | 0–2 | `json_object` | 有 | — | — |
| `moonshot` | `https://api.moonshot.cn/v1` | Bearer | `max_tokens` | 0–1 | `json_object` | 有 | `data_uri` | — |
| `zhipu` | `https://open.bigmodel.cn/api/paas/v4` | Bearer | `max_tokens` | 0.01–1 | `json_object` | 有 | `data_uri` | `openai` |
| `siliconflow` | `https://api.siliconflow.cn/v1` | Bearer | `max_tokens` | 0–2 | `json_object` | 有 | `data_uri` | `openai` |
| `openrouter` | `https://openrouter.ai/api/v1` | Bearer | `max_tokens` | 透传（0–2） | 透传 | 有 | `data_uri`,`http_url` | `openai` |
| `xiaomimimo` | `https://api.xiaomimimo.com/v1` | `api-key`（ASR 401/403 回退 Bearer，保现有行为） | — | — | — | — | — | — |
| `ollama` | `http://127.0.0.1:11434/v1` | Bearer 可空 | `max_tokens` | 0–2 | `json_object`（部分） | 视模型 | `data_uri` | `openai` |
| `custom` | 用户填 | Bearer（可切 `api-key`） | `max_tokens` | 保守默认 | `json_object` | False | `data_uri` | `openai` |

内置模型表（`(provider, 正则)` 匹配，初版）：`qwen3.8-flash`（context 131072、max_output 8192、温度 0–2、json 双模式、视觉 `data_uri`、thinking `enable_thinking`）；`qwen3.7-text-embedding-flash`（dim 1024、`text_type`、batch ≤10）；`mimo-v2.5-asr`、`mimo-v2.5-tts`。**未知模型 → `UNKNOWN_CAPABILITY`**：context 32768、max_output 4096、温度 0–1 支持、top_p 支持、`max_tokens`、json 仅 `json_object`（先试后降）、tools 不支持、无 thinking、视觉仅 `data_uri`、每请求 ≤4 张、图片最长边 1280 / ≤4MB、embedding 风格 `openai`（dim 由用户提供并校验）、认证 Bearer、`known=False`（面板黄条 + 允许 `capability_overrides`）。

**运行时降级记忆**：进程内按 `(base_url, model)` 记录"已确认不支持 json_schema / json_object / enable_thinking / temperature"，后续跳过（即现有 `llm.py:143-147`、`embedding_service.py:127-130`、`asr.py:104-119` 行为统一到一处），保存设置后清空。

---

## 6. 参数钳制规则（`clamp.py`，纯函数）

| 参数 | 规则 | 超限表现 |
|---|---|---|
| `max_output_tokens` | `min(requested, cap.max_output_tokens)`，再 `min(…, context − est_input − 256)`，下限 64 | 钳制 + `ClampRecord`（不报错）；预算 <64 → `ModelContextOverflowError`（带可用预算） |
| `max_tokens` 字段名 | 按 `cap.max_tokens_field` 写 `max_tokens` 或 `max_completion_tokens` | 自动 |
| `temperature` | `cap.temperature_supported=False` → **移除字段**并记录；否则 `clamp(t, min, max)` | 钳制/移除 |
| `top_p` | 仅显式传入且 `top_p_supported` 才发 | 否则丢弃 |
| JSON 模式 | 候选 = `[json_schema, json_object] ∩ cap.json_modes`；400/422 → 降一级重试并记忆 | 降级 |
| 工具调用 | 业务传 `tools` 而 `cap.tool_calling=False` → `ModelCapabilityError`（目前无人使用） | 显式能力错误 |
| 图片 | **一律 base64 data URI**（`data:image/jpeg;base64,…`，读本地文件→编码；`http(s)` URL 视 `cap.vision_input` 直传或先下载再编码）；超 `image_max_edge_px` 等比缩小，超 `image_max_bytes` 重编码降质；超 `max_images_per_request` 自动拆批（沿用现有批量/拼图分桶） | 自动缩放/拆批 |
| 上下文长度 | 暴露 `cap.input_char_budget() = floor(context*0.8) * char_per_token`；`loops._trim` / aggregation `single_max_chars` 取 `min(配置, 预算)` | 调用方按预算裁剪 |
| embedding 维度 | `embedding_dimensions_param` 才传 `dimensions`；返回维度 ≠ 1024 → `EmbeddingDimMismatchError`（**不自动钳**） | 唯一例外：明确报错 + 迁移提示；面板锁死 1024 |
| embedding 批量 | `batch_size = min(配置, cap.embedding_max_batch)`；单条超 `embedding_max_input_tokens` 截断并标 `truncated` | 钳制 |
| 超时 | connect 固定 10s；read = 用途 `timeout_seconds`（迁移默认值保持现状：agent 120、vision/agg 120、asr 120、tts 120、embedding 60） | 归类 `timeout` |
| 重试 | 可重试：408/409/425/429/5xx、超时、连接错误；不可重试：400/401/403/404。退避 `base * 2^n` ±20% 抖动；遵守 `Retry-After`（≤30s）。默认次数保持现状：agent 2 次尝试、vision 3、aggregation 2、asr 3、embedding 3、tts 1 | 耗尽 → `ModelUpstreamError` |
| 请求体大小 | ASR 沿用 `max_base64_bytes=9500000`，超了抛可读错误 | — |

所有钳制通过 `CallMeta.clamped: list[ClampRecord]`（`field/requested/applied/reason`）返回并写日志 → "不报错但看得见"。

---

## 7. 调用层接口

### 7.1 Python（业务只声明用途 + 参数）

```python
from model_gateway import get_gateway, Purpose

gw = get_gateway()

r = gw.chat(purpose=Purpose.DIRECTOR,
            messages=[{"role": "system", "content": "..."}, {"role": "user", "content": "..."}],
            temperature=0.7, max_output_tokens=4096,
            response_format="json_schema", schema=decision_response_format())
# → ChatResult(content, model, tokens_in, tokens_out, finish_reason, clamped, raw)

r = gw.chat(purpose=Purpose.VISION, messages=[...], images=[Path("frames_model/x.jpg")],
            max_output_tokens=1024)          # 层内编码 data URI；也可传 bytes / http url

e = gw.embed(purpose=Purpose.EMBEDDING, texts=["..."], text_type="document")
# → EmbedResult(vectors, model, dim, usage, truncated)

t = gw.transcribe(purpose=Purpose.ASR, audio=wav_bytes, mime="audio/wav", language="auto")  # → str
b = gw.synthesize(purpose=Purpose.TTS, text="你好", voice="冰糖", style="轻快")               # → wav bytes
cap = gw.capabilities(Purpose.VISION); info = gw.describe(Purpose.TTS)
probe = gw.test_connection(purpose=Purpose.VISION, draft={...})                              # ProbeResult
```

既有签名保留为薄壳（少改测试）：`LLMClient.chat(model, messages, temperature, max_tokens, timeout, response_format)`（`build_llm_client(settings, purpose=DIRECTOR|EDITOR)` 绑定用途，`model` 参数忽略、以 store 为准）；`DashScopeClient.call_text/call_vision/call_messages` → `gw.chat(purpose=VISION)`（`call_vision(image_uri)` 把 URI 转 `Path` 交给网关编码）；`EmbeddingProvider.embed(texts, text_type)` → `gw.embed`；`MimoASRClient` 保留类名 → `gw.transcribe`；`TTSService._request_wav` 保留名 → `gw.synthesize`。

### 7.2 错误类型（`model_gateway/errors.py`）

| 类型 | code | 触发 | 业务映射 |
|---|---|---|---|
| `ModelNotConfiguredError` | `MODEL_NOT_CONFIGURED` | 该用途缺 base_url 或 key（含清空后） | Agent→`AgentConfigError`(503)；TTS→`TTSNotConfiguredError`(503)；embedding→`EmbeddingError`；ASR→**硬失败** |
| `ModelAuthError` | `MODEL_AUTH_FAILED` | 401/403 | 502「API Key 无效或已过期」 |
| `ModelUpstreamError` | `MODEL_UPSTREAM` | 其他非 2xx / 重试耗尽 | 502 |
| `ModelTimeoutError` | `MODEL_TIMEOUT` | 超时 | 504 |
| `ModelCapabilityError` | `MODEL_UNSUPPORTED` | 声明不支持的能力 | 400/502 |
| `ModelContextOverflowError` | `MODEL_CONTEXT_OVERFLOW` | 输入预算耗尽 | 422 |
| `EmbeddingDimMismatchError` | `EMBEDDING_DIM_MISMATCH` | 返回维度 ≠ 1024 | 409 + 迁移提示 |

### 7.3 HTTP API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/settings/models` | §4.4 的 `ModelSettingsRead`（永不含明文 Key） |
| PUT | `/api/settings/models` | 保存并校验，返回同 GET |
| POST | `/api/settings/models/test` | 测试连接（不落盘；ASR/TTS 真实小请求） |
| GET | `/api/settings/models/catalog` | 预设列表 + 已知模型名 + 保守默认说明（面板下拉与提示用） |

实现：`backend/app/api/routes/model_settings.py`（`APIRouter(prefix="/settings/models", tags=["settings"])`）+ `app/schemas/model_settings.py` + `app/api/deps.py` 的 `get_model_gateway()`（**不 lru_cache**，gateway 每次实时读 store）；`main.py` 加 import + include_router + `ModelGatewayError` 全局 handler；lifespan 首启迁移 + `GET` 用的 catalog。

---

## 8. 错误与「未配置 Key」行为

| 位置 | 现在 | v2 改为 |
|---|---|---|
| agent 主循环 / `_ensure_llm_ready` | `AgentConfigError("未配置 agent_api_key，且 analysis_engine/api_keys.json 中没有 dashscope.api_key")` | 同类型 503，文案 `"未配置「导演」模型的 API Key：请在「设置 → 模型服务」填写"`（落 `ModelNotConfiguredError` 后映射） |
| TTS | `TTSNotConfiguredError` 503 | 同类型同状态，文案带面板入口 |
| embedding | `EmbeddingError("缺少 Embedding API key")` | 同类型，文案带用途与入口 |
| **ASR** | 软降级 `status="unavailable"` + `asr_key_missing` | **硬失败**：`ModelNotConfiguredError` 冒泡 → 该 run 失败（`main.py` 退出码 1）；`SpeechResult` 不再出现 `unavailable` 静默态 |
| **聚合** | `_fallback_result(code="aggregation_failed")` 无状态标记 | **显式失败**：保留 fallback 产物（下游不崩），但契约补 `AggregationResult.status: str = "ok"`（`contracts.py:220-226`，失败时置 `"failed"`）+ `AnalysisResult.status = "partial"` + `warnings += {code:"aggregation_failed", dimension:"aggregation", message, count:1}`；`overall.source="fallback"`（已有）；`logger.warning`；`analysis_detail.json` 与前端 warnings 可见（前端 `ProjectDetailView` 的 `visibleWarnings` 若按 code 过滤需放行 `aggregation_failed`）。**未配置 Key 不走 fallback，直接硬失败** |
| turn planner | 异常 → warning + 关键词路由 | 保持（路由降级非 Key 缺失；Key 缺失在 `_ensure_llm_ready` 已拦） |
| 视觉 | `RuntimeError("api_keys.json 中缺少 dashscope.api_key…")` | `ModelNotConfiguredError`，文案带用途与入口 |

统一文案：`未配置「{用途标签}」模型的 API Key：请在「设置 → 模型服务」填写`。Key 永不出现在日志/错误（transport 层统一 `replace(key, "[redacted]")`，沿用 `asr.py:88`）。

---

## 9. 要迁移的现有调用点清单

| # | 文件:行 | 现状 | 迁移目标 | 阶段 |
|---|---|---|---|---|
| 1 | `app/agent/llm.py:24-189` | 自拼 httpx 请求/降级/重试 | 薄壳 `LLMClient` 委托 `gateway.chat(purpose=绑定用途)`；删手拼代码、删 `_shared_client` 逻辑（共享 client 移入 transport） | 2-A |
| 2 | `app/agent/loops.py:193,448,910-941` | 传 model/temperature/max_tokens/timeout；`_trim` 用 `agent_max_input_chars` | 业务参数不变；`max_input_chars` 取 `capabilities(...).input_char_budget()`（`Settings.agent_max_input_chars` 退役） | 2-A |
| 3 | `app/agent/orchestrator.py:163,925-928,999-1002,2444-2463,2926-2940` | 从 Settings 读模型/温度；`build_llm_client` | `build_llm_client(settings, purpose=DIRECTOR/EDITOR)`；planner 用 `DIRECTOR`（`agent_turn_planner_model` 退役）；`_ensure_llm_ready` 用统一异常 | 2-A |
| 4 | `app/agent/turn_planner.py:95-122` | `llm.chat(...)` | 签名不变 | 2-A |
| 5 | `app/services/tts_service.py:62-185` | 自拼 httpx、`api-key`、`audio`、无重试 | `gateway.synthesize(purpose=TTS, …)`；保留 `TTSNotConfiguredError/TTSValidationError/_wav_duration_ms/MediaFile`；`_request_wav` 留作委托 | 2-B |
| 6 | `app/services/embedding_service.py:81-212,328-369` | 自拼 httpx（DashScope 原生）、重试、text_type 回退、dim 校验 | `gateway.embed(purpose=EMBEDDING)`；保留 `EmbeddingService` 缓存/批/维度校验与 `FakeEmbeddingProvider`；`DashScopeEmbeddingProvider` 留名作薄壳 | 2-B |
| 7 | `app/services/analysis_engine.py:58-77`、`app/services/timeline_subtitles.py:107-112` | 启动引擎命令行 | 追加 `--model-settings <store path>`（+ `--gateway-root`） | 2-B |
| 8 | `app/core/config.py:94-174,234-284` | 旧字段 + json 读取 property | 新增 `model_settings_file`；旧字段保留但**仅迁移器读**（加 legacy 注释）；`_analysis_api_keys` / `resolved_*` / `agent_chat_endpoint` / `embedding_endpoint` 退役（删除运行期引用） | 主 agent（阶段 1） |
| 9 | `app/api/deps.py:74-95,130` | lru_cache 持有旧 Settings | 新增 `get_model_gateway`（无缓存）；加 `invalidate_model_clients()` | 主 agent |
| 10 | `app/main.py:13-28,48,56-88,221-234` | 无 settings 路由、无迁移 | 注册路由、全局异常 handler、lifespan 首启迁移 | 主 agent |
| 11 | `app/agent/editor_tools.py:1692-1730` | 捕获 TTS 异常 | 不变（类型不变） | 2-B 复核 |
| 12 | `analysis_engine/storyforge/llm.py:42-162` | SDK `MultiModalConversation` | `DashScopeClient` 降为薄壳委托 `gateway.chat(purpose=VISION)`；**不再 import dashscope**；`load_json_value/load_json_object` 留业务侧 | 2-C |
| 13 | `analysis_engine/storyforge/visual.py:1171-1448,1526-1591` | `_vision_client` 造 SDK client；`call_vision(file:// uri)` | 只改 `_vision_client`（返回 gateway client）与图片传参（传 `Path`/bytes，由网关编码 data URI）；调用点签名不变；批量/拼图上限与拆批沿用 | 2-C |
| 14 | `analysis_engine/storyforge/aggregation.py:261-279,665-717,789-797` | `DashScopeClient(...)`；失败静默 fallback | 走 gateway（用途 `vision`）；**失败显式标记**（§8 R4）；缺 key 硬失败 | 2-C |
| 15 | `analysis_engine/storyforge/asr.py:29-128,281-380` | `MimoASRClient` 自拼 requests；缺 key 软降级；endpoint 来自 config | `gateway.transcribe(purpose=ASR)`；`MimoASRClient` 留名；缺 key 硬失败；URL 由 `base_url` 推导（**`speech.endpoint` 退役**） | 2-C |
| 16 | `analysis_engine/main.py:35,76`、`storyforge/config.py:116-131,243-244,288-292` | 只读 `config.json`/`api_keys.json` | 加 `--model-settings`；`SpeechConfig.endpoint` 字段与校验删除；模型字段交给网关，`load_config` 只保留非模型项（`config.json` 对应键删除/标废弃）；`api_keys.json` 运行期不读 | 2-C |
| 17 | `analysis_engine/requirements.txt:9`、`requirements-lock.txt:19`、`tests/test_core.py:60-85`、`tests/test_asr.py`、`test_aggregation.py` | 依赖 SDK；测试 `ApiKeys` | **删除 `dashscope` 依赖**；测试改 fake gateway/client；`test_core.py` 的 `ApiKeys` 用例移到 `test_model_gateway_store.py`（迁移器） | 2-C + 阶段 3 |
| 18 | 前端：`router/index.ts`、`AppSidebar.vue:9-15`、新增 `api/modelSettings.ts`、`stores/modelSettings.ts`、`types/modelSettings.ts`、`views/SettingsView.vue` | 无设置入口 | 新增 `/settings`（`meta:{title:'设置',sidebar:true}`）+ 侧栏项 + 6 卡页面 | 2-D |
| 19 | `analysis_engine/config_panel.html`、`config.json`、`api_keys.example.json` | 旧配置面板 | 保留，面板标题加"（旧·仅本地配置）"；`api_keys.json` 留盘不删 | 阶段 3 |

**不碰**：`asset_library/*`、`rendering/*`、`editing/*`、`storyforge/audio.py`（本地 CED/VAD）、`doctor.py`（只改文案：提示"key 已迁移到 model_settings.json"，不读 key 值）。

---

## 10. 前端设置面板

- 路由 `/settings` + 侧栏「设置」；`views/SettingsView.vue` 用 Element Plus（`el-form/el-input/el-select/el-button/el-alert/el-tag/el-collapse`），原生 CSS + 现有变量（`--paper-*`、`--ink-*`、`--thread-600`），BEM `settings-purpose__*`。
- 6 张卡片（导演/剪辑/视觉/向量/ASR/TTS）：标题+用途说明；厂商预设 `el-select`（切换自动填 `base_url`/协议/能力提示）；`base_url` 输入；模型 `el-select` + 「自定义模型」开关（手填后显示黄色 `el-alert`「模型能力未知，已使用保守默认（上下文 32K / 最大输出 4K / 温度 0–1 / 仅 JSON object）」）；API Key `el-input type=password`（**已配置只显示 `sk-…a1b2` + 不显示明文**，留空=不改，提供「清除」按钮下发 `clear_api_key:true`）；高级参数 `el-collapse`（temperature / max_output_tokens / timeout_seconds / max_retries，标注该模型的钳制后区间与上限）；「测试连接」按钮（显示耗时、回显模型、`clamped` 列表、错误归类；ASR/TTS 按钮旁注明"会发出一次真实小请求，产生少量费用"）；「保存」按钮。
- 向量卡片：协议选择（DashScope 原生 / OpenAI 兼容）、`embedding_dim` **只读锁定 1024**，标注"固定，改维度需迁移数据库"；保存前警告"更换 embedding 模型后需重新索引"。
- ASR/TTS 卡片：无 endpoint 输入框；提示"请求地址由 base_url 推导（`{base_url}/chat/completions`）"。
- 视觉卡片：提示图片一律 base64 data URI，`model_frame_max_width`/`model_frame_jpeg_quality` 影响上传体积。
- Key 永不进 `localStorage` / `sessionStorage` / Pinia 持久化（草稿 key 只在组件内存 ref）。
- `test_connection` 请求单独 `timeout: 120_000`（apiClient 默认 30s 不够）。
- 状态：`stores/modelSettings.ts` setup store（`purposes`、`loading`、`saving`、`testing`、`errors`）；`api/modelSettings.ts` 四个函数；`types/modelSettings.ts` 无明文 key 字段。

---

## 11. 测试计划

**后端新增**：`tests/test_model_gateway_catalog.py`（预设/未知模型保守默认/内置表）；`test_model_gateway_clamp.py`（max_tokens 上限与上下文与下限、`max_completion_tokens` 切换、温度移除与区间钳制、JSON 选级、图片缩放/拆批、embedding batch/dim、`ClampRecord`）；`test_model_gateway_adapters.py`（`httpx.MockTransport`：chat Bearer/api-key、response_format 降级、enable_thinking、**图片请求体断言 data URI**、embeddings 双协议与 text_type 回退、asr payload_style 回退与 Retry-After、tts audio 解析；断言超限只钳制不报错）；`test_model_gateway_store.py`（原子写、mtime 热加载、脱敏、**首启迁移**（从 Settings+api_keys+config.json）、幂等、迁移后不读旧源——删除/损坏 `api_keys.json` 仍正常、清空 key → `ModelNotConfiguredError`）；`test_model_settings_api.py`（GET 无明文、PUT 不改 key、`clear_api_key`、422 校验（含 dim≠1024）、test 端点 mock 上游、catalog）。

**更新既有**：`tests/test_editing_tts.py`（fake 注入点；缺 key 文案/语义不变）、`test_embedding_service.py`（尽量不改，`FakeEmbeddingProvider` 保留）、`test_agent_*`（fake LLM 不变）、`tests/conftest.py`（`api_client` 的 `tts_service` fake 改为注入临时 `model_settings.json` 或 fake transport）、`analysis_engine/tests/test_asr.py`（缺 key 改断言抛错；endpoint 改由 base_url 推导）、`test_aggregation.py`（失败改断言 `status=="failed"` + warning）、`test_core.py`（`ApiKeys` 用例迁移）、`test_visual_changes.py`（patch 目标改 gateway，或保留 `_vision_client` 名）。

**前端新增**：`src/utils/__tests__/modelSettingsMask.test.ts`（脱敏/校验/1024 锁）、`src/views/__tests__/settingsView.test.ts`（SSR 6 卡片、能力未知提示、不渲染明文 key）。

**验收命令**：`cd backend && .venv/Scripts/python.exe -m pytest -q`；`cd backend/analysis_engine && .venv/Scripts/python.exe -m pytest tests -q`；`cd frontend && npm test && npm run type-check`；`python analysis_engine/main.py --check-env`；1 段 10s 样本真实分析冒烟（视觉 data URI 成功、ASR/TTS 用新 key、聚合无静默 fallback、`clamped` 列表可见）。

**行为不变自检**：迁移后首次调用参数与旧默认逐项对照（agent temp 0.7/0.2、max_output 4096、timeout 120；vision temp 0、max_output 8192、batch 4、压缩 960/q4；asr payload_style data_uri / language auto / retries 3 / timeout 120；tts voice mimo_default；embedding dim 1024 / batch 16 / native protocol）。

---

## 12. 分阶段实施与子 agent 分工（同一文件只归一个 writer）

| 阶段 | 负责 | 范围 | 验收 |
|---|---|---|---|
| 0 盘点（已完成） | explore ×2 并行 | 全仓扫描 | 调用点清单 |
| 1 核心层 | **主 agent** | 新建 `backend/model_gateway/**`（含 `legacy_migrate.py`）；`app/core/config.py`（`model_settings_file` + legacy 注释）；`app/api/routes/model_settings.py`、`app/schemas/model_settings.py`、`main.py`（含 lifespan 迁移）、`deps.py`（`get_model_gateway`）；`.gitignore` 加 `storage/model_settings.json`；新增网关/钳制/存储/迁移/API 测试 | 新测试全绿；既有测试仍绿；`pytest -q` 全量（改完前不带迁移） |
| 2-A 迁移（LLM） | worker A | `app/agent/llm.py`、`orchestrator.py`、`loops.py`、`turn_planner.py` + 相关测试 | `pytest tests/test_agent_*.py` 全绿 |
| 2-B 迁移（TTS/向量/引擎启动） | worker B | `app/services/tts_service.py`、`embedding_service.py`、`analysis_engine.py`、`timeline_subtitles.py` + 测试 + `conftest.py` 注入 | tts/embedding/analysis_engine(桥) 测试全绿 |
| 2-C 迁移（analysis_engine） | worker C | `analysis_engine/storyforge/{llm,visual,aggregation,asr,config}.py`、`main.py`、`config.json`（删 `speech.endpoint` 等）、引擎测试、`requirements*.txt` 删 dashscope | `analysis_engine/tests` 全绿；无 `import dashscope` 残留 |
| 2-D 前端 | worker D | `frontend/src/{api,stores,types,views,router,components/AppSidebar.vue}` 新增/小改 | `npm test` + `npm run type-check` 绿 |
| 3 集成 | **主 agent** | 全量 pytest（backend + engine）+ 前端；grep 查残留（`api_keys.json` / `dashscope` / `MultiModalConversation` 应只剩迁移器/文档/示例）；冒烟；`config_panel.html` 标注旧；文档 | 全量绿 + 集成报告（改动文件/测试结果/冒烟数据） |

2-A / 2-B / 2-C / 2-D 文件集合两两不相交；`config.py`、`main.py`、`deps.py`、`.gitignore`、`model_gateway/**` 只由主 agent 在阶段 1 改。每阶段结束汇报改动文件 + 测试结果。

**已知风险（需在阶段 3 冒烟确认）**：`qwen3.8-flash` 原走 `MultiModalConversation`，改走 compatible-mode `/chat/completions` + data URI 后是否等价（旧注释称 `Generation` 对它报 `url error`，compatible-mode 是另一套路径）；若联调不通过，只在 `catalog.py` 调整该模型的预设字段（例如换 `qwen3.8-vl` 或改 `vision_input`），不改调用层结构。另：图片 base64 使请求体 +33%，拼图当前 JPEG quality 92（`visual.py:1014`）体积偏大——**保持默认值不变**（行为不变），仅在面板提示，必要时用户调 `model_frame_jpeg_quality`。

---

## 13. 已确认项（v2 定稿，不再询问）

1. **共享包**：`backend/model_gateway/` 纯标准库，FastAPI 与 analysis_engine 共用一份；引擎 venv 注入 `RequestsTransport`，FastAPI 注入共享 `httpx.Client`。
2. **汇总归属**：「跨模态汇总」跟随「视觉」用途，**不单列第 7 个用途**。
3. **ASR 缺 Key**：**硬报错**（run 失败），不再 `status="unavailable"` 静默。
4. **配置文件**：`storage/model_settings.json`，`.gitignore` 新增一行忽略。
5. **清除 Key**：视为**未配置 → 直接报错**（不回退 `.env`/`api_keys.json`）。
6. **测试连接**：**ASR / TTS 发真实小请求**（保留短音频/短文本），面板注明会产生少量费用；其余用途同样发最小真实请求。
7. **未知模型保守默认**：接受（上下文 32768 / 最大输出 4096 / 温度 0–1 / JSON 仅 json_object / 无 tools / 图片 data_uri 最长边 1280、≤4MB、每请求 ≤4 张 / embedding 风格 openai / Bearer），面板 `capability_known=false` 黄色提示。
8. **embedding 维度**：**不自动钳制**，返回维度不符只报错（409 `EmbeddingDimMismatchError`）+ 迁移提示；面板与保存校验**锁死 1024**。
9. **旧 `config_panel.html`**：保留，标题标注"旧·仅本地配置"。

**另按 4 条修正落定**：单一配置源（§4.2 无回退链、§4.3 一次迁移）；视觉一律 data URI 且迁移后删除 `dashscope` 依赖（§3.1、§6、§9 #12/#17）；ASR endpoint 由 `base_url` 推导、`speech.endpoint` 退役（§4.3、§9 #15/#16）；聚合失败显式 `status="failed"` + warning（§8）。


---

## 14. 阶段 1 实施记录（已完成）

**新增文件**

| 文件 | 说明 |
|---|---|
| `backend/model_gateway/__init__.py` | 对外导出（Gateway / Purpose / 错误 / store / resolve / catalog） |
| `backend/model_gateway/errors.py` | 8 个错误类型（含 `ModelNotConfiguredError` / `EmbeddingDimMismatchError`） |
| `backend/model_gateway/purposes.py` | 6 个用途枚举、标签、说明、请求形态 |
| `backend/model_gateway/types.py` | `ModelCapability` / `ClampRecord` / `ResolvedEndpoint` / `ChatResult` / `EmbedResult` / `ProbeResult` / `mask_key` |
| `backend/model_gateway/catalog.py` | 10 个厂商预设 + 内置模型能力表（qwen3.8 / qwen3.7-embedding / mim o / o-series / gpt-4o / deepseek）+ 未知模型保守默认 + `capability_overrides` |
| `backend/model_gateway/clamp.py` | 纯函数钳制（max_output / 上下文 / temperature / top_p / JSON 模式 / 图片批量 / embedding batch / 维度预算） |
| `backend/model_gateway/settings_store.py` | `RLock` + 临时文件 + `os.replace` 原子写，mtime 热加载，`normalize_base_url` |
| `backend/model_gateway/legacy_migrate.py` | 一次性迁移（`.env` + `api_keys.json` + `config.json` → JSON），幂等 |
| `backend/model_gateway/resolve.py` | 只读 JSON + catalog 的解析（无回退链）、descriptions、保存校验 |
| `backend/model_gateway/transport.py` | `StdlibTransport` / `HttpxTransport`（复用共享 client）/ `RequestsTransport`（引擎 venv）/ `MockTransport`（测试） |
| `backend/model_gateway/imaging.py` | 本地图 → base64 data URI（Pillow 优先、OpenCV 兜底）、`build_content` 交错文本/图片 |
| `backend/model_gateway/vision_messages.py` | `vision_messages(...)`：带标签的多图 content 构造（给 2-C 用） |
| `backend/model_gateway/adapters/chat_openai.py` | OpenAI 兼容 /chat/completions（唯一 chat 通道） |
| `backend/model_gateway/adapters/embeddings.py` | OpenAI `/embeddings` + DashScope 原生两种协议 |
| `backend/model_gateway/adapters/asr_mimo.py` / `tts_mimo.py` | MiMo ASR（input_audio）/ TTS（audio 字段） |
| `backend/model_gateway/gateway.py` | `Gateway`（chat / vision / embed / transcribe / synthesize / capabilities / describe / test_connection）、重试/退避/降级记忆 |
| `backend/model_gateway/bootstrap.py` | 引擎侧装配：`bootstrap_gateway(path)` 绑定 store + `RequestsTransport`（2-C 的 `main.py` 用它） |
| `backend/app/api/routes/model_settings.py` | GET / PUT / POST test / GET catalog（`/api/settings/models`） |
| `backend/app/schemas/model_settings.py` | 请求/响应模型（`clear_api_key`、`api_key` 不接受空串） |
| `backend/app/core/model_gateway_runtime.py` | FastAPI 侧装配：共享 httpx client、store 绑定、首启迁移、缓存失效 |
| `backend/tests/test_model_gateway_{catalog_clamp,adapters,store}.py`、`test_model_settings_api.py` | 40 个新测试 |

**修改文件**

| 文件 | 改动 |
|---|---|
| `backend/app/core/config.py` | 新增 `model_settings_file`（默认 `PROJECT_ROOT/storage/model_settings.json`）+ 解析 validator |
| `backend/app/api/deps.py` | 新增 `get_model_settings_store()`、`get_model_gateway()`（不缓存） |
| `backend/app/main.py` | import/注册 `model_settings` 路由、`ModelGatewayError` 全局 handler、lifespan 首启迁移 |
| `backend/tests/conftest.py` | `MODEL_SETTINGS_FILE` 指向 tmp（测试不碰真实文件） |
| `.gitignore` | 新增 `storage/model_settings.json` |

**测试结果**

- `pytest tests/test_model_gateway_*.py tests/test_model_settings_api.py -q` → **40 passed**
- `pytest tests -q` → **484 passed, 1 skipped**（改动前基线一致；无回归）
- `analysis_engine/tests` 未在本阶段跑（bucket 依赖 cv2，属 2-C 范围）

**阶段 1 闸门：真实视觉请求验证（已通过）**

用 `analysis_engine/outputs/gqq视频3/frames_model/scene_0001_00000000.jpg`（46,619 字节）经新网关（`Gateway.vision`，compatible-mode + base64 data URI，key 由迁移器从旧 `api_keys.json` 读入临时文件）真实调用 `qwen3.8-flash`：

- 单图：**OK** 1631 ms，tokens 563→45，`finish=stop`，`clamped=[]`，返回中文画面描述（"连绵山峦…右侧山谷可见一条蜿蜒的道路"）。
- 批量 4 图（镜像 `_describe_frames_separate` 的带标签多图）：**OK** 2594 ms，tokens 2081→103。
- 纯文本 + `response_format=json_object`（镜像 `aggregation._call_json`）：**OK** 640 ms，`json.loads` 可解析。

结论：**compatible-mode + data URI 与旧 SDK 的 `MultiModalConversation` 等价可用**，`catalog.py` 预设无需调整；放行 2-A / 2-B / 2-C / 2-D 并行迁移。

**遗留**：`analysis_engine/requirements*.txt` 的 `dashscope` 依赖尚未删（2-C 做）；`storage/model_settings.json` 尚未生成（首启或面板保存时创建）；旧字段（`Settings.agent_*_key` 等）尚未退役（2-A/2-B/2-C 接入后由主 agent 阶段 3 清理）；`app/agent/llm.py` 等 19 处调用点尚未迁移。

---

## 15. 阶段 2 与阶段 3 实施记录（已完成）

### 15.1 阶段 2 迁移汇总

| 分路 | worker | 改动范围 | 测试 |
|---|---|---|---|
| 2-A | agent LLM | `app/agent/llm.py` 重写为 gateway 薄壳（`GatewayLLMClient` / `build_llm_client(settings, purpose)` / `describe_agent_llm` / `ensure_agent_llm_ready`）；`orchestrator.py` 用 gateway 解析 model/temperature/max_tokens/timeout/max_input_chars，planner 用 director 用途；新增 `tests/test_agent_gateway_llm.py`（8 例）；改 `test_agent_orchestrator.py`、`test_agent_store_protocol.py` | `test_agent_*.py` 115 passed |
| 2-B | TTS / 向量 / 引擎启动 | `tts_service.py` → `gateway.synthesize`（保留 `_request_wav` 签名）；`embedding_service.py` → `gateway.embed`（保留 `DashScopeEmbeddingProvider` / `FakeEmbeddingProvider`）；`analysis_engine.py` / `timeline_subtitles.py` 子进程加 `--model-settings` + `--gateway-root`；新增 `test_tts_gateway.py`、`test_embedding_gateway.py`（各 7 例）；改 `test_analysis_engine.py` | 定向 25 passed |
| 2-C | analysis_engine | `storyforge/llm.py` 去 dashscope SDK 改 gateway 薄壳；`visual.py` 图片改 `vision_messages`/Path（不再 file://）；`aggregation.py` + `contracts.py` 聚合失败 status="failed" + warning、缺 key 硬失败；`asr.py` 走 gateway、缺 key 硬失败；`config.py` 删 `speech.endpoint`、模型字段标 deprecated、运行期不读 `api_keys.json`；`pipeline.py` 前置 `ensure_models_configured` 且 aggregation.status=="failed" → partial；`main.py` 新参数 + bootstrap；`doctor.py` 改查 `model_settings.json`；`requirements*.txt` 删 dashscope；`config.json` 删 `speech.endpoint`；`config_panel.html` 标旧；新增 `tests/test_engine_gateway.py`（13 例）；改 `test_asr.py`、`test_aggregation.py` | 引擎 5 failed（环境缺 onnxruntime/cv2）/ 144 passed / 14 skipped（基线 6 failed/128 passed） |
| 2-D | 前端 | `types/modelSettings.ts`、`api/modelSettings.ts`、`stores/modelSettings.ts`、`utils/modelSettings.ts`、`views/SettingsView.vue`（6 卡）；`router/index.ts` 加 `/settings`；`AppSidebar.vue` 加「设置」；新增 32 条纯函数测试 + SSR 测试 | `npm test` 150 passed；`type-check` 通过 |

### 15.2 阶段 3 集成（主 agent）

- `backend/analysis_engine/storyforge/audio.py`：ASR 分支 except 中 `is_model_not_configured(error)` 重新抛出（不把缺 Key 藏成 asr_failed partial）。
- `backend/analysis_engine/storyforge/indexing.py`：analysis_detail.json 的 meta.models 改用 `resolved_model("vision"/"asr")`，meta.settings.asr_language 用 gateway params。
- `backend/app/core/config.py`：旧模型字段 / properties 全加 LEGACY 注释（仅首启迁移读取）。
- `backend/.env.example`：模型配置段落标注 LEGACY（首启迁移一次）。
- 残留 grep：backend 下无 `import dashscope` / `MultiModalConversation` / `speech.endpoint` / `.as_uri()`（只剩 README / HANDOFF 文案）；`api_keys.json` 只剩 `model_gateway/legacy_migrate.py`、`config.py` 迁移属性、测试夹具与文档。
- 引擎侧真实调用冒烟：迁移配置 → bootstrap_gateway（RequestsTransport）→ `storyforge.llm.DashScopeClient.call_vision` / `call_messages`（2 图带标签）/ `call_text`（JSON）全部成功；`analysis_engine/main.py --check-env --model-settings ...` 正常。
- 全量测试：`pytest tests -q` → **507 passed, 1 skipped**；`analysis_engine/tests` → **144 passed / 5 failed（环境缺 onnxruntime、cv2，无新增）/ 14 skipped**；`npm test` → **150 passed**；`npm run type-check` → 通过。

### 15.3 遗留 / 后续可选

1. 引擎 venv 里 dashscope 包仍装着（只删了 requirements 声明，未卸载）。
2. `analysis_engine/config_panel.html` 仍保留 api_keys.json 读写逻辑（按拍板「保留并标注旧」）；`README.md` / `HANDOFF.md` 已按当前实现更新为模型网关 / `model_settings.json` 口径（不再描述 dashscope SDK 或 `speech.endpoint`）。
3. 阶段 2 取舍：`agent_max_input_chars` / `agent_turn_planner_max_tokens` 若 settings 有值则与模型预算取 min（要纯 gateway 值删掉两处 getattr/min）。
4. 设置面板未暴露 capability_overrides 编辑（只原样回传）；probe 请求不带 custom_model（后端 schema extra="forbid"）。
5. **当前实现更新**：启动时不再自动迁移旧 Key——缺少 `model_settings.json` 时由 `ensure_model_gateway` 写入空 Key 默认模板（`build_default_settings()`）；`legacy_migrate.py` 的迁移函数只供显式导入流程/测试调用。

