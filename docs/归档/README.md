# 归档文档

本目录保存历史设计、开发清单和性能记录。**这些文档不代表当前实现**，只用于追溯设计演进。

当前文档请从 [仓库 README](../../README.md) 和 [../architecture.md](../architecture.md) 开始。

| 文件 | 历史内容 | 当前对应 |
| --- | --- | --- |
| `[01]analysis-integration-plan.md` | 视频分析接入与向量化方案 | `docs/architecture.md`、`docs/表说明.md` |
| `[02]editing-table-plan-P0.md` | 剪辑工作台 P0（schema 1.0） | `docs/architecture.md`、`docs/workbench-capability-roadmap.md` |
| `[03]editing-table-plan-P1.md` | 剪辑工作台 P1（schema 1.1） | 同上 |
| `[doc]editing-operation-review.md` | 剪辑操作语义评审 | `docs/director-editor-agent.md`、`docs/architecture.md` |
| `[doc]editing-project-file-design.md` | 工程文件设计（schema 1.0） | `docs/architecture.md` |
| `[doc]new-director-editor-agent-design.md` | 旧版导演/剪辑 Agent 设计稿 | `docs/director-editor-agent.md` |
| `[doc]performance-and-cleanup-review.md` | 某次性能优化与清理记录 | 无（历史记录） |
| `[doc]postgresql.md` | 旧 PostgreSQL + pgvector 部署、扩展与 DDL（**已失效**：数据库已改为 SQLite + NumPy 检索） | `docs/表说明.md`、`docs/architecture.md` |
| `[doc]code-review-report.md` | 2026-12-13 基线 `c8936f5` 的代码审查报告（历史审计，引用已删除的 `compositor.py`） | `docs/architecture.md`、阶段一至四报告 |
| `[audit]analysis-engine-audit-2026-12-21.md` | 基线 `a4a93c2` 的分析引擎审计（图片分析/SQLite 检索等后已实现） | `backend/analysis_engine/README.md`、`docs/表说明.md` |
| `[audit]video-export-audit-2026-12-21.md` | 基于旧 `compositor.py` 导出架构的审计（现为单一 FFmpeg 引擎） | `docs/architecture.md`、`docs/filter-customization.md` |

归档文件中的版本号、模块名、接口和“待实现/下一步”描述都可能已经过时；需要核对时以代码和当前文档为准。2026-12-23 归档的 4 份文件已在文首注明失效原因。