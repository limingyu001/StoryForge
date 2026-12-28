package com.storyforge.lite.render

import android.graphics.SurfaceTexture
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.view.Gravity
import android.view.MotionEvent
import android.view.Surface
import android.view.TextureView
import android.view.View
import android.widget.FrameLayout
import androidx.media3.common.C
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.common.util.Size
import androidx.media3.exoplayer.video.VideoFrameMetadataListener
import androidx.media3.transformer.CompositionPlayer
import com.storyforge.lite.AppContainer
import com.storyforge.lite.MainActivity
import com.storyforge.lite.editing.EditingDocuments
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.util.concurrent.Executors
import kotlin.math.atan2
import kotlin.math.hypot

/**
 * P5 embedded workbench preview controller (probe stage).
 *
 * Hosts a TextureView overlay inside MainActivity's root FrameLayout above the WebView and drives a
 * single CompositionPlayer via the SFNative JS bridge. Supports paused-state scrubbing, composition
 * rebuild timing and frame timing diagnostics. UI-thread confined; JS bridge calls post to main.
 */
class WorkbenchPreviewController(
    private val activity: MainActivity,
    private val root: FrameLayout,
    private val container: AppContainer,
) {
    private val mainHandler = Handler(Looper.getMainLooper())
    private val buildExecutor = Executors.newSingleThreadExecutor()

    private var overlay: TextureView? = null
    private var overlayParams: FrameLayout.LayoutParams? = null
    private var videoSurface: Surface? = null
    private var surfaceReady = false
    private var player: CompositionPlayer? = null
    private var attached = false
    private var generation = 0
    private var scrubbingDesired = true
    private var currentProjectId = ""
    @Volatile private var currentDraftId: String? = null

    @Volatile private var positionMs = 0L
    @Volatile private var positionSampledAt = 0L
    @Volatile private var durationMs = 0L
    @Volatile private var playbackState = Player.STATE_IDLE
    @Volatile private var playing = false
    @Volatile private var lastFramePtsMs = -1L
    @Volatile private var frameCount = 0
    @Volatile private var lastError: String? = null
    @Volatile private var width = 0
    @Volatile private var height = 0
    @Volatile private var currentLabel = ""
    @Volatile private var currentBuildMs = -1L
    @Volatile private var currentSetCompositionMs = -1L
    @Volatile private var currentPrepareMs = -1L
    @Volatile private var currentSeekCallMs = -1L
    @Volatile private var currentReadyMs = -1L
    @Volatile private var currentFirstFrameMs = -1L
    @Volatile private var currentStartMs = -1L
    @Volatile private var currentRect = ""
    @Volatile private var lastSeekRequestedMs = -1L
    @Volatile private var lastSeekLatencyMs = -1L
    @Volatile private var lastSeekResultPtsMs = -1L
    private val history = ArrayList<String>()

    private var pendingStartAt = 0L
    private var pendingLabel = ""
    private var pendingReadyRecorded = false
    private var pendingFirstFrameRecorded = false
    private var pendingSeekRequestedMs = -1L
    private var pendingSeekAt = 0L
    private var pendingLoadAfterSurface: Triple<String, String?, Long>? = null

    // P11 preview transform gestures (single-finger drag + two-finger pinch/rotate).
    private var transformGesturesEnabled = false
    private var gestureTotalDxPx = 0f
    private var gestureTotalDyPx = 0f
    private var gestureLastX = 0f
    private var gestureLastY = 0f
    private var gestureMoved = false
    private var pinchStartDistance = 0f
    private var pinchStartAngle = 0f
    private var pinchScale = 1f
    private var pinchRotationDeg = 0f
    private var pinchActive = false
    private var pinchLastCentroidX = 0f
    private var pinchLastCentroidY = 0f

    private val statusTicker = object : Runnable {
        override fun run() {
            val p = player
            if (attached && p != null) {
                runCatching {
                    positionMs = p.currentPosition
                    positionSampledAt = SystemClock.elapsedRealtime()
                    val d = p.duration
                    if (d > 0 && d != C.TIME_UNSET) durationMs = d
                    playbackState = p.playbackState
                    playing = p.isPlaying
                }
                mainHandler.postDelayed(this, 80)
            }
        }
    }

    private val frameListener = VideoFrameMetadataListener { presentationTimeUs, _, _, _ ->
        val ptsMs = presentationTimeUs / 1000L
        lastFramePtsMs = ptsMs
        frameCount += 1
        val now = SystemClock.elapsedRealtime()
        val sincePending = if (pendingStartAt > 0L) now - pendingStartAt else -1L
        if (pendingSeekRequestedMs >= 0L && pendingSeekAt > 0L) {
            val latency = now - pendingSeekAt
            lastSeekLatencyMs = latency
            lastSeekResultPtsMs = ptsMs
            pendingSeekAt = 0L
            Log.i(TAG, "seek_result requested=$pendingSeekRequestedMs pts_ms=$ptsMs latency_ms=$latency frames=$frameCount")
        }
        if (!playing || frameCount <= 30 || frameCount % 30 == 0) {
            Log.i(TAG, "frame pts_ms=$ptsMs requested=$pendingSeekRequestedMs label=$pendingLabel since_set=$sincePending frames=$frameCount")
        }
        if (!pendingFirstFrameRecorded && pendingStartAt > 0L) {
            pendingFirstFrameRecorded = true
            val ms = now - pendingStartAt
            mainHandler.post {
                currentFirstFrameMs = ms
                logHistory("$pendingLabel:first_frame=${ms}ms")
            }
        }
    }

    private val playerListener = object : Player.Listener {
        override fun onPlaybackStateChanged(newState: Int) {
            playbackState = newState
            val now = SystemClock.elapsedRealtime()
            val elapsed = if (pendingStartAt > 0L) now - pendingStartAt else -1L
            Log.i(TAG, "state=${stateName(newState)} elapsed_ms=$elapsed label=$pendingLabel")
            if (newState == Player.STATE_READY && !pendingReadyRecorded && pendingStartAt > 0L) {
                pendingReadyRecorded = true
                currentReadyMs = elapsed
                logHistory("$pendingLabel:ready=${elapsed}ms")
            }
        }

        override fun onIsPlayingChanged(isPlaying: Boolean) {
            playing = isPlaying
            Log.i(TAG, "isPlaying=$isPlaying position=${player?.currentPosition} label=$pendingLabel")
        }

        override fun onRenderedFirstFrame() {
            Log.i(TAG, "rendered_first_frame pending_label=$pendingLabel")
        }

        override fun onVideoSizeChanged(videoSize: VideoSize) {
            Log.i(TAG, "video_size=${videoSize.width}x${videoSize.height}")
        }

        override fun onPlayerError(error: PlaybackException) {
            lastError = error.errorCodeName + " " + (error.message ?: "")
            Log.e(TAG, "player_error ${lastError}", error)
        }
    }

    private val surfaceListener = object : TextureView.SurfaceTextureListener {
        override fun onSurfaceTextureAvailable(surfaceTexture: SurfaceTexture, w: Int, h: Int) {
            runCatching {
                surfaceReady = true
                videoSurface?.release()
                videoSurface = Surface(surfaceTexture)
                bindSurface()
                Log.i(TAG, "surface_available view=${w}x${h} player=${player != null} pending=${pendingLoadAfterSurface != null}")
                val pending = pendingLoadAfterSurface
                if (pending != null && attached) {
                    pendingLoadAfterSurface = null
                    if (player == null) createPlayer()
                    loadComposition(pending.first, pending.second, pending.third, "attach")
                }
            }.onFailure { fail("surface_available", it) }
        }

        override fun onSurfaceTextureSizeChanged(surfaceTexture: SurfaceTexture, w: Int, h: Int) {
            Log.i(TAG, "surface_size_changed ${w}x${h}")
            bindSurface(w, h)
        }

        override fun onSurfaceTextureDestroyed(surfaceTexture: SurfaceTexture): Boolean {
            Log.i(TAG, "surface_destroyed")
            surfaceReady = false
            runCatching { player?.clearVideoSurface() }
            videoSurface?.release()
            videoSurface = null
            return true
        }

        override fun onSurfaceTextureUpdated(surfaceTexture: SurfaceTexture) {}
    }

    fun attachPreview(projectId: String, draftId: String, startPositionMs: Long, left: Double, top: Double, widthCss: Double, heightCss: Double) {
        if (projectId.isBlank() || projectId.length > 64) return
        mainHandler.post {
            runCatching {
                currentProjectId = projectId
                currentDraftId = draftId.trim().takeIf { it.isNotEmpty() }
                attached = true
                ensureOverlay()
                updateRect(left, top, widthCss, heightCss)
                if (player == null) createPlayer()
                val start = startPositionMs.coerceAtLeast(0L)
                if (surfaceReady) {
                    bindSurface()
                    loadComposition(projectId, currentDraftId, start, "attach")
                } else {
                    pendingLoadAfterSurface = Triple(projectId, currentDraftId, start)
                    Log.i(TAG, "waiting_for_surface label=attach")
                }
                mainHandler.removeCallbacks(statusTicker)
                mainHandler.post(statusTicker)
            }.onFailure { fail("attach", it) }
        }
    }

    fun updatePreviewRect(left: Double, top: Double, widthCss: Double, heightCss: Double) {
        mainHandler.post { updateRect(left, top, widthCss, heightCss) }
    }

    fun detachPreview() {
        mainHandler.post { releaseInternal() }
    }

    fun play() {
        mainHandler.post {
            val p = player ?: return@post
            runCatching {
                scrubbingDesired = false
                p.setScrubbingModeEnabled(false)
                p.play()
                positionMs = p.currentPosition
                positionSampledAt = SystemClock.elapsedRealtime()
                playing = p.isPlaying
                Log.i(TAG, "play_requested position=${p.currentPosition}")
            }.onFailure { fail("play", it) }
        }
    }

    fun pause() {
        mainHandler.post {
            val p = player ?: return@post
            runCatching {
                p.pause()
                positionMs = p.currentPosition
                positionSampledAt = SystemClock.elapsedRealtime()
                playing = p.isPlaying
                Log.i(TAG, "pause_requested position=${p.currentPosition}")
            }.onFailure { fail("pause", it) }
        }
    }

    fun seekTo(targetMs: Long) {
        val target = targetMs.coerceAtLeast(0L)
        mainHandler.post {
            val p = player ?: return@post
            runCatching {
                if (!scrubbingDesired) {
                    scrubbingDesired = true
                    p.setScrubbingModeEnabled(true)
                }
                lastSeekRequestedMs = target
                lastSeekLatencyMs = -1L
                lastSeekResultPtsMs = -1L
                pendingSeekRequestedMs = target
                pendingSeekAt = SystemClock.elapsedRealtime()
                val callStart = SystemClock.elapsedRealtime()
                p.seekTo(target)
                val callMs = SystemClock.elapsedRealtime() - callStart
                currentSeekCallMs = callMs
                positionMs = target
                Log.i(TAG, "seek_request ms=$target call_ms=$callMs state=${stateName(p.playbackState)}")
            }.onFailure { fail("seek", it) }
        }
    }

    fun setScrubbing(enabled: Boolean) {
        mainHandler.post {
            val p = player ?: return@post
            runCatching {
                scrubbingDesired = enabled
                p.setScrubbingModeEnabled(enabled)
                if (!enabled && pendingSeekRequestedMs >= 0L) {
                    val target = pendingSeekRequestedMs
                    p.seekTo(target)
                    Log.i(TAG, "scrub_end_final_seek ms=$target")
                }
                Log.i(TAG, "set_scrubbing enabled=$enabled")
            }.onFailure { fail("scrub", it) }
        }
    }

    fun rebuild(projectId: String, draftId: String, startPositionMs: Long) {
        if (projectId.isBlank() || projectId.length > 64) return
        mainHandler.post {
            runCatching {
                if (!attached) {
                    attached = true
                    ensureOverlay()
                }
                if (player == null) createPlayer()
                currentProjectId = projectId
                currentDraftId = draftId.trim().takeIf { it.isNotEmpty() }
                val start = startPositionMs.coerceAtLeast(0L)
                if (surfaceReady) {
                    bindSurface()
                    loadComposition(projectId, currentDraftId, start, "rebuild")
                } else {
                    pendingLoadAfterSurface = Triple(projectId, currentDraftId, start)
                    Log.i(TAG, "waiting_for_surface label=rebuild start=$start")
                }
            }.onFailure { fail("rebuild", it) }
        }
    }

    fun setTransformGestures(enabled: Boolean) {
        mainHandler.post {
            transformGesturesEnabled = enabled
            if (!enabled) resetGestureState()
            Log.i(TAG, "transform_gestures enabled=$enabled")
        }
    }

    private fun resetGestureState() {
        gestureTotalDxPx = 0f
        gestureTotalDyPx = 0f
        gestureLastX = 0f
        gestureLastY = 0f
        gestureMoved = false
        pinchStartDistance = 0f
        pinchStartAngle = 0f
        pinchScale = 1f
        pinchRotationDeg = 0f
        pinchActive = false
        pinchLastCentroidX = 0f
        pinchLastCentroidY = 0f
    }

    private fun handleTransformTouch(view: View, ev: MotionEvent): Boolean {
        if (!transformGesturesEnabled) return false
        val width = view.width.coerceAtLeast(1).toFloat()
        val height = view.height.coerceAtLeast(1).toFloat()
        when (ev.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                resetGestureState()
                gestureLastX = ev.x
                gestureLastY = ev.y
                return true
            }
            MotionEvent.ACTION_POINTER_DOWN -> {
                if (ev.pointerCount >= 2) {
                    val x0 = ev.getX(0); val y0 = ev.getY(0)
                    val x1 = ev.getX(1); val y1 = ev.getY(1)
                    val dist = hypot((x1 - x0).toDouble(), (y1 - y0).toDouble()).toFloat()
                    val angle = Math.toDegrees(atan2((y1 - y0).toDouble(), (x1 - x0).toDouble())).toFloat()
                    pinchStartDistance = dist.coerceAtLeast(1f)
                    pinchStartAngle = angle
                    pinchScale = 1f
                    pinchRotationDeg = 0f
                    pinchLastCentroidX = (x0 + x1) / 2f
                    pinchLastCentroidY = (y0 + y1) / 2f
                    pinchActive = true
                }
                return true
            }
            MotionEvent.ACTION_MOVE -> {
                if (ev.pointerCount >= 2) {
                    val x0 = ev.getX(0); val y0 = ev.getY(0)
                    val x1 = ev.getX(1); val y1 = ev.getY(1)
                    val dist = hypot((x1 - x0).toDouble(), (y1 - y0).toDouble()).toFloat()
                    val angle = Math.toDegrees(atan2((y1 - y0).toDouble(), (x1 - x0).toDouble())).toFloat()
                    if (!pinchActive) {
                        pinchStartDistance = dist.coerceAtLeast(1f)
                        pinchStartAngle = angle
                        pinchScale = 1f
                        pinchRotationDeg = 0f
                        pinchLastCentroidX = (x0 + x1) / 2f
                        pinchLastCentroidY = (y0 + y1) / 2f
                        pinchActive = true
                    }
                    val centroidX = (x0 + x1) / 2f
                    val centroidY = (y0 + y1) / 2f
                    gestureTotalDxPx += centroidX - pinchLastCentroidX
                    gestureTotalDyPx += centroidY - pinchLastCentroidY
                    pinchLastCentroidX = centroidX
                    pinchLastCentroidY = centroidY
                    pinchScale = (dist / pinchStartDistance.coerceAtLeast(1f)).coerceIn(0.05f, 20f)
                    pinchRotationDeg = angle - pinchStartAngle
                    if (kotlin.math.abs(gestureTotalDxPx) > 2f || kotlin.math.abs(gestureTotalDyPx) > 2f ||
                        kotlin.math.abs(pinchScale - 1f) > 0.002f || kotlin.math.abs(pinchRotationDeg) > 0.05f
                    ) {
                        gestureMoved = true
                    }
                } else {
                    val dx = ev.x - gestureLastX
                    val dy = ev.y - gestureLastY
                    gestureTotalDxPx += dx
                    gestureTotalDyPx += dy
                    gestureLastX = ev.x
                    gestureLastY = ev.y
                    if (kotlin.math.abs(gestureTotalDxPx) > 2f || kotlin.math.abs(gestureTotalDyPx) > 2f) {
                        gestureMoved = true
                    }
                }
                return true
            }
            MotionEvent.ACTION_POINTER_UP -> {
                if (ev.pointerCount >= 2) {
                    val lifted = ev.actionIndex
                    val keep = if (lifted == 0) 1 else 0
                    if (keep < ev.pointerCount) {
                        gestureLastX = ev.getX(keep)
                        gestureLastY = ev.getY(keep)
                    }
                }
                return true
            }
            MotionEvent.ACTION_UP -> {
                if (gestureMoved) {
                    val detail = buildJsonObject {
                        put("phase", "end")
                        put("dx", gestureTotalDxPx / width)
                        put("dy", gestureTotalDyPx / height)
                        put("scale", pinchScale.toDouble())
                        put("rotation", pinchRotationDeg.toDouble())
                    }.toString()
                    activity.dispatchPreviewTransformEvent(detail)
                    Log.i(
                        TAG,
                        "transform_gesture dx=${gestureTotalDxPx / width} dy=${gestureTotalDyPx / height} " +
                            "scale=${pinchScale} rotation=${pinchRotationDeg}",
                    )
                }
                resetGestureState()
                return true
            }
            MotionEvent.ACTION_CANCEL -> {
                runCatching {
                    activity.dispatchPreviewTransformEvent(buildJsonObject { put("phase", "cancel") }.toString())
                }
                resetGestureState()
                return true
            }
        }
        return true
    }

    fun getState(): String {
        return runCatching {
            buildJsonObject {
                put("attached", attached)
                put("projectId", currentProjectId)
                put("draftId", currentDraftId?.let { JsonPrimitive(it) } ?: JsonNull)
                put("label", currentLabel)
                put("state", playbackState)
                put("stateName", stateName(playbackState))
                put("isPlaying", playing)
                put("positionMs", positionMs)
                // Age of the cached position; JS adds it back while playing to anchor its 60fps
                // timeline extrapolation without waiting for the next ticker sample.
                val ageMs = if (playing && positionSampledAt > 0L) {
                    (SystemClock.elapsedRealtime() - positionSampledAt).coerceIn(0L, 500L)
                } else 0L
                put("positionAgeMs", ageMs)
                put("durationMs", durationMs)
                put("lastFramePtsMs", lastFramePtsMs)
                put("frameCount", frameCount)
                put("width", width)
                put("height", height)
                put("rect", currentRect)
                put("surfaceReady", surfaceReady)
                put("scrubbing", scrubbingDesired)
                put("buildMs", currentBuildMs)
                put("setCompositionMs", currentSetCompositionMs)
                put("prepareMs", currentPrepareMs)
                put("seekCallMs", currentSeekCallMs)
                put("readyMs", currentReadyMs)
                put("firstFrameMs", currentFirstFrameMs)
                put("startMs", currentStartMs)
                put("lastSeekRequestedMs", lastSeekRequestedMs)
                put("lastSeekLatencyMs", lastSeekLatencyMs)
                put("lastSeekResultPtsMs", lastSeekResultPtsMs)
                put("error", lastError?.let { JsonPrimitive(it) } ?: JsonNull)
                put("history", JsonArray(history.map { JsonPrimitive(it) }))
            }.toString()
        }.getOrElse { "{\"error\":\"state_failed\"}" }
    }

    fun onStop() {
        mainHandler.post { runCatching { player?.pause() } }
    }

    fun destroy() {
        releaseInternal()
        runCatching { buildExecutor.shutdownNow() }
    }

    // --- internal (main thread) ---------------------------------------------------------------

    private fun ensureOverlay() {
        if (overlay != null) return
        val view = TextureView(activity).apply {
            isClickable = false
            isFocusable = false
            setOnTouchListener { v, event -> handleTransformTouch(v, event) }
            surfaceTextureListener = surfaceListener
        }
        val params = FrameLayout.LayoutParams(1, 1).apply {
            gravity = Gravity.TOP or Gravity.START
        }
        root.addView(view, params)
        overlay = view
        overlayParams = params
        Log.i(TAG, "overlay_created root=${root.width}x${root.height} children=${root.childCount}")
    }

    private fun updateRect(left: Double, top: Double, widthCss: Double, heightCss: Double) {
        val view = overlay ?: return
        val density = activity.resources.displayMetrics.density
        val rootWidth = (root.width - root.paddingLeft - root.paddingRight).coerceAtLeast(1)
        val rootHeight = (root.height - root.paddingTop - root.paddingBottom).coerceAtLeast(1)
        val l = (left * density).toInt().coerceIn(0, rootWidth - 1)
        val t = (top * density).toInt().coerceIn(0, rootHeight - 1)
        val w = (widthCss * density).toInt().coerceIn(1, rootWidth - l)
        val h = (heightCss * density).toInt().coerceIn(1, rootHeight - t)
        val params = overlayParams ?: (view.layoutParams as FrameLayout.LayoutParams)
        params.leftMargin = l
        params.topMargin = t
        params.width = w
        params.height = h
        view.layoutParams = params
        view.requestLayout()
        view.post { if (overlay === view) bindSurface() }
        currentRect = "$l,$t,$w,$h"
        Log.i(TAG, "overlay_rect css=$left,$top,$widthCss,$heightCss px=$currentRect density=$density root=${root.width}x${root.height} pad=${root.paddingLeft},${root.paddingTop}")
    }

    private fun createPlayer() {
        val p = CompositionPlayer.Builder(activity.applicationContext).build()
        p.addListener(playerListener)
        p.setVideoFrameMetadataListener(frameListener)
        p.setScrubbingModeEnabled(true)
        scrubbingDesired = true
        player = p
        bindSurface()
        Log.i(TAG, "player_created surfaceReady=$surfaceReady")
    }

    private fun bindSurface(sizeW: Int? = null, sizeH: Int? = null) {
        val p = player ?: return
        val s = videoSurface ?: return
        val vw = sizeW?.takeIf { it > 0 } ?: overlay?.width?.takeIf { it > 0 } ?: 1280
        val vh = sizeH?.takeIf { it > 0 } ?: overlay?.height?.takeIf { it > 0 } ?: 720
        runCatching {
            p.setVideoSurface(s, Size(vw, vh))
            Log.i(TAG, "video_surface_bound size=${vw}x${vh}")
        }.onFailure { fail("bind_surface", it) }
    }

    private fun loadComposition(projectId: String, draftId: String?, startMs: Long, label: String) {
        val gen = ++generation
        val t0 = SystemClock.elapsedRealtime()
        lastError = null
        currentLabel = label
        currentStartMs = startMs
        currentBuildMs = -1L
        currentSetCompositionMs = -1L
        currentPrepareMs = -1L
        currentReadyMs = -1L
        currentFirstFrameMs = -1L
        pendingFirstFrameRecorded = false
        pendingReadyRecorded = false
        pendingStartAt = 0L
        pendingLabel = label
        pendingSeekRequestedMs = startMs
        pendingSeekAt = 0L
        Log.i(TAG, "load_start label=$label project=$projectId start_ms=$startMs gen=$gen")
        buildExecutor.execute {
            try {
                val project = container.projects.getProject(projectId)
                    ?: throw IllegalStateException("项目不存在")
                val doc = if (draftId != null) {
                    container.editingDocuments.loadDraft(projectId, draftId)
                        ?: throw IllegalStateException("草稿不存在或已失效")
                } else {
                    container.editingDocuments.loadSynced(projectId)
                        ?: throw IllegalStateException("无法读取时间线")
                }
                val built = CompositionBuilder.buildProjectComposition(
                    container.paths,
                    container.renderAssets,
                    project,
                    doc,
                    false,
                    true,
                )
                val buildMs = SystemClock.elapsedRealtime() - t0
                val totalMs = EditingDocuments.sequenceDurationMs(doc).toLong()
                mainHandler.post {
                    if (!attached || gen != generation) return@post
                    applyComposition(built, startMs, totalMs, buildMs, label)
                }
            } catch (e: Exception) {
                val buildMs = SystemClock.elapsedRealtime() - t0
                Log.e(TAG, "load_failed label=$label build_ms=$buildMs ${e.message}", e)
                mainHandler.post {
                    if (gen == generation) fail("build:$label", e)
                }
            }
        }
    }

    private fun applyComposition(
        built: BuiltComposition,
        startMs: Long,
        totalMs: Long,
        buildMs: Long,
        label: String,
    ) {
        val p = player ?: return
        val resumePlay = p.playWhenReady
        width = built.width
        height = built.height
        durationMs = totalMs
        currentBuildMs = buildMs
        val tCall = SystemClock.elapsedRealtime()
        try {
            p.setComposition(built.composition, startMs)
            val callMs = SystemClock.elapsedRealtime() - tCall
            currentSetCompositionMs = callMs
            val tPrepare = SystemClock.elapsedRealtime()
            if (p.playbackState == Player.STATE_IDLE) {
                p.prepare()
            }
            val prepareMs = SystemClock.elapsedRealtime() - tPrepare
            currentPrepareMs = prepareMs
            pendingStartAt = tCall
            pendingLabel = label
            pendingReadyRecorded = false
            pendingFirstFrameRecorded = false
            p.seekTo(startMs)
            pendingSeekRequestedMs = startMs
            pendingSeekAt = SystemClock.elapsedRealtime()
            lastSeekRequestedMs = startMs
            lastSeekLatencyMs = -1L
            lastSeekResultPtsMs = -1L
            if (resumePlay) {
                scrubbingDesired = false
                p.setScrubbingModeEnabled(false)
                p.play()
            }
            Log.i(TAG, "apply_done label=$label build_ms=$buildMs setComposition_ms=$callMs prepare_ms=$prepareMs start_ms=$startMs size=${built.width}x${built.height} clips=${built.clipCount} subs=${built.subtitleCount} warnings=${built.warnings.size}")
            logHistory("$label:build=${buildMs}ms,setComposition=${callMs}ms,prepare=${prepareMs}ms,start=$startMs")
        } catch (e: Exception) {
            fail("apply:$label", e)
        }
    }

    private fun fail(stage: String, error: Throwable) {
        lastError = "$stage: " + (error.message ?: error.javaClass.simpleName)
        Log.e(TAG, "fail $lastError", error)
        logHistory("FAIL:$lastError")
    }

    private fun logHistory(entry: String) {
        synchronized(history) {
            history.add(entry)
            while (history.size > 40) history.removeAt(0)
        }
    }

    private fun releaseInternal() {
        attached = false
        generation += 1
        pendingLoadAfterSurface = null
        mainHandler.removeCallbacks(statusTicker)
        val p = player
        player = null
        if (p != null) {
            runCatching { p.pause() }
            runCatching { p.clearVideoSurface() }
            runCatching { p.release() }
        }
        surfaceReady = false
        runCatching { videoSurface?.release() }
        videoSurface = null
        val view = overlay
        overlay = null
        overlayParams = null
        if (view != null) {
            runCatching { (view.parent as? android.view.ViewGroup)?.removeView(view) }
        }
        playbackState = Player.STATE_IDLE
        playing = false
        positionMs = 0L
        positionSampledAt = 0L
        lastFramePtsMs = -1L
        Log.i(TAG, "preview_released")
    }

    private fun stateName(state: Int): String = when (state) {
        Player.STATE_IDLE -> "IDLE"
        Player.STATE_BUFFERING -> "BUFFERING"
        Player.STATE_READY -> "READY"
        Player.STATE_ENDED -> "ENDED"
        else -> "STATE_$state"
    }

    companion object {
        private const val TAG = "StoryForgePreviewProbe"
    }
}
