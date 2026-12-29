package com.storyforge.lite

import android.app.Application
import android.content.Context
import android.util.Log
import com.storyforge.lite.analysis.AnalysisManager
import com.storyforge.lite.analysis.CloudModelClient
import com.storyforge.lite.analysis.EmbeddingService
import com.storyforge.lite.agent.AgentContract
import com.storyforge.lite.agent.AgentManager
import com.storyforge.lite.agent.AgentRepository
import com.storyforge.lite.analysis.RetrievalService
import com.storyforge.lite.audio.RecordingController
import com.storyforge.lite.core.TimeUtil
import com.storyforge.lite.editing.AudioStudioService
import com.storyforge.lite.editing.EditingDocumentStore
import com.storyforge.lite.editing.EditingWorkbenchService
import com.storyforge.lite.library.AssetLibraryService
import com.storyforge.lite.media.MediaCacheManager
import com.storyforge.lite.data.AnalysisRepository
import com.storyforge.lite.data.AppDatabase
import com.storyforge.lite.data.JobReconciler
import com.storyforge.lite.data.ProjectRepository
import com.storyforge.lite.data.StoryForgePaths
import com.storyforge.lite.server.LocalServerManager
import com.storyforge.lite.settings.ModelProbeClient
import com.storyforge.lite.settings.ModelSettingsStore

class StoryForgeApp : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
        container.start()
    }
}

/**
 * Process-scoped container. The local server and SQLite live here (not in the Activity),
 * so Activity recreation or backgrounding does not stop them; process death restarts cleanly.
 */
class AppContainer(context: Context) {
    val appContext: Context = context.applicationContext
    val paths = StoryForgePaths(appContext)
    val database = AppDatabase(appContext, paths)
    val projects = ProjectRepository(paths, database)
    val settings = ModelSettingsStore(paths)
    val probeClient = ModelProbeClient()
    val reconciler = JobReconciler(database)
    val analysisRepository = AnalysisRepository(database)
    val cloudModels = CloudModelClient(settings)
    val embeddingService = EmbeddingService(cloudModels, analysisRepository)
    val retrievalService = RetrievalService(embeddingService, analysisRepository)
    val analysisManager = AnalysisManager(
        context = appContext,
        paths = paths,
        projects = projects,
        repository = analysisRepository,
        settings = settings,
        cloud = cloudModels,
        embeddingService = embeddingService,
        retrievalService = retrievalService,
    )
    val editingDocuments = EditingDocumentStore(paths, database, projects, analysisRepository)
    val agentRepository = AgentRepository(database)
    val agentContract = AgentContract(appContext)
    val agentManager = AgentManager(
        context = appContext,
        projects = projects,
        settings = settings,
        cloud = cloudModels,
        repository = agentRepository,
        docs = editingDocuments,
        contract = agentContract,
        analysisRepository = analysisRepository,
    )
    val renderAssets = com.storyforge.lite.render.RenderAssets(appContext, paths)
    val mediaCache = MediaCacheManager(appContext, paths)
    val workbenchEditing = EditingWorkbenchService(
        paths = paths,
        projects = projects,
        docs = editingDocuments,
        agents = agentRepository,
        renderAssets = renderAssets,
    )
    val assetLibrary = AssetLibraryService(appContext, paths, settings, workbenchEditing)
    val audioStudio = AudioStudioService(
        paths = paths,
        projects = projects,
        docs = editingDocuments,
        workbench = workbenchEditing,
        cloud = cloudModels,
        settings = settings,
    )
    val recordingController = RecordingController(appContext, paths)
    val renderJobStore = com.storyforge.lite.render.RenderJobStore(paths)
    val renderManager = com.storyforge.lite.render.RenderManager(
        context = appContext,
        paths = paths,
        projects = projects,
        editingDocuments = editingDocuments,
        store = renderJobStore,
        assets = renderAssets,
    )
    val processStartedAt: String = TimeUtil.nowIso()
    val serverManager = LocalServerManager(this)

    @Volatile
    var reconciledRuns: Int = 0
        private set

    private var initialized = false

    @Synchronized
    fun initializeStorage() {
        if (initialized) return
        paths.dataDir.mkdirs()
        paths.projectsDir.mkdirs()
        // Triggers SQLiteOpenHelper.onCreate from contracts/sqlite-schema.sql.
        database.writableDatabase
        reconciledRuns = reconciler.reconcileInterruptedRuns()
        initialized = true
        Log.i(TAG, "Storage ready; reconciled_interrupted_runs=$reconciledRuns")
    }

    fun start() {
        serverManager.start()
    }

    private companion object {
        const val TAG = "StoryForgeApp"
    }
}
