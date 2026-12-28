package com.storyforge.lite.render

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.SurfaceView
import android.view.ViewGroup
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.util.Log
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.transformer.CompositionPlayer
import com.storyforge.lite.StoryForgeApp
import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.core.TimeUtil
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File

/**
 * Native preview + CompositionPlayer compatibility self-check activity.
 * mode=preview : plays the project timeline composition (bgm/subtitles controlled by extras).
 * mode=check   : plays the bundled synthetic composition (2 trimmed clips + image + BGM + subtitle)
 *                and records the result into files/storyforge/p4check_result.json.
 */
class PreviewActivity : Activity() {
    private var player: CompositionPlayer? = null
    private lateinit var surfaceView: SurfaceView
    private lateinit var infoText: TextView
    private lateinit var statusText: TextView
    private lateinit var playButton: Button
    private var mode = "preview"
    private var projectId = ""
    private var bgmEnabled = true
    private var targetWidth = 1280
    private var targetHeight = 720
    private var checkRecorded = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        mode = intent.getStringExtra(EXTRA_MODE) ?: "preview"
        projectId = intent.getStringExtra(EXTRA_PROJECT_ID) ?: ""
        bgmEnabled = intent.getBooleanExtra(EXTRA_BGM, true)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#0F1115"))
            setPadding(dp(14), dp(14), dp(14), dp(14))
        }
        infoText = TextView(this).apply {
            setTextColor(Color.parseColor("#E8E4DA"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            text = if (mode == "check") "P4 播放兼容性自检" else "时间线预览"
        }
        root.addView(infoText)
        val stage = FrameLayout(this).apply {
            setBackgroundColor(Color.BLACK)
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f).apply {
                topMargin = dp(10)
                bottomMargin = dp(10)
            }
        }
        surfaceView = SurfaceView(this)
        stage.addView(surfaceView, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        root.addView(stage)
        statusText = TextView(this).apply {
            setTextColor(Color.parseColor("#B8B4AA"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            text = "准备中…"
        }
        root.addView(statusText)
        val controls = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(10)
            }
        }
        playButton = Button(this).apply {
            text = "暂停"
            setOnClickListener {
                val current = player ?: return@setOnClickListener
                if (current.isPlaying) {
                    current.pause()
                } else {
                    if (current.playbackState == Player.STATE_ENDED) current.seekTo(0)
                    current.play()
                }
                updatePlayLabel()
            }
        }
        controls.addView(playButton, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        val replay = Button(this).apply {
            text = "重播"
            setOnClickListener {
                val current = player ?: return@setOnClickListener
                current.seekTo(0)
                current.play()
                updatePlayLabel()
            }
        }
        controls.addView(replay, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        val close = Button(this).apply {
            text = "关闭"
            setOnClickListener { finish() }
        }
        controls.addView(close, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        root.addView(controls)
        setContentView(root)

        val container = (application as StoryForgeApp).container
        val built = try {
            if (mode == "check") {
                CompositionBuilder.buildCompatComposition(container.renderAssets)
            } else {
                val project = container.projects.getProject(projectId)
                    ?: throw IllegalStateException("项目不存在")
                val doc = container.editingDocuments.loadSynced(projectId)
                    ?: throw IllegalStateException("无法读取时间线")
                CompositionBuilder.buildProjectComposition(container.paths, container.renderAssets, project, doc, bgmEnabled, true)
            }
        } catch (error: Exception) {
            showFatal(error.message ?: "生成预览失败")
            return
        }
        targetWidth = built.width
        targetHeight = built.height
        val device = Build.MANUFACTURER + " " + Build.MODEL
        if (mode == "check") {
            infoText.text = "P4 播放兼容性自检\n机型：$device\nAndroid ${Build.VERSION.RELEASE}（API ${Build.VERSION.SDK_INT}）\n画布：${targetWidth}×${targetHeight}\n素材：两段裁切拼接 + 图片 + BGM 混音 + 字幕叠加"
        } else {
            infoText.text = "时间线预览 · $projectId\n画布：${targetWidth}×${targetHeight}" + (if (bgmEnabled) " · 含内置 BGM" else "") + "\n${built.clipCount} 个片段 · ${built.subtitleCount} 条字幕"
        }
        val compositionPlayer = try {
            CompositionPlayer.Builder(this).build()
        } catch (error: Exception) {
            showFatal("播放器初始化失败：" + (error.message ?: error.javaClass.simpleName))
            return
        }
        player = compositionPlayer
        compositionPlayer.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                statusText.text = when (playbackState) {
                    Player.STATE_IDLE -> "空闲"
                    Player.STATE_BUFFERING -> "缓冲中…"
                    Player.STATE_READY -> if (compositionPlayer.isPlaying) "播放中" else "已就绪，点击播放"
                    Player.STATE_ENDED -> "播放结束"
                    else -> "状态 $playbackState"
                }
                updatePlayLabel()
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                if (isPlaying) {
                    statusText.text = "播放中"
                    recordCheckSuccess()
                }
                updatePlayLabel()
            }

            override fun onPlayerError(error: PlaybackException) {
                val message = "预览失败：" + error.errorCodeName + " " + (error.message ?: "")
                statusText.text = message
                Log.e(TAG, message, error)
                recordCheckFailure(message)
            }
        })
        compositionPlayer.setVideoSurfaceView(surfaceView)
        try {
            compositionPlayer.setComposition(built.composition)
            compositionPlayer.prepare()
            compositionPlayer.play()
        } catch (error: Exception) {
            statusText.text = "预览失败：" + (error.message ?: error.javaClass.simpleName)
            Log.e(TAG, "Preview start failed", error)
            recordCheckFailure(statusText.text.toString())
            return
        }
        Log.i(TAG, "Preview started mode=$mode project=$projectId size=${targetWidth}x${targetHeight} clips=${built.clipCount} subtitles=${built.subtitleCount} bgm=$bgmEnabled")
    }

    private fun updatePlayLabel() {
        val current = player ?: return
        playButton.text = if (current.isPlaying) "暂停" else if (current.playbackState == Player.STATE_ENDED) "重播" else "播放"
    }

    private fun showFatal(message: String) {
        statusText.text = message
        infoText.append("\n结果：失败")
        Log.e(TAG, "Preview fatal: $message")
        recordCheckFailure(message)
    }

    private fun recordCheckSuccess() {
        if (mode != "check" || checkRecorded) return
        checkRecorded = true
        val device = Build.MANUFACTURER + " " + Build.MODEL
        writeCheckResult(true, null, device)
        statusText.text = "自检通过：CompositionPlayer 正常播放"
        Log.i(TAG, "compat_check ok device=\"$device\" sdk=${Build.VERSION.SDK_INT} size=${targetWidth}x${targetHeight}")
    }

    private fun recordCheckFailure(message: String) {
        if (mode != "check" || checkRecorded) return
        checkRecorded = true
        val device = Build.MANUFACTURER + " " + Build.MODEL
        writeCheckResult(false, message, device)
        Log.e(TAG, "compat_check failed device=\"$device\" sdk=${Build.VERSION.SDK_INT} error=$message")
    }

    private fun writeCheckResult(ok: Boolean, error: String?, device: String) {
        val container = (application as StoryForgeApp).container
        val payload: JsonObject = buildJsonObject {
            put("ok", ok)
            put("device", device)
            put("manufacturer", Build.MANUFACTURER)
            put("model", Build.MODEL)
            put("sdk", Build.VERSION.SDK_INT)
            put("release", Build.VERSION.RELEASE)
            put("width", targetWidth)
            put("height", targetHeight)
            put("error", error?.let { JsonPrimitive(it.take(400)) } ?: kotlinx.serialization.json.JsonNull)
            put("at", TimeUtil.nowIso())
        }
        runCatching {
            val file = File(container.paths.dataDir, "p4check_result.json")
            AnalysisJson.writeAtomically(file, payload.toString().toByteArray(Charsets.UTF_8))
        }
    }

    override fun onStop() {
        runCatching { player?.pause() }
        super.onStop()
    }

    override fun onDestroy() {
        val current = player
        player = null
        if (current != null) {
            runCatching { current.clearVideoSurfaceView(surfaceView) }
            runCatching { current.release() }
        }
        super.onDestroy()
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    companion object {
        private const val TAG = "StoryForgePreview"
        private const val EXTRA_MODE = "mode"
        private const val EXTRA_PROJECT_ID = "project_id"
        private const val EXTRA_BGM = "bgm"

        fun previewIntent(context: Context, projectId: String, bgmEnabled: Boolean): Intent =
            Intent(context, PreviewActivity::class.java).apply {
                putExtra(EXTRA_MODE, "preview")
                putExtra(EXTRA_PROJECT_ID, projectId)
                putExtra(EXTRA_BGM, bgmEnabled)
            }

        fun checkIntent(context: Context): Intent =
            Intent(context, PreviewActivity::class.java).apply {
                putExtra(EXTRA_MODE, "check")
            }
    }
}
