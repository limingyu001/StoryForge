package com.storyforge.lite.space

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.hardware.display.DisplayManager
import android.opengl.GLSurfaceView
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.TextView
import android.widget.Toast
import com.storyforge.lite.StoryForgeApp
import com.storyforge.lite.agent.AgentConflictException
import com.storyforge.lite.analysis.AnalysisConflictException
import java.util.concurrent.Executors
import kotlin.math.abs

/**
 * 空间容器：
 * - 头显模式：横屏传感器方向、沉浸式全屏、常亮、左右眼双视口 + 头部姿态注视停留；
 * - 手持模式：竖屏单视口、同一场景，头部姿态 + 手指拖动视角，点按代替注视；
 * - 退出：注视/点按身后的门（约 1.3 秒/立即）；系统返回键在舞台态先回素材墙；
 * - 回正：四面墙回正牌、音量键长按 500ms 或自动稳定校准。
 */
class SpaceActivity : Activity() {
    private lateinit var root: FrameLayout
    private var glView: GLSurfaceView? = null
    private var renderer: SpaceRenderer? = null
    private lateinit var headTracker: HeadTracker
    private var handheldLook: HandheldLookTracker? = null
    private lateinit var videoPlayer: SpaceVideoPlayer
    private lateinit var mode: SpaceMode
    private val mainHandler = Handler(Looper.getMainLooper())
    private val volumeRunnables = HashMap<Int, Runnable>()
    private val volumeFired = HashSet<Int>()
    private var noGyroToastShown = false
    private var lastDisplayRotation = -1
    private var displayListenerRegistered = false
    private var sceneShown = false
    private var loadedMedia: List<SpaceMedia> = emptyList()
    private val stateExecutor = Executors.newSingleThreadExecutor()
    private val stateReader = SpaceStateReader()
    @Volatile
    private var statePolling = false
    private var voiceController: SpaceVoiceController? = null
    private var currentHeroMedia: SpaceMedia? = null
    private var micPermissionRequested = false

    private val pollStateRunnable: Runnable = object : Runnable {
        override fun run() {
            if (!statePolling || isFinishing || isDestroyed) return
            val container = (application as StoryForgeApp).container
            val media = loadedMedia
            stateExecutor.execute {
                val snapshot = runCatching { stateReader.read(container, media) }.getOrNull()
                mainHandler.post {
                    if (!statePolling || isFinishing || isDestroyed) return@post
                    if (snapshot != null) renderer?.updateStateSnapshot(snapshot)
                    mainHandler.removeCallbacks(this)
                    if (statePolling) mainHandler.postDelayed(this, STATE_POLL_MS)
                }
            }
        }
    }

    private val displayListener = object : DisplayManager.DisplayListener {
        override fun onDisplayAdded(displayId: Int) {}
        override fun onDisplayRemoved(displayId: Int) {}
        override fun onDisplayChanged(displayId: Int) {
            notifyDisplayRotationIfChanged()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        mode = SpaceMode.fromName(intent?.getStringExtra(EXTRA_MODE))
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val attrs = window.attributes
        attrs.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        window.attributes = attrs
        requestedOrientation = if (mode == SpaceMode.HEADSET) {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        } else {
            // 手持模式跟随设备物理方向（握持竖屏/横屏均可），由 HeadTracker 轮询显示旋转保持水平线。
            ActivityInfo.SCREEN_ORIENTATION_FULL_SENSOR
        }

        root = FrameLayout(this).apply { setBackgroundColor(0xFF17120E.toInt()) }
        val loading = TextView(this).apply {
            text = "正在整理素材…"
            setTextColor(0xFFF3E7D3.toInt())
            textSize = 18f
            gravity = Gravity.CENTER
        }
        root.addView(loading, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        setContentView(root)
        enterImmersive()

        headTracker = HeadTracker(this) { displayRotation() }
        if (mode == SpaceMode.HANDHELD) handheldLook = HandheldLookTracker(this)
        videoPlayer = SpaceVideoPlayer(this)
        videoPlayer.onPlayingChanged = { playing ->
            mainHandler.post { voiceController?.onVideoPlayingChanged(playing) }
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED &&
            !micPermissionRequested
        ) {
            micPermissionRequested = true
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQUEST_MIC)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(
                android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT,
            ) { handleBack() }
        }

        Thread {
            val startedNs = System.nanoTime()
            val container = (application as StoryForgeApp).container
            val envFile = runCatching {
                EnvironmentCache.ensureCached(java.io.File(filesDir, EnvironmentCache.DIR_NAME))
            }.getOrNull()
            val envMs = (System.nanoTime() - startedNs) / 1_000_000L
            val list = runCatching { SpaceDataSource.load(container) }.getOrElse { emptyList() }
            Log.d(TAG, "space load: media=" + list.size + " envCache=" + (envFile != null) + " envMs=" + envMs)
            mainHandler.post {
                if (isFinishing || isDestroyed) return@post
                showScene(list)
            }
        }.start()
    }

    private fun showScene(media: List<SpaceMedia>) {
        if (sceneShown) return
        sceneShown = true
        loadedMedia = media
        val container = (application as StoryForgeApp).container
        val spaceRenderer = SpaceRenderer(
            context = this,
            media = media,
            headTracker = headTracker,
            videoPlayer = videoPlayer,
            mediaCache = container.mediaCache,
            mode = mode,
            handheldLook = handheldLook,
            onExitRequested = {
                mainHandler.post {
                    if (!isFinishing && !isDestroyed) finish()
                }
            },
            onStartAnalysis = { item -> requestStartAnalysis(item) },
            onStartAutoCut = { item -> requestStartAutoCut(item.projectId) },
            onOpenProjectEdit = { projectId ->
                mainHandler.post { openProjectEditor(projectId) }
            },
            onUserMessage = { message ->
                mainHandler.post {
                    if (!isFinishing && !isDestroyed) {
                        Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
                    }
                }
            },
            onToggleVoice = {
                mainHandler.post { voiceController?.onVoiceToggleRequested() }
            },
            onConfirmResult = { id, confirmed ->
                mainHandler.post { voiceController?.onConfirmResult(id, confirmed) }
            },
            onHeroChanged = { item ->
                mainHandler.post {
                    currentHeroMedia = item
                    voiceController?.setCurrentMedia(item)
                }
            },
        )
        renderer = spaceRenderer
        val voice = SpaceVoiceController(
            context = this,
            container = container,
            mainHandler = mainHandler,
            callbacks = object : SpaceVoiceController.Callbacks {
                override fun onVoiceUi(ui: SpaceVoiceUi) {
                    spaceRenderer.updateVoiceUi(ui)
                }

                override fun onShowConfirm(request: SpaceConfirmRequest) {
                    spaceRenderer.requestConfirmCard(request)
                }

                override fun onCancelConfirm() {
                    spaceRenderer.cancelConfirmCard()
                }

                override fun onToast(message: String) {
                    if (!isFinishing && !isDestroyed) {
                        Toast.makeText(this@SpaceActivity, message, Toast.LENGTH_SHORT).show()
                    }
                }

                override fun onOpenSettings() {
                    if (isFinishing || isDestroyed) return
                    setResult(RESULT_OK, Intent().putExtra(EXTRA_OPEN_SETTINGS, true))
                    finish()
                }

                override fun onRequestMicPermission() {
                    handleVoiceMicRequest()
                }

                override fun onDuckVideo(duck: Boolean) {
                    videoPlayer.setDucked(duck)
                }

                override fun onOpenProjectEdit(projectId: String) {
                    openProjectEditor(projectId)
                }

                override fun switchMedia(next: Boolean?, targetName: String?): String =
                    switchMediaFromVoice(next, targetName)
            },
        )
        voiceController = voice
        voice.setCurrentMedia(currentHeroMedia)
        val view = GLSurfaceView(this).apply {
            setEGLContextClientVersion(3)
            setEGLConfigChooser(8, 8, 8, 0, 16, 0)
            preserveEGLContextOnPause = true
            setRenderer(spaceRenderer)
            renderMode = GLSurfaceView.RENDERMODE_CONTINUOUSLY
            isFocusable = true
            requestFocus()
        }
        spaceRenderer.attachGlView(view)
        if (mode == SpaceMode.HANDHELD) {
            installDragToLook(view)
        }
        glView = view
        root.removeAllViews()
        root.addView(
            view,
            FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT),
        )
        enterImmersive()
        startStatePolling()
        voiceController?.activate(
            micGranted = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED,
            canAskAgain = shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO),
        )
        val hint = if (mode == SpaceMode.HEADSET) {
            "转动头部环视，注视素材 1.3 秒打开；可对光球说话；注视身后的门离开"
        } else {
            "拖动或转动手机环视，点按选择目标；可对光球说话；点按身后的门离开"
        }
        Toast.makeText(this, hint, Toast.LENGTH_LONG).show()
    }

    private fun handleVoiceMicRequest() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            voiceController?.updateMicPermission(true, true)
            return
        }
        val canAsk = !micPermissionRequested ||
            shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO)
        if (canAsk) {
            micPermissionRequested = true
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQUEST_MIC)
        } else {
            Toast.makeText(this, "请到系统设置 → 应用权限中开启麦克风", Toast.LENGTH_LONG).show()
            runCatching {
                startActivity(
                    Intent(
                        android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        android.net.Uri.parse("package:" + packageName),
                    )
                )
            }
        }
    }

    private fun switchMediaFromVoice(next: Boolean?, targetName: String?): String {
        val list = loadedMedia
        if (list.isEmpty()) return "当前空间没有可切换的素材"
        val heroIdx = renderer?.currentHeroIndex ?: -1
        val targetIndex: Int
        if (!targetName.isNullOrBlank()) {
            val needle = targetName.trim().lowercase()
            val exact = list.indexOfFirst {
                it.fileName.lowercase() == needle ||
                    it.fileName.substringBeforeLast('.').lowercase() == needle
            }
            val found = if (exact >= 0) {
                exact
            } else {
                list.indexOfFirst {
                    it.fileName.lowercase().contains(needle) || it.projectName.lowercase().contains(needle)
                }
            }
            if (found < 0) return "没有找到名称包含「$targetName」的素材"
            targetIndex = found
        } else if (heroIdx !in list.indices) {
            targetIndex = 0
        } else {
            val step = if (next == true) 1 else -1
            targetIndex = ((heroIdx + step) % list.size + list.size) % list.size
        }
        renderer?.requestOpenMedia(targetIndex)
        val item = list[targetIndex]
        Log.d(TAG, "voice switch media index=" + targetIndex + " key=" + item.key)
        return "已切换到素材：" + item.fileName
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode != REQUEST_MIC) return
        val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
        val canAskAgain = granted || shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO)
        mainHandler.post {
            if (isFinishing || isDestroyed) return@post
            voiceController?.updateMicPermission(granted, canAskAgain)
        }
    }

    private fun startStatePolling() {
        if (!sceneShown) return
        statePolling = true
        mainHandler.removeCallbacks(pollStateRunnable)
        mainHandler.post(pollStateRunnable)
    }

    private fun stopStatePolling() {
        statePolling = false
        mainHandler.removeCallbacks(pollStateRunnable)
    }

    private fun refreshStateSoon() {
        if (!statePolling) return
        mainHandler.removeCallbacks(pollStateRunnable)
        mainHandler.postDelayed(pollStateRunnable, 60L)
    }

    private fun requestStartAnalysis(item: SpaceMedia) {
        val container = (application as StoryForgeApp).container
        stateExecutor.execute {
            val outcome = runCatching {
                val project = container.projects.getProject(item.projectId) ?: error("项目不存在")
                val media = container.projects.findMedia(item.projectId, item.mediaId) ?: error("素材不存在")
                val latest = container.analysisRepository.listRunsForMedia(item.mediaId).firstOrNull()
                val phase = SpaceAnalysisRules.phaseOf(latest?.engineStatus, latest?.indexStatus, latest?.error)
                if (phase == SpaceAnalysisPhase.INDEX_FAILED && latest != null) {
                    container.analysisManager.reindex(latest.id)
                } else {
                    val force = latest != null && (latest.engineStatus == "failed" || latest.error == "PROCESS_INTERRUPTED")
                    container.analysisManager.startAnalysis(project, media, force)
                }
            }
            mainHandler.post {
                if (isFinishing || isDestroyed) return@post
                val message = outcome.fold(
                    { "已开始分析" },
                    { error ->
                        if (error is AnalysisConflictException) {
                            error.message ?: "无法开始分析"
                        } else {
                            "无法开始分析：" + (error.message ?: error.javaClass.simpleName)
                        }
                    },
                )
                Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
                refreshStateSoon()
            }
        }
    }

    private fun requestStartAutoCut(projectId: String) {
        val container = (application as StoryForgeApp).container
        stateExecutor.execute {
            val outcome = runCatching {
                val project = container.projects.getProject(projectId) ?: error("项目不存在")
                val clientId = "space_" + System.currentTimeMillis().toString(36) + "_" +
                    (System.nanoTime() and 0xFFFFL).toString(16)
                container.agentManager.startTurn(project, null, AUTO_CUT_PROMPT, clientId, null, null)
            }
            mainHandler.post {
                if (isFinishing || isDestroyed) return@post
                val message = outcome.fold(
                    { "已开始自动剪辑" },
                    { error ->
                        if (error is AgentConflictException) {
                            "当前还有 AI 任务在运行，请稍后再试"
                        } else {
                            "无法开始自动剪辑：" + (error.message ?: error.javaClass.simpleName)
                        }
                    },
                )
                Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
                refreshStateSoon()
            }
        }
    }

    private fun openProjectEditor(projectId: String) {
        if (projectId.isBlank() || isFinishing || isDestroyed) return
        setResult(RESULT_OK, Intent().putExtra(EXTRA_OPEN_PROJECT_EDIT, projectId))
        finish()
    }

    private fun installDragToLook(view: GLSurfaceView) {
        val slop = (ViewConfiguration.get(this).scaledTouchSlop * 0.4f).coerceAtLeast(8f)
        var downX = 0f
        var downY = 0f
        var lastX = 0f
        var lastY = 0f
        var moved = false
        var downTime = 0L
        view.setOnTouchListener { _, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = event.x
                    downY = event.y
                    lastX = event.x
                    lastY = event.y
                    moved = false
                    downTime = event.eventTime
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = event.x - lastX
                    val dy = event.y - lastY
                    lastX = event.x
                    lastY = event.y
                    if (abs(event.x - downX) + abs(event.y - downY) > slop) moved = true
                    renderer?.addLookDelta(dx, dy)
                    true
                }
                MotionEvent.ACTION_UP -> {
                    val upDx = event.x - lastX
                    val upDy = event.y - lastY
                    if (moved || abs(upDx) + abs(upDy) > 3f) {
                        renderer?.addLookDelta(upDx, upDy)
                    }
                    if (!moved && event.eventTime - downTime < 350L) {
                        renderer?.requestTap()
                    }
                    true
                }
                MotionEvent.ACTION_CANCEL -> true
                else -> true
            }
        }
    }

    override fun onResume() {
        super.onResume()
        enterImmersive()
        if (sceneShown) {
            startStatePolling()
            voiceController?.activate(
                micGranted = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED,
                canAskAgain = shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO),
            )
        }
        lastDisplayRotation = displayRotation()
        if (mode == SpaceMode.HEADSET) {
            headTracker.start(lastDisplayRotation)
        } else {
            handheldLook?.start()
        }
        registerDisplayListener()
        val hasSensor = if (mode == SpaceMode.HEADSET) headTracker.hasSensor else handheldLook?.hasSensor == true
        Log.d(TAG, "resume mode=" + mode.name + " hasSensor=" + hasSensor)
        if (!hasSensor && !noGyroToastShown) {
            noGyroToastShown = true
            Toast.makeText(
                this,
                if (mode == SpaceMode.HANDHELD) "未检测到姿态传感器，请用手指拖动环视" else "未检测到姿态传感器，视角固定",
                Toast.LENGTH_LONG,
            ).show()
        }
        glView?.onResume()
    }

    override fun onPause() {
        cancelVolumeLongPress()
        voiceController?.deactivate()
        stopStatePolling()
        unregisterDisplayListener()
        glView?.onPause()
        headTracker.stop()
        handheldLook?.stop()
        videoPlayer.pause()
        super.onPause()
    }

    override fun onDestroy() {
        cancelVolumeLongPress()
        voiceController?.release()
        voiceController = null
        videoPlayer.onPlayingChanged = null
        stopStatePolling()
        stateExecutor.shutdownNow()
        val currentView = glView
        val currentRenderer = renderer
        renderer = null
        glView = null
        videoPlayer.release()
        if (currentView != null && currentRenderer != null) {
            runCatching { currentView.queueEvent { currentRenderer.release() } }
        }
        super.onDestroy()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) enterImmersive()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        notifyDisplayRotationIfChanged()
    }

    @Suppress("DEPRECATION")
    private fun displayRotation(): Int = windowManager.defaultDisplay.rotation

    private fun registerDisplayListener() {
        if (displayListenerRegistered) return
        val dm = getSystemService(Context.DISPLAY_SERVICE) as DisplayManager
        dm.registerDisplayListener(displayListener, mainHandler)
        displayListenerRegistered = true
    }

    private fun unregisterDisplayListener() {
        if (!displayListenerRegistered) return
        val dm = getSystemService(Context.DISPLAY_SERVICE) as DisplayManager
        dm.unregisterDisplayListener(displayListener)
        displayListenerRegistered = false
    }

    private fun notifyDisplayRotationIfChanged() {
        val rotation = displayRotation()
        if (rotation == lastDisplayRotation) return
        lastDisplayRotation = rotation
        if (::headTracker.isInitialized) {
            headTracker.updateDisplayRotation(rotation)
        }
    }

    private fun enterImmersive() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false)
            val controller = window.decorView.windowInsetsController ?: return
            controller.hide(WindowInsets.Type.systemBars())
            controller.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = (
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                    or View.SYSTEM_UI_FLAG_FULLSCREEN
                    or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    or View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                    or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                )
        }
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val code = event.keyCode
        if (code == KeyEvent.KEYCODE_VOLUME_UP || code == KeyEvent.KEYCODE_VOLUME_DOWN) {
            when (event.action) {
                KeyEvent.ACTION_DOWN -> {
                    if (event.repeatCount == 0 && !volumeRunnables.containsKey(code)) {
                        val runnable = Runnable {
                            if (!volumeFired.contains(code)) {
                                volumeFired.add(code)
                                Log.d(TAG, "volume long-press recenter code=" + code)
                                if (!isFinishing && !isDestroyed) renderer?.requestRecenter()
                            }
                        }
                        volumeRunnables[code] = runnable
                        mainHandler.postDelayed(runnable, VOLUME_LONG_PRESS_MS)
                    }
                }
                KeyEvent.ACTION_UP -> {
                    volumeRunnables.remove(code)?.let { mainHandler.removeCallbacks(it) }
                    volumeFired.remove(code)
                }
            }
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    private fun cancelVolumeLongPress() {
        for (r in volumeRunnables.values) mainHandler.removeCallbacks(r)
        volumeRunnables.clear()
        volumeFired.clear()
    }

    private fun handleBack() {
        if (isFinishing || isDestroyed) return
        if (renderer?.handleBackPressed() == true) {
            Log.d(TAG, "back consumed: closing stage to wall")
            return
        }
        Log.d(TAG, "back exits space")
        finish()
    }

    @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
    override fun onBackPressed() {
        handleBack()
    }

    companion object {
        const val EXTRA_MODE = "space_mode"
        const val EXTRA_OPEN_PROJECT_EDIT = "space_open_project_edit"
        const val EXTRA_OPEN_SETTINGS = "space_open_settings"
        private const val TAG = "SpaceActivity"
        private const val REQUEST_MIC = 2201
        private const val VOLUME_LONG_PRESS_MS = 500L
        private const val STATE_POLL_MS = 1000L
        private const val AUTO_CUT_PROMPT = "按分析结果剪一个 15 秒左右的成片，并加上字幕"

        fun intent(context: Context, mode: SpaceMode): Intent =
            Intent(context, SpaceActivity::class.java).putExtra(
                EXTRA_MODE,
                if (mode == SpaceMode.HANDHELD) "handheld" else "headset",
            )
    }
}
