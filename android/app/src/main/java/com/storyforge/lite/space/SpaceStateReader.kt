package com.storyforge.lite.space

import com.storyforge.lite.AppContainer
import com.storyforge.lite.data.AnalysisRunRecord
import com.storyforge.lite.render.RenderJob

/**
 * 空间状态汇总：只读取现有分析任务、导演/剪辑 Agent 任务与导出任务，
 * 不新建表、不改 schema、不另起任务系统。由 SpaceActivity 在后台线程定时调用。
 */
class SpaceStateReader {
    private val summaryCache = HashMap<String, SpaceAnalysisSummary>()

    fun read(container: AppContainer, media: List<SpaceMedia>): SpaceSnapshot {
        val views = runCatching { container.projects.listProjects() }.getOrDefault(emptyList())
        val mediaKeys = media.mapTo(HashSet()) { it.key }
        val analysis = HashMap<String, SpaceAnalysisState>()
        val tasks = ArrayList<SpaceTaskItem>()
        val renders = HashMap<String, SpaceRenderInfo>()
        val activeEditing = HashSet<String>()

        for (view in views) {
            val projectId = view.project.id
            val projectName = view.project.name
            val runs = runCatching { container.analysisRepository.listLatestRuns(projectId) }
                .getOrDefault(emptyList())
            val runsByMedia = runs.associateBy { it.mediaId }
            for (m in view.media) {
                val key = projectId + ":" + m.id
                if (key !in mediaKeys) continue
                val run = runsByMedia[m.id]
                analysis[key] = if (run == null) {
                    SpaceAnalysisRules.stateFor(null, null, null, 0)
                } else {
                    val phase = SpaceAnalysisRules.phaseOf(run.engineStatus, run.indexStatus, run.error)
                    val summary = if (phase == SpaceAnalysisPhase.READY) {
                        summaryFor(container, run)
                    } else {
                        SpaceAnalysisSummary()
                    }
                    SpaceAnalysisRules.stateFor(
                        run.engineStatus, run.indexStatus, run.error, run.progress, summary,
                    )
                }
            }

            // 分析：每个项目最多一行，取现有进度最高的进行中 run（排队 0 / 运行中 / 入库中）。
            val activeRuns = runs.filter { isActiveAnalysis(it) }
            activeRuns.maxByOrNull { it.progress }?.let { run ->
                tasks.add(
                    SpaceTaskItem(
                        key = "analysis:" + run.id,
                        projectId = projectId,
                        projectName = projectName,
                        stage = SpaceTaskStage.ANALYSIS,
                        progress = SpaceTaskRules.clampProgress(run.progress),
                        detail = run.mediaFileName,
                    ),
                )
            }

            // 剪辑（导演/剪辑 Agent）：director_jobs 中 queued/running。
            val agentJob = runCatching { container.agentRepository.findActiveJobForProject(projectId) }.getOrNull()
            if (agentJob != null && (agentJob.status == "queued" || agentJob.status == "running")) {
                activeEditing.add(projectId)
                tasks.add(
                    SpaceTaskItem(
                        key = "agent:" + agentJob.id,
                        projectId = projectId,
                        projectName = projectName,
                        stage = SpaceTaskStage.EDITING,
                        progress = SpaceTaskRules.editingProgress(agentJob.status, agentJob.stage),
                        detail = SpaceTaskRules.editingDetail(agentJob.status, agentJob.stage),
                    ),
                )
            }

            // 导出：renders/jobs/*.json 中 queued/running 的任务；成片取最新 succeeded 且文件存在的一条。
            val jobs = runCatching { container.renderManager.listRenders(projectId) }
                .getOrDefault(emptyList())
            jobs.firstOrNull { it.status == "queued" || it.status == "running" }?.let { job ->
                tasks.add(
                    SpaceTaskItem(
                        key = "render:" + job.id,
                        projectId = projectId,
                        projectName = projectName,
                        stage = SpaceTaskStage.EXPORTING,
                        progress = SpaceTaskRules.clampProgress(job.progress),
                        detail = job.message,
                    ),
                )
            }
            latestRender(container, projectId, jobs)?.let { renders[projectId] = it }
        }

        return SpaceSnapshot(
            analysisByMediaKey = analysis,
            tasks = tasks,
            rendersByProject = renders,
            activeEditingProjects = activeEditing,
            generatedAtMs = System.currentTimeMillis(),
        )
    }

    private fun isActiveAnalysis(run: AnalysisRunRecord): Boolean {
        val phase = SpaceAnalysisRules.phaseOf(run.engineStatus, run.indexStatus, run.error)
        return phase == SpaceAnalysisPhase.QUEUED ||
            phase == SpaceAnalysisPhase.RUNNING ||
            phase == SpaceAnalysisPhase.INDEXING
    }

    private fun summaryFor(container: AppContainer, run: AnalysisRunRecord): SpaceAnalysisSummary {
        val cacheKey = run.id + ":" + run.updatedAt
        summaryCache[cacheKey]?.let { return it }
        val raw = runCatching { container.analysisRepository.getDocumentPayload(run.id, "overall") }.getOrNull()
        val parsed = SpaceAnalysisSummaryParser.parseIndex(raw)
        val merged = parsed.copy(durationMs = parsed.durationMs ?: run.durationMs)
        if (summaryCache.size > 512) summaryCache.clear()
        summaryCache[cacheKey] = merged
        return merged
    }

    private fun latestRender(container: AppContainer, projectId: String, jobs: List<RenderJob>): SpaceRenderInfo? {
        for (job in jobs) {
            if (job.status != "succeeded") continue
            val output = job.outputPath ?: continue
            val file = runCatching { container.paths.resolveProjectFile(projectId, output) }.getOrNull() ?: continue
            if (!file.isFile) continue
            return SpaceRenderInfo(
                projectId = projectId,
                renderId = job.id,
                filePath = file.absolutePath,
                width = job.width ?: 0,
                height = job.height ?: 0,
            )
        }
        return null
    }
}
