package com.storyforge.lite.space

import android.content.Context
import android.opengl.GLES30
import android.opengl.GLSurfaceView
import android.util.Log
import com.storyforge.lite.media.MediaCacheManager
import java.io.File
import java.util.Locale
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.atan
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.tan

enum class SpaceMode {
    HEADSET,
    HANDHELD;

    companion object {
        fun fromName(name: String?): SpaceMode = if (name == "handheld") HANDHELD else HEADSET
    }
}

/**
 * 空间渲染器（GL 线程）：
 * - 头显模式：横屏左右眼分别渲染到离屏纹理，经桶形畸变/色差/暖调通道输出到左右半屏；
 * - 手持模式：同一场景单视口直接渲染，头部姿态叠加手指拖动偏移，点按触发准星目标；
 * - 素材墙（当前页）⇄ 舞台（中央大屏 + 同项目环绕轨道）连续形变，视频由唯一 ExoPlayer 输出到中央大屏。
 */
class SpaceRenderer(
    context: Context,
    private val media: List<SpaceMedia>,
    private val headTracker: HeadTracker,
    private val videoPlayer: SpaceVideoPlayer?,
    private val mediaCache: MediaCacheManager,
    private val mode: SpaceMode,
    private val handheldLook: HandheldLookTracker? = null,
    private val onExitRequested: () -> Unit,
    private val onStartAnalysis: (SpaceMedia) -> Unit = {},
    private val onStartAutoCut: (SpaceMedia) -> Unit = {},
    private val onOpenProjectEdit: (String) -> Unit = {},
    private val onUserMessage: (String) -> Unit = {},
    private val onToggleVoice: () -> Unit = {},
    private val onConfirmResult: (String, Boolean) -> Unit = { _, _ -> },
    private val onHeroChanged: (SpaceMedia?) -> Unit = {},
) : GLSurfaceView.Renderer {

    private val appContext = context.applicationContext
    private val calibration: CalibrationData = CalibrationStore.load(appContext)
    private val aspects: List<Float> = media.map { it.aspect }
    private val peersByIndex: List<List<Int>> = buildPeers(media)
    private var pageCount: Int = SpaceCatalog.pageCount(media.size)
    private var pageIndex: Int = SpaceCatalog.defaultPageIndex(pageCount)
    private var pageIndices: List<Int> = computePageIndices(pageIndex)
    private var wallRects: List<PhotoRect> = layoutPage(pageIndices)
    private val gaze = GazeController(aspects, peersByIndex, GazeController.DEFAULT_DWELL_SECONDS)

    private var res: GlResources? = null
    private var envLayer: EnvironmentLayer? = null
    private var atmosphere: AtmosphereLayer? = null
    private var mediaLayer: MediaLayer? = null
    private var cache: MediaTextureCache? = null
    private var overlayLayer: OverlayLayer? = null
    private var orbLayer: SpaceOrbLayer? = null
    private var subtitleLayer: SpaceSubtitleLayer? = null
    private var videoBridge: VideoTextureBridge? = null
    private var glView: GLSurfaceView? = null

    @Volatile
    private var voiceUi: SpaceVoiceUi = SpaceVoiceUi()

    @Volatile
    private var pendingConfirmRequest: SpaceConfirmRequest? = null

    @Volatile
    private var pendingCancelConfirm = false

    @Volatile
    private var pendingOpenMediaIndex = -1

    @Volatile
    private var pendingOpenProjectId: String? = null

    private var activeConfirmRequest: SpaceConfirmRequest? = null
    @Volatile
    private var confirmActiveFlag = false
    private var lastNotifiedHeroKey: String? = null

    /** 当前 CG 舞台英雄（-1 表示墙面态），供语音控制器切换素材/对话上下文使用。 */
    @Volatile
    var currentHeroIndex: Int = -1
        private set

    @Volatile
    private var pendingRecenter = false

    @Volatile
    private var pendingCloseStage = false

    @Volatile
    private var pendingTap = false

    @Volatile
    private var isStageFlag = false

    @Volatile
    private var stateSnapshot: SpaceSnapshot = SpaceSnapshot()

    @Volatile
    private var stateVersion: Long = 0L

    private var lastStateVersion = -1L
    private var showingRender = false
    private var currentRenderPath: String? = null

    private val lookLock = Any()
    private var manualYaw = 0f
    private var manualPitch = 0f

    private var exitRequested = false
    private var exitFadeStartNs = 0L
    private var exitNotified = false

    private var viewportW = 0
    private var viewportH = 0

    private var fboId = 0
    private var fboTexId = 0
    private var depthRboId = 0
    private var fboW = 0
    private var fboH = 0
    private var fboReady = false

    private var lastFrameNs = 0L
    private var sceneStartNs = 0L
    private var fadeStartNs = 0L
    private var fpsWindowStartNs = 0L
    private var fpsFrames = 0

    private var currentHeroIsVideo = false
    private var lastLoggedTarget: GazeTarget? = null
    private var firedPulseStartNs = 0L
    private var toastStartNs = 0L
    private var toastActive = false
    private var toastAuto = false
    private var lastCalibrationSerial = -1

    private val baseRot9 = FloatArray(9)
    private val viewRot9 = FloatArray(9)
    private val identityRot9 = floatArrayOf(1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f)
    private val handheldDelta = FloatArray(2)
    private val manualRot9 = FloatArray(9)
    private val ryScratch = FloatArray(9)
    private val rxScratch = FloatArray(9)
    private val headView = FloatArray(16)
    private val eyeView = FloatArray(16)
    private val proj = FloatArray(16)
    private val viewProj = FloatArray(16)

    init {
        gaze.setWall(wallRects, pageIndices, pageIndex, pageCount)
    }

    /** 绑定 GLSurfaceView，用于把延迟删除旧 OES 纹理的任务投递回 GL 线程。 */
    fun attachGlView(view: GLSurfaceView) {
        glView = view
    }

    /** Activity 销毁时在 GL 线程释放纹理桥与各图层 GL 资源（播放器由 Activity 先释放）。 */
    fun release() {
        currentHeroIsVideo = false
        showingRender = false
        currentRenderPath = null
        videoBridge?.release()
        videoBridge = null
        cache?.releaseGl()
        cache = null
        overlayLayer?.release()
        overlayLayer = null
        subtitleLayer?.release()
        subtitleLayer = null
        orbLayer = null
        pendingConfirmRequest = null
        activeConfirmRequest = null
        confirmActiveFlag = false
        mediaLayer = null
        envLayer?.release()
        envLayer = null
        atmosphere?.release()
        atmosphere = null
        res?.release()
        res = null
        glView = null
    }

    /** 音量键长按：回正（同时在舞台态先返回墙面）。 */
    fun requestRecenter() {
        pendingRecenter = true
    }

    /** 返回键：确认卡优先取消；否则舞台态先返回素材墙；墙面态返回 false 由 Activity 退出。 */
    fun handleBackPressed(): Boolean {
        if (confirmActiveFlag) {
            pendingCancelConfirm = true
            return true
        }
        if (!isStageFlag) return false
        pendingCloseStage = true
        return true
    }

    /** 语音 UI 快照（光球状态/字幕/语音开关牌），主线程写入、GL 线程绘制。 */
    fun updateVoiceUi(ui: SpaceVoiceUi) {
        voiceUi = ui
    }

    /** 干活确认卡：下一帧按当前视线方向放在眼前并模态接管注视/点按。 */
    fun requestConfirmCard(request: SpaceConfirmRequest) {
        pendingConfirmRequest = request
    }

    fun cancelConfirmCard() {
        pendingCancelConfirm = true
    }

    /** 语音确认后切换素材：下一帧在 GL 线程按当前相机方位打开对应素材。 */
    fun requestOpenMedia(index: Int) {
        pendingOpenMediaIndex = index
    }

    /** 语音按名称打开/切换项目：下一帧在 GL 线程复用 jumpToProject 打开该项目首个素材。 */
    fun requestOpenProject(projectId: String) {
        pendingOpenProjectId = projectId
    }

    /** 手持模式点按：代替注视停留，直接触发准星当前目标。 */
    fun requestTap() {
        if (mode == SpaceMode.HANDHELD) pendingTap = true
    }

    /** 主线程定时轮询得到的现有任务/分析/成片快照；GL 线程按版本号消费。 */
    fun updateStateSnapshot(snapshot: SpaceSnapshot) {
        stateSnapshot = snapshot
        stateVersion = stateVersion + 1L
    }

    /** 手持模式手指拖动视角（像素增量）。 */
    fun addLookDelta(dx: Float, dy: Float) {
        if (mode != SpaceMode.HANDHELD) return
        if (!dx.isFinite() || !dy.isFinite()) return
        synchronized(lookLock) {
            manualYaw -= dx * DRAG_SENS
            manualPitch -= dy * DRAG_SENS
            manualPitch = manualPitch.coerceIn(-MAX_PITCH, MAX_PITCH)
        }
    }

    private fun resetLook() {
        synchronized(lookLock) {
            manualYaw = 0f
            manualPitch = 0f
        }
    }

    private fun computePageIndices(idx: Int): List<Int> {
        if (media.isEmpty()) return emptyList()
        val start = idx * SpaceCatalog.PAGE_SIZE
        val end = minOf(start + SpaceCatalog.PAGE_SIZE, media.size)
        if (start >= end) return emptyList()
        return (start until end).toList()
    }

    private fun layoutPage(indices: List<Int>): List<PhotoRect> {
        if (indices.isEmpty()) return emptyList()
        val raw = WallLayout.layoutSingleWall(indices.map { aspects[it] })
        return WallLayout.limitCardSize(raw, RoomSpec.WALL_CARD_MAX_WIDTH, RoomSpec.WALL_CARD_MAX_HEIGHT)
    }

    private fun applyPage(newIndex: Int) {
        pageCount = SpaceCatalog.pageCount(media.size)
        pageIndex = SpaceCatalog.clampPageIndex(newIndex, pageCount)
        pageIndices = computePageIndices(pageIndex)
        wallRects = layoutPage(pageIndices)
        gaze.setWall(wallRects, pageIndices, pageIndex, pageCount)
        mediaLayer?.setPage(pageIndices, wallRects)
        Log.d(TAG, "page=" + (pageIndex + 1) + "/" + pageCount + " items=" + pageIndices.size)
    }

    override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
        fboId = 0; fboTexId = 0; depthRboId = 0; fboReady = false
        fboW = 0; fboH = 0
        lastFrameNs = 0L
        sceneStartNs = 0L
        fadeStartNs = 0L
        fpsWindowStartNs = 0L
        fpsFrames = 0
        firedPulseStartNs = 0L
        toastStartNs = 0L
        toastActive = false
        lastCalibrationSerial = headTracker.calibrationCount
        exitRequested = false
        exitFadeStartNs = 0L
        exitNotified = false
        currentHeroIsVideo = false

        val r = GlResources()
        r.init()
        res = r
        envLayer = EnvironmentLayer().also {
            it.onSurfaceCreated(File(appContext.filesDir, EnvironmentCache.DIR_NAME))
        }
        atmosphere = AtmosphereLayer().also { it.onSurfaceCreated() }
        val textureCache = MediaTextureCache(media, mediaCache).also { it.onSurfaceCreated() }
        cache = textureCache
        mediaLayer = MediaLayer(media, peersByIndex, r, textureCache).also {
            it.setPage(pageIndices, wallRects)
            it.onSurfaceCreated()
        }
        overlayLayer = OverlayLayer(r).also { it.onSurfaceCreated() }
        orbLayer = SpaceOrbLayer(r)
        subtitleLayer = SpaceSubtitleLayer(r)
        // EGL 上下文重建：旧纹理桥只做 Java 侧释放，旧 GL 纹理 id 随旧上下文失效。
        videoBridge?.releaseForContextLoss()
        videoBridge = VideoTextureBridge(videoPlayer) { block -> glView?.queueEvent(block) }
            .also { it.onSurfaceCreated() }
        GlUtil.requireNoError("SpaceRenderer.onSurfaceCreated")
    }

    override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
        viewportW = width
        viewportH = height
        if (width <= 0 || height <= 0) {
            fboReady = false
            return
        }
        if (mode != SpaceMode.HEADSET) {
            fboReady = false
            return
        }
        if (res == null) return
        deleteFbo()
        if (!createFbo(width, height)) {
            fboReady = false
            Log.e(TAG, "Eye FBO incomplete; aborting surface setup")
            return
        }
        fboReady = true
        GlUtil.requireNoError("SpaceRenderer.onSurfaceChanged")
        Log.d(TAG, "surface=" + width + "x" + height + " eyeFBO=" + fboW + "x" + fboH)
    }

    private fun deleteFbo() {
        if (fboId != 0) {
            GLES30.glDeleteFramebuffers(1, intArrayOf(fboId), 0)
            fboId = 0
        }
        if (fboTexId != 0) {
            GLES30.glDeleteTextures(1, intArrayOf(fboTexId), 0)
            fboTexId = 0
        }
        if (depthRboId != 0) {
            GLES30.glDeleteRenderbuffers(1, intArrayOf(depthRboId), 0)
            depthRboId = 0
        }
        fboReady = false
    }

    private fun createFbo(width: Int, height: Int): Boolean {
        val halfW = width * 0.5f
        val cal = calibration
        val eyeAspect = halfW / height.toFloat()
        val k1f = CalibrationData.BASE_K1 * cal.distortionScale
        val k2f = CalibrationData.BASE_K2 * cal.distortionScale
        val chromaF = CalibrationData.BASE_CHROMA * cal.distortionScale
        val hShiftF = cal.horizontalShiftNdc
        val vShiftF = cal.verticalShiftNdc
        val overL = StereoWarpMath.computeOverscan(-hShiftF, vShiftF, eyeAspect, k1f, k2f, chromaF)
        val overR = StereoWarpMath.computeOverscan(hShiftF, vShiftF, eyeAspect, k1f, k2f, chromaF)
        val overscan = max(overL, overR) * StereoWarpMath.SOURCE_SAFETY
        val target = StereoWarpMath.eyeTargetSize(halfW.roundToInt(), height, overscan, MAX_EYE_TEX_DIM)
        val texW = target[0]
        val texH = target[1]

        val ids = IntArray(1)
        GLES30.glGenFramebuffers(1, ids, 0)
        fboId = ids[0]
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fboId)

        GLES30.glGenTextures(1, ids, 0)
        fboTexId = ids[0]
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, fboTexId)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexStorage2D(GLES30.GL_TEXTURE_2D, 1, GLES30.GL_RGBA8, texW, texH)
        GLES30.glFramebufferTexture2D(GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0, GLES30.GL_TEXTURE_2D, fboTexId, 0)

        GLES30.glGenRenderbuffers(1, ids, 0)
        depthRboId = ids[0]
        GLES30.glBindRenderbuffer(GLES30.GL_RENDERBUFFER, depthRboId)
        GLES30.glRenderbufferStorage(GLES30.GL_RENDERBUFFER, GLES30.GL_DEPTH_COMPONENT24, texW, texH)
        GLES30.glFramebufferRenderbuffer(
            GLES30.GL_FRAMEBUFFER, GLES30.GL_DEPTH_ATTACHMENT, GLES30.GL_RENDERBUFFER, depthRboId
        )

        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
        GLES30.glBindRenderbuffer(GLES30.GL_RENDERBUFFER, 0)

        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fboId)
        val fbStatus = GLES30.glCheckFramebufferStatus(GLES30.GL_FRAMEBUFFER)
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
        if (fbStatus != GLES30.GL_FRAMEBUFFER_COMPLETE) {
            Log.e(TAG, "glCheckFramebufferStatus = 0x" + Integer.toHexString(fbStatus))
            return false
        }
        fboW = texW
        fboH = texH
        return true
    }

    override fun onDrawFrame(gl: GL10?) {
        val r = res ?: return
        val env = envLayer ?: return
        val layer = mediaLayer ?: return
        val overlay = overlayLayer ?: return
        val atm = atmosphere ?: return
        val bridge = videoBridge

        if (pendingCancelConfirm) {
            pendingCancelConfirm = false
            if (gaze.hasConfirm || activeConfirmRequest != null) {
                val req = activeConfirmRequest
                activeConfirmRequest = null
                gaze.closeConfirm()
                if (req != null) {
                    Log.d(TAG, "confirm cancel request id=" + req.id)
                    onConfirmResult(req.id, false)
                }
            }
        }
        if (pendingRecenter) {
            pendingRecenter = false
            if (gaze.hasConfirm || activeConfirmRequest != null) {
                val req = activeConfirmRequest
                activeConfirmRequest = null
                gaze.closeConfirm()
                if (req != null) onConfirmResult(req.id, false)
            }
            gaze.forceCloseStage()
            resetLook()
            handheldLook?.reset()
            if (mode == SpaceMode.HEADSET) {
                headTracker.requestRecenterToNearestWall()
            } else {
                triggerRecenteredToast()
            }
        }
        if (pendingCloseStage) {
            pendingCloseStage = false
            gaze.closeStageFromBackKey()
        }

        val drawing = if (mode == SpaceMode.HEADSET) {
            fboReady && viewportW > 0 && viewportH > 0
        } else {
            viewportW > 0 && viewportH > 0
        }
        if (!drawing) {
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
            GLES30.glDisable(GLES30.GL_SCISSOR_TEST)
            GLES30.glViewport(0, 0, max(1, viewportW), max(1, viewportH))
            GLES30.glDisable(GLES30.GL_DEPTH_TEST)
            GLES30.glClearColor(0f, 0f, 0f, 1f)
            GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
            return
        }

        val now = System.nanoTime()
        if (sceneStartNs == 0L) sceneStartNs = now
        val dt = if (lastFrameNs == 0L) 0f else ((now - lastFrameNs) * 1e-9f).coerceIn(0f, 0.10f)
        lastFrameNs = now
        val sceneTime = ((now - sceneStartNs) * 1e-9f).coerceAtLeast(0f)

        if (fadeStartNs == 0L) fadeStartNs = now
        val fadeT = ((now - fadeStartNs) * 1e-6f / FADE_MS).coerceIn(0f, 1f)
        val fade = Fx.easeOutCubic(fadeT)

        if (fpsWindowStartNs == 0L) fpsWindowStartNs = now
        fpsFrames++
        val fpsElapsed = now - fpsWindowStartNs
        if (fpsElapsed >= 2_000_000_000L) {
            val fps = fpsFrames * 1_000_000_000.0 / fpsElapsed.toDouble()
            val lookYaw: Float
            val lookPitch: Float
            synchronized(lookLock) {
                lookYaw = manualYaw
                lookPitch = manualPitch
            }
            Log.d(
                TAG,
                String.format(
                    Locale.US, "fps=%.1f mode=%s surface=%dx%d stage=%s yaw=%.3f pitch=%.3f",
                    fps, mode.name, viewportW, viewportH, if (gaze.isStage) "on" else "off", lookYaw, lookPitch
                )
            )
            fpsFrames = 0
            fpsWindowStartNs = now
        }

        // 1. 摄像头姿态：头显用完整 3DoF 姿态；手持用水平偏航/俯仰（传感器增量 + 手指拖动）
        if (mode == SpaceMode.HANDHELD) {
            val look = handheldLook
            if (look != null && look.consumeDeltas(handheldDelta)) {
                synchronized(lookLock) {
                    manualYaw += handheldDelta[0]
                    manualPitch = (manualPitch + handheldDelta[1]).coerceIn(-MAX_PITCH, MAX_PITCH)
                }
            }
            applyLook(identityRot9, viewRot9)
        } else {
            headTracker.getViewRotation(baseRot9, now)
            System.arraycopy(baseRot9, 0, viewRot9, 0, 9)
        }
        Mat4.viewFromRotationRowMajor(viewRot9, headView)
        val camRight = Vec3(viewRot9[0], viewRot9[1], viewRot9[2]).normalized()
        val camUp = Vec3(viewRot9[3], viewRot9[4], viewRot9[5]).normalized()
        val camForward = Vec3(-viewRot9[6], -viewRot9[7], -viewRot9[8]).normalized()

        val calSerial = headTracker.calibrationCount
        if (calSerial != lastCalibrationSerial) {
            lastCalibrationSerial = calSerial
            toastStartNs = now
            toastAuto = headTracker.lastCalibrationWasAuto
            toastActive = true
            resetLook()
            gaze.resetDwell()
        }

        // 2. 舞台动画先推进一帧，再按是否处于关闭动画决定是否锁住输入
        layer.update(dt)
        gaze.setInputLocked(layer.phase == MediaLayer.Phase.CLOSE)

        val snapshot = stateSnapshot
        val snapshotVersion = stateVersion
        if (snapshotVersion != lastStateVersion) {
            lastStateVersion = snapshotVersion
            gaze.setStatusRows(snapshot.visibleTasks.map { it.projectId })
            if (showingRender) {
                val path = currentRenderPath
                if (path == null || !File(path).isFile) {
                    val hi = gaze.stagePanel?.heroIndex ?: -1
                    showingRender = false
                    currentRenderPath = null
                    if (hi in media.indices) startHeroMedia(hi) else stopHeroVideo()
                }
            }
        }
        val stageHero = gaze.stagePanel?.heroIndex?.let { media.getOrNull(it) }
        currentHeroIndex = gaze.stagePanel?.heroIndex ?: -1
        if (stageHero?.key != lastNotifiedHeroKey) {
            lastNotifiedHeroKey = stageHero?.key
            onHeroChanged(stageHero)
        }
        if (stageHero != null) {
            val heroAnalysis = snapshot.analysisFor(stageHero.key)
            val hasRender = snapshot.renderFor(stageHero.projectId) != null || showingRender
            gaze.setStageActions(heroAnalysis.canStart, hasRender)
        } else {
            gaze.setStageActions(false, false)
        }

        // 3. 语音待处理请求：确认卡 / 切换素材，然后推进注视/点按状态机
        val confirmReq = pendingConfirmRequest
        if (confirmReq != null && !gaze.hasConfirm) {
            pendingConfirmRequest = null
            activeConfirmRequest = confirmReq
            gaze.openConfirm(camForward, camRight, camUp)
            Log.d(TAG, "confirm open id=" + confirmReq.id + " action=" + confirmReq.actionText)
        }
        val openIndex = pendingOpenMediaIndex
        if (openIndex >= 0) {
            pendingOpenMediaIndex = -1
            openMediaFromVoice(openIndex, camForward, camRight, camUp)
        }
        val openProjectId = pendingOpenProjectId
        if (openProjectId != null) {
            pendingOpenProjectId = null
            jumpToProject(openProjectId, camForward, camRight, camUp)
        }
        var gazeUpdate = gaze.update(camForward, camRight, camUp, dt, dwellEnabled = mode == SpaceMode.HEADSET)
        var firedAction = gazeUpdate.firedAction
        if (mode == SpaceMode.HANDHELD && pendingTap) {
            pendingTap = false
            val tapped = gaze.tap()
            if (tapped != null) firedAction = tapped
        }
        if (firedAction != null) {
            firedPulseStartNs = now
            processAction(firedAction, gazeUpdate.target, camForward, camRight, camUp)
            gazeUpdate = gaze.update(camForward, camRight, camUp, 0f, dwellEnabled = mode == SpaceMode.HEADSET)
        }
        if (gazeUpdate.target != lastLoggedTarget) {
            lastLoggedTarget = gazeUpdate.target
            Log.d(TAG, "target=" + gazeUpdate.target + " stage=" + gaze.isStage)
        }
        isStageFlag = gaze.isStage

        var fadeAll = fade
        if (exitFadeStartNs != 0L) {
            val t = ((now - exitFadeStartNs) * 1e-6f / EXIT_FADE_MS).coerceIn(0f, 1f)
            fadeAll *= 1f - Fx.easeInOutCubic(t)
            if (t >= 1f && !exitNotified) {
                exitNotified = true
                onExitRequested()
            }
        }

        // 4. 舞台开合/切换状态机 + 中央视频播放控制
        val activePanel = gaze.stagePanel
        isStageFlag = activePanel != null
        if (activePanel != null) {
            val phase = layer.phase
            val cur = layer.stagePanel
            if (phase == MediaLayer.Phase.IDLE || phase == MediaLayer.Phase.CLOSE) {
                layer.beginOpen(activePanel)
                startHeroMedia(activePanel.heroIndex)
            } else if (cur == null || cur != activePanel) {
                val sameProject = cur != null &&
                    cur.heroIndex in media.indices && activePanel.heroIndex in media.indices &&
                    media[cur.heroIndex].projectId == media[activePanel.heroIndex].projectId
                if (sameProject) layer.beginSwitch(activePanel) else layer.beginOpen(activePanel)
                startHeroMedia(activePanel.heroIndex)
            }
        } else {
            if (layer.phase == MediaLayer.Phase.OPEN ||
                layer.phase == MediaLayer.Phase.STEADY ||
                layer.phase == MediaLayer.Phase.SWITCH
            ) {
                layer.beginClose()
                stopHeroVideo()
            }
        }

        val videoFbo = if ((currentHeroIsVideo || showingRender) && layer.isStageRendering) {
            bridge?.updateFrame()
            bridge?.frameTextureId() ?: 0
        } else {
            0
        }

        val morphActive = layer.isStageRendering
        val stageAmount = layer.stageAmount
        val dimAlpha = 0.58f * Fx.smoothstep(0.06f, 0.92f, stageAmount)
        val backAppear = Fx.smoothstep(0.36f, 0.96f, stageAmount)
        val dustOpacity = 1f - 0.75f * Fx.smoothstep(0.15f, 0.95f, stageAmount)

        val pulse = if (firedPulseStartNs == 0L) 0f else Fx.pulse(
            ((now - firedPulseStartNs) * 1e-9f).coerceAtLeast(0f), PULSE_SECONDS
        )
        var toastOpacity = 0f
        var toastScale = 1f
        if (toastActive) {
            val elapsed = ((now - toastStartNs) * 1e-9f).coerceAtLeast(0f)
            toastOpacity = Fx.fadeInOut(elapsed, TOAST_SECONDS, 0.16f, 0.45f)
            val inT = (elapsed / 0.26f).coerceIn(0f, 1f)
            toastScale = 0.90f + 0.10f * Fx.easeOutBack(inT)
            if (elapsed >= TOAST_SECONDS) {
                toastActive = false
                toastOpacity = 0f
            }
        }
        val highlightIndex = when (val t = gazeUpdate.target) {
            is GazeTarget.WallItem -> t.index
            is GazeTarget.OrbitItem -> t.index
            else -> null
        }

        // 5. 输出
        if (mode == SpaceMode.HEADSET) {
            renderStereo(
                now, dt, sceneTime, fadeAll, camRight, camUp, camForward,
                gazeUpdate, morphActive, stageAmount, dimAlpha, backAppear, dustOpacity,
                pulse, toastOpacity, toastScale, videoFbo, highlightIndex
            )
        } else {
            renderHandheld(
                dt, sceneTime, fadeAll, camRight, camUp, camForward,
                gazeUpdate, morphActive, stageAmount, dimAlpha, backAppear, dustOpacity,
                pulse, toastOpacity, toastScale, videoFbo, highlightIndex
            )
        }
    }

    private fun processAction(action: SpaceAction, target: GazeTarget?, camForward: Vec3, camRight: Vec3, camUp: Vec3) {
        Log.d(TAG, "action=" + action + " target=" + target + " mode=" + mode.name)
        when (action) {
            SpaceAction.OPEN_MEDIA, SpaceAction.SWITCH_HERO -> {
                headTracker.cancelAutoCalibration()
                toastActive = false
            }
            SpaceAction.BACK_TO_WALL -> {}
            SpaceAction.RECENTER -> {
                resetLook()
                handheldLook?.reset()
                if (mode == SpaceMode.HEADSET) {
                    val wall = (target as? GazeTarget.Recenter)?.wall ?: 0
                    headTracker.requestCalibrationToPlaqueDirection(RoomSpec.recenterPlaqueCenter(wall).normalized())
                } else {
                    triggerRecenteredToast()
                }
            }
            SpaceAction.EXIT_DOOR -> {
                headTracker.cancelAutoCalibration()
                if (!exitRequested) {
                    exitRequested = true
                    exitFadeStartNs = System.nanoTime()
                }
            }
            SpaceAction.PAGE_PREV -> {
                if (gaze.stagePanel == null && pageIndex > 0) applyPage(pageIndex - 1)
            }
            SpaceAction.PAGE_NEXT -> {
                if (gaze.stagePanel == null && pageIndex < pageCount - 1) applyPage(pageIndex + 1)
            }
            SpaceAction.TOGGLE_PLAY -> {
                val player = videoPlayer ?: return
                if (!currentHeroIsVideo && !showingRender) return
                if (player.wantsPlay) player.pause() else player.resume()
            }
            SpaceAction.START_ANALYSIS -> {
                val hero = gaze.stagePanel?.heroIndex?.let { media.getOrNull(it) } ?: return
                Log.d(TAG, "start analysis key=" + hero.key)
                onStartAnalysis(hero)
            }
            SpaceAction.START_AUTO_CUT -> {
                val hero = gaze.stagePanel?.heroIndex?.let { media.getOrNull(it) } ?: return
                Log.d(TAG, "start auto cut project=" + hero.projectId)
                onStartAutoCut(hero)
            }
            SpaceAction.VIEW_RENDER -> toggleRenderView()
            SpaceAction.OPEN_PROJECT_EDIT -> {
                val hero = gaze.stagePanel?.heroIndex?.let { media.getOrNull(it) } ?: return
                Log.d(TAG, "open project edit project=" + hero.projectId)
                onOpenProjectEdit(hero.projectId)
            }
            SpaceAction.JUMP_PROJECT -> {
                val projectId = (target as? GazeTarget.StatusRow)?.projectId ?: return
                jumpToProject(projectId, camForward, camRight, camUp)
            }
            SpaceAction.TOGGLE_VOICE -> onToggleVoice()
            SpaceAction.CONFIRM_ACTION -> {
                val req = activeConfirmRequest
                activeConfirmRequest = null
                if (req != null) {
                    Log.d(TAG, "action=CONFIRM_ACTION id=" + req.id)
                    onConfirmResult(req.id, true)
                }
            }
            SpaceAction.CANCEL_ACTION -> {
                val req = activeConfirmRequest
                activeConfirmRequest = null
                if (req != null) {
                    Log.d(TAG, "action=CANCEL_ACTION id=" + req.id)
                    onConfirmResult(req.id, false)
                }
            }
        }
    }

    private fun openMediaFromVoice(index: Int, camForward: Vec3, camRight: Vec3, camUp: Vec3) {
        val item = media.getOrNull(index) ?: return
        headTracker.cancelAutoCalibration()
        toastActive = false
        if (mode == SpaceMode.HANDHELD) {
            resetLook()
            handheldLook?.reset()
        }
        applyPage(index / SpaceCatalog.PAGE_SIZE)
        val dir = if (mode == SpaceMode.HANDHELD) Vec3.FORWARD else camForward
        val right = if (mode == SpaceMode.HANDHELD) Vec3.RIGHT else camRight
        val up = if (mode == SpaceMode.HANDHELD) Vec3.UP else camUp
        if (gaze.openHero(index, dir, right, up, reposition = true)) {
            Log.d(TAG, "voice open media key=" + item.key + " page=" + (pageIndex + 1))
        }
    }

    private fun triggerRecenteredToast() {
        toastStartNs = System.nanoTime()
        toastAuto = false
        toastActive = true
    }

    private fun startHeroMedia(index: Int) {
        showingRender = false
        currentRenderPath = null
        val item = media.getOrNull(index)
        if (item != null && item.fileType == "video" && item.sourcePath.isNotBlank()) {
            currentHeroIsVideo = true
            // 每次视频会话都换全新 SurfaceTexture/Surface，并把旧会话的释放排在旧播放器释放之后。
            val handoff = videoBridge?.beginNewVideo()
            videoPlayer?.playMedia(item.sourcePath, handoff)
            Log.d(TAG, "hero video start key=" + item.key + " file=" + item.fileName)
        } else {
            currentHeroIsVideo = false
            stopHeroVideo()
            Log.d(TAG, "hero image key=" + (item?.key ?: "none"))
        }
    }

    private fun stopHeroVideo() {
        currentHeroIsVideo = false
        showingRender = false
        currentRenderPath = null
        videoPlayer?.stop()
        videoBridge?.clearFrame()
    }

    private fun startRenderVideo(path: String) {
        showingRender = true
        currentRenderPath = path
        currentHeroIsVideo = false
        val handoff = videoBridge?.beginNewVideo()
        videoPlayer?.playMedia(path, handoff)
        Log.d(TAG, "render video start path=" + path)
    }

    /** 查看成片与素材播放互斥切换：再点一次返回当前素材（单素材项目也可返回）。 */
    private fun toggleRenderView() {
        val heroIndex = gaze.stagePanel?.heroIndex ?: return
        val hero = media.getOrNull(heroIndex) ?: return
        if (showingRender) {
            Log.d(TAG, "render video stop; back to media key=" + hero.key)
            startHeroMedia(heroIndex)
            return
        }
        val render = stateSnapshot.renderFor(hero.projectId)
        if (render == null) {
            onUserMessage("该项目还没有已导出的成片")
            return
        }
        val file = File(render.filePath)
        if (!file.isFile) {
            onUserMessage("成片文件不存在")
            return
        }
        startRenderVideo(file.absolutePath)
    }

    private fun jumpToProject(projectId: String, camForward: Vec3, camRight: Vec3, camUp: Vec3) {
        val index = media.indexOfFirst { it.projectId == projectId }
        if (index < 0) {
            onUserMessage("该项目没有可显示的图片或视频素材")
            return
        }
        headTracker.cancelAutoCalibration()
        toastActive = false
        if (mode == SpaceMode.HANDHELD) {
            resetLook()
            handheldLook?.reset()
        }
        applyPage(index / SpaceCatalog.PAGE_SIZE)
        val dir = if (mode == SpaceMode.HANDHELD) Vec3.FORWARD else camForward
        val right = if (mode == SpaceMode.HANDHELD) Vec3.RIGHT else camRight
        val up = if (mode == SpaceMode.HANDHELD) Vec3.UP else camUp
        if (!gaze.openHero(index, dir, right, up, reposition = true)) return
        Log.d(TAG, "jump project=" + projectId + " media=" + media[index].key + " page=" + (pageIndex + 1))
    }

    private fun applyLook(base: FloatArray, out: FloatArray) {
        val yaw: Float
        val pitch: Float
        synchronized(lookLock) {
            yaw = manualYaw
            pitch = manualPitch
        }
        if (yaw == 0f && pitch == 0f) {
            System.arraycopy(base, 0, out, 0, 9)
            return
        }
        val cy = cos(yaw)
        val sy = sin(yaw)
        val cp = cos(pitch)
        val sp = sin(pitch)
        ryScratch[0] = cy; ryScratch[1] = 0f; ryScratch[2] = sy
        ryScratch[3] = 0f; ryScratch[4] = 1f; ryScratch[5] = 0f
        ryScratch[6] = -sy; ryScratch[7] = 0f; ryScratch[8] = cy
        rxScratch[0] = 1f; rxScratch[1] = 0f; rxScratch[2] = 0f
        rxScratch[3] = 0f; rxScratch[4] = cp; rxScratch[5] = -sp
        rxScratch[6] = 0f; rxScratch[7] = sp; rxScratch[8] = cp
        // 先绕世界竖直轴偏航，再绕相机右轴俯仰：俯仰方向不随朝向反转
        OrientationMath.multiply3(rxScratch, ryScratch, manualRot9)
        OrientationMath.multiply3(manualRot9, base, out)
    }

    private fun renderStereo(
        now: Long,
        dt: Float,
        sceneTime: Float,
        fadeAll: Float,
        camRight: Vec3,
        camUp: Vec3,
        camForward: Vec3,
        gazeUpdate: GazeUpdate,
        morphActive: Boolean,
        stageAmount: Float,
        dimAlpha: Float,
        backAppear: Float,
        dustOpacity: Float,
        pulse: Float,
        toastOpacity: Float,
        toastScale: Float,
        videoFbo: Int,
        highlightIndex: Int?,
    ) {
        val r = res ?: return
        val cal = calibration
        val fovYRad = Math.toRadians(cal.fovYDeg.toDouble()).toFloat()
        val tanHalfScreen = tan(fovYRad * 0.5f)
        val k1 = CalibrationData.BASE_K1 * cal.distortionScale
        val k2 = CalibrationData.BASE_K2 * cal.distortionScale
        val chroma = CalibrationData.BASE_CHROMA * cal.distortionScale
        val hShift = cal.horizontalShiftNdc
        val vShift = cal.verticalShiftNdc
        val aspect = (viewportW * 0.5f) / viewportH.toFloat()
        val ipdHalf = cal.ipdMm * 0.001f * 0.5f
        val near = 0.05f
        val far = 50f

        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
        GLES30.glDisable(GLES30.GL_SCISSOR_TEST)
        GLES30.glViewport(0, 0, viewportW, viewportH)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(true)
        GLES30.glColorMask(true, true, true, true)
        GLES30.glClearColor(0f, 0f, 0f, 1f)
        GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT or GLES30.GL_DEPTH_BUFFER_BIT)

        for (eye in 0 until 2) {
            val isLeft = eye == 0
            val shiftX = if (isLeft) -hShift else hShift
            val shiftY = vShift
            val srcTanHalfY = StereoWarpMath.srcTanHalfY(
                tanHalfScreen, shiftX, shiftY, aspect, k1, k2, chroma
            )
            val srcFovY = 2f * atan(srcTanHalfY)
            val eyeOffsetX = if (isLeft) -ipdHalf else ipdHalf
            Mat4.eyeView(headView, eyeOffsetX, eyeView)
            Mat4.perspective(srcFovY, aspect, near, far, proj)
            Mat4.multiply(proj, eyeView, viewProj)
            val eyeDt = if (isLeft) dt else 0f

            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fboId)
            GLES30.glViewport(0, 0, fboW, fboH)
            GLES30.glDisable(GLES30.GL_SCISSOR_TEST)
            GLES30.glColorMask(true, true, true, true)
            GLES30.glDepthMask(true)
            GLES30.glClearColor(0.06f, 0.045f, 0.035f, 1f)
            GLES30.glClearDepthf(1f)
            GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT or GLES30.GL_DEPTH_BUFFER_BIT)

            drawScene(
                viewProj, viewRot9, aspect * srcTanHalfY, srcTanHalfY,
                fitAspect = aspect, fitHalfY = srcTanHalfY,
                camForward, camRight, camUp, sceneTime, eyeDt,
                gazeUpdate, morphActive, stageAmount, dimAlpha, backAppear, dustOpacity,
                pulse, toastOpacity, toastScale, videoFbo, highlightIndex,
            )

            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
            val regionX = if (isLeft) 0 else viewportW / 2
            val regionW = if (isLeft) viewportW / 2 else viewportW - viewportW / 2
            GLES30.glViewport(regionX, 0, regionW, viewportH)
            GLES30.glEnable(GLES30.GL_SCISSOR_TEST)
            GLES30.glScissor(regionX, 0, regionW, viewportH)
            GLES30.glDisable(GLES30.GL_DEPTH_TEST)
            GLES30.glDisable(GLES30.GL_BLEND)
            GLES30.glDepthMask(false)

            GLES30.glUseProgram(r.distortionProgram)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, fboTexId)
            GLES30.glUniform1i(r.distEyeTexLoc, 0)
            GLES30.glUniform1f(r.distAspectLoc, aspect)
            GLES30.glUniform2f(r.distShiftLoc, shiftX, shiftY)
            GLES30.glUniform1f(r.distTanHalfLoc, tanHalfScreen)
            GLES30.glUniform1f(r.distSrcTanHalfLoc, srcTanHalfY)
            GLES30.glUniform1f(r.distK1Loc, k1)
            GLES30.glUniform1f(r.distK2Loc, k2)
            GLES30.glUniform1f(r.distChromaLoc, chroma)
            GLES30.glUniform1f(r.distFadeLoc, fadeAll)
            r.quad.draw()
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
            GLES30.glDisable(GLES30.GL_SCISSOR_TEST)
        }

        GLES30.glUseProgram(0)
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDisable(GLES30.GL_SCISSOR_TEST)
    }

    private fun renderHandheld(
        dt: Float,
        sceneTime: Float,
        fadeAll: Float,
        camRight: Vec3,
        camUp: Vec3,
        camForward: Vec3,
        gazeUpdate: GazeUpdate,
        morphActive: Boolean,
        stageAmount: Float,
        dimAlpha: Float,
        backAppear: Float,
        dustOpacity: Float,
        pulse: Float,
        toastOpacity: Float,
        toastScale: Float,
        videoFbo: Int,
        highlightIndex: Int?,
    ) {
        val cal = calibration
        val fovYRad = Math.toRadians(cal.fovYDeg.toDouble()).toFloat()
        val aspect = viewportW.toFloat() / viewportH.toFloat()
        // 竖持单屏时保持约 76° 水平视野，避免只能看到素材墙中间两三张卡并容纳右侧分析牌预留区
        val tanHalf = if (aspect < 1f) {
            max(tan(fovYRad * 0.5f), HANDHELD_MIN_TAN_HALF_X / aspect)
        } else {
            tan(fovYRad * 0.5f)
        }
        val fovYUse = 2f * atan(tanHalf)

        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
        GLES30.glDisable(GLES30.GL_SCISSOR_TEST)
        GLES30.glViewport(0, 0, viewportW, viewportH)
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
        GLES30.glDepthMask(true)
        GLES30.glColorMask(true, true, true, true)
        GLES30.glClearColor(0.06f, 0.045f, 0.035f, 1f)
        GLES30.glClearDepthf(1f)
        GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT or GLES30.GL_DEPTH_BUFFER_BIT)

        Mat4.perspective(fovYUse, aspect, 0.05f, 50f, proj)
        Mat4.multiply(proj, headView, viewProj)
        drawScene(
            viewProj, viewRot9, aspect * tanHalf, tanHalf,
            fitAspect = aspect, fitHalfY = tanHalf,
            camForward, camRight, camUp, sceneTime, dt,
            gazeUpdate, morphActive, stageAmount, dimAlpha, backAppear, dustOpacity,
            pulse, toastOpacity, toastScale, videoFbo, highlightIndex,
            fadeAll = fadeAll,
        )
        if (fadeAll < 0.999f) {
            val r = res
            if (r != null && r.fadeProgram != 0) {
                GLES30.glDisable(GLES30.GL_DEPTH_TEST)
                GLES30.glDisable(GLES30.GL_CULL_FACE)
                GLES30.glEnable(GLES30.GL_BLEND)
                GLES30.glBlendFunc(GLES30.GL_SRC_ALPHA, GLES30.GL_ONE_MINUS_SRC_ALPHA)
                GLES30.glDepthMask(false)
                GLES30.glUseProgram(r.fadeProgram)
                GLES30.glUniform1f(r.fadeAlphaLoc, (1f - fadeAll).coerceIn(0f, 1f))
                r.quad.draw()
                GLES30.glDisable(GLES30.GL_BLEND)
                GLES30.glDepthMask(true)
                GLES30.glEnable(GLES30.GL_DEPTH_TEST)
            }
        }
        GLES30.glUseProgram(0)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
        GLES30.glDisable(GLES30.GL_BLEND)
    }

    private fun drawScene(
        viewProjMat: FloatArray,
        sceneViewRot: FloatArray,
        envTanX: Float,
        envTanY: Float,
        fitAspect: Float,
        fitHalfY: Float,
        camForward: Vec3,
        camRight: Vec3,
        camUp: Vec3,
        sceneTime: Float,
        eyeDt: Float,
        gazeUpdate: GazeUpdate,
        morphActive: Boolean,
        stageAmount: Float,
        dimAlpha: Float,
        backAppear: Float,
        dustOpacity: Float,
        pulse: Float,
        toastOpacity: Float,
        toastScale: Float,
        videoFbo: Int,
        highlightIndex: Int?,
        fadeAll: Float = -1f,
    ) {
        val r = res ?: return
        val env = envLayer ?: return
        val layer = mediaLayer ?: return
        val overlay = overlayLayer ?: return
        val atm = atmosphere ?: return

        env.draw(r, sceneViewRot, envTanX, envTanY)
        atm.drawFairyLights(r, viewProjMat, camRight, camUp, camForward, sceneTime)

        if (morphActive) {
            layer.drawFocusBackdrop(dimAlpha)
            val otherOpacity = (1f - stageAmount).coerceIn(0f, 1f)
            if (otherOpacity > 0.01f) {
                layer.drawWall(
                    viewProjMat, camForward, highlightIndex, sceneTime, eyeDt,
                    opacity = otherOpacity, skipIndices = layer.activeItems
                )
            }
            val renderAspect = if (showingRender) {
                val hero = media.getOrNull(layer.activeHeroIndex)
                val info = hero?.let { stateSnapshot.renderFor(it.projectId) }
                if (info != null && info.width > 0 && info.height > 0) {
                    info.width.toFloat() / info.height.toFloat()
                } else {
                    16f / 9f
                }
            } else {
                16f / 9f
            }
            layer.drawStage(viewProjMat, highlightIndex, sceneTime, eyeDt, videoFbo, showingRender, renderAspect)
        } else {
            layer.drawWall(viewProjMat, camForward, highlightIndex, sceneTime, eyeDt, 1f)
        }

        atm.drawDust(r, viewProjMat, camRight, camUp, sceneTime, dustOpacity)

        val voiceNow = voiceUi
        orbLayer?.draw(viewProjMat, camForward, camRight, camUp, sceneTime, voiceNow, eyeDt)
        if (!morphActive) {
            overlay.drawPlaques(
                viewProjMat, gazeUpdate.target, media.isNotEmpty(), pageIndex, pageCount, media.size,
                eyeDt, sceneTime, voiceNow
            )
        } else {
            val panel = layer.stagePanel
            if (panel != null) {
                val hero = media.getOrNull(layer.activeHeroIndex)
                val heroAnalysis = hero?.let { stateSnapshot.analysisFor(it.key) } ?: SpaceAnalysisState()
                val playAvailable = showingRender || (hero?.fileType == "video" && hero.sourcePath.isNotBlank())
                val playIntent = videoPlayer?.wantsPlay == true
                val renderInfo = hero?.let { stateSnapshot.renderFor(it.projectId) }
                overlay.drawStage(
                    viewProjMat, panel, gazeUpdate.target, playIntent, playAvailable,
                    heroAnalysis, hero?.fileName ?: "", hero?.width ?: 0, hero?.height ?: 0,
                    renderInfo != null, showingRender,
                    eyeDt, sceneTime, backAppear, backAppear, voiceNow
                )
            }
        }
        overlay.drawStatusBoard(viewProjMat, stateSnapshot, gazeUpdate.target, eyeDt, sceneTime)
        confirmActiveFlag = gaze.hasConfirm
        if (gaze.hasConfirm) {
            val confirmPanel = gaze.confirmPanelState
            val confirmReq = activeConfirmRequest
            if (confirmPanel != null && confirmReq != null) {
                overlay.drawConfirmCard(
                    viewProjMat, confirmPanel, gazeUpdate.target, gazeUpdate.progress,
                    confirmReq, eyeDt, sceneTime
                )
            }
        }
        subtitleLayer?.draw(viewProjMat, camForward, camRight, camUp, fitAspect, fitHalfY, voiceNow, sceneTime)
        if (mode == SpaceMode.HEADSET && headTracker.shouldShowCalibrationHint && !morphActive) {
            overlay.drawCalibrationHint(
                viewProjMat, camForward, camRight, camUp, headTracker.calibrationHintProgress, sceneTime
            )
        }
        if (toastOpacity > 0.002f && !morphActive) {
            overlay.drawToast(
                viewProjMat, camForward, camRight, camUp, toastAuto, toastOpacity, toastScale, sceneTime
            )
        }
        overlay.drawCursor(
            viewProjMat, camForward, camRight, camUp,
            gazeUpdate.hitDistance, gazeUpdate.progress, gazeUpdate.target != null,
            sceneTime, pulse
        )
    }

    companion object {
        private const val TAG = "SpaceRenderer"
        private const val MAX_EYE_TEX_DIM = 2048f
        private const val FADE_MS = 800f
        private const val PULSE_SECONDS = 0.5f
        private const val TOAST_SECONDS = 1.8f
        private const val EXIT_FADE_MS = 360f
        private const val DRAG_SENS = 0.0032f
        private const val MAX_PITCH = 1.15f
        /** 手持竖屏最小水平半视场：约 76° 水平视场（tan 38°）。 */
        private const val HANDHELD_MIN_TAN_HALF_X = 0.7813f

        private fun buildPeers(media: List<SpaceMedia>): List<List<Int>> {
            val byProject = HashMap<String, MutableList<Int>>()
            for (i in media.indices) {
                byProject.getOrPut(media[i].projectId) { ArrayList() }.add(i)
            }
            return List(media.size) { i ->
                val group = byProject[media[i].projectId] ?: emptyList()
                group.filter { it != i }
            }
        }
    }
}
