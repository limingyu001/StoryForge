package com.storyforge.lite.audio

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioRecordingConfiguration
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.core.content.ContextCompat
import com.storyforge.lite.data.StoryForgePaths
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.security.SecureRandom

/**
 * P16 native recording controller (process-scoped, owned by AppContainer).
 *
 * Captures 48 kHz / 16-bit PCM / mono audio on a dedicated thread with AudioRecord and writes a
 * WAV file under <filesDir>/storyforge/tmp/recordings/rec_<12hex>.wav. The 44-byte header is
 * patched with the final RIFF/data sizes on a clean stop (and on interruption); cancelled or
 * failed captures delete their temp file. The local server reads that exact path for preview/save.
 *
 * Runtime state is guarded by [lock]; lifecycle transitions (start/stop/cancel) are serialized on
 * the controller monitor. The capture thread never takes the controller monitor, so stop() and
 * cancel() can safely join it while holding it.
 */
class RecordingController(
    context: Context,
    private val paths: StoryForgePaths,
) {
    private val appContext: Context = context.applicationContext
    private val lock = Any()
    private val random = SecureRandom()
    private val audioManager: AudioManager? = appContext.getSystemService(AudioManager::class.java)

    private var state: String = STATE_IDLE
    private var recordingId: String? = null
    private var tempFile: File? = null
    private var elapsedMs: Long = 0L
    private var durationMs: Long = 0L
    private var level: Double = 0.0
    private val peaks = ArrayDeque<Double>()
    private var sizeBytes: Long = 0L
    private var error: String? = null
    private var warning: String? = null

    @Volatile
    private var permission: String = PERMISSION_UNKNOWN

    @Volatile
    private var canAskAgain: Boolean = true

    @Volatile
    private var activeSession: CaptureSession? = null

    @Volatile
    private var captureThread: Thread? = null

    /** True between markStartRequested() and the foreground service actually opening the mic. */
    @Volatile
    private var startPending: Boolean = false

    @Volatile
    private var stateListener: ((String) -> Unit)? = null

    /** Per-capture flags so a stale thread can never observe the next take's stop flags. */
    private class CaptureSession(val id: String, val file: File) {
        @Volatile var userStopRequested: Boolean = false
        @Volatile var interruptStopRequested: Boolean = false
        @Volatile var cancelRequested: Boolean = false
        @Volatile var record: AudioRecord? = null
    }

    private data class StateSnapshot(
        val state: String,
        val recordingId: String?,
        val elapsedMs: Long,
        val durationMs: Long,
        val level: Double,
        val peaks: List<Double>,
        val sizeBytes: Long,
        val error: String?,
        val warning: String?,
        val permission: String,
        val canAskAgain: Boolean,
    )

    /** System interruption callback: phone calls or another client silencing our capture. */
    private val recordingCallback = object : AudioManager.AudioRecordingCallback() {
        override fun onRecordingConfigChanged(configs: MutableList<AudioRecordingConfiguration>?) {
            handleRecordingConfigChanged(configs)
        }
    }

    init {
        runCatching { paths.recordingsTmpDir.mkdirs() }
        runCatching { cleanupOrphanFiles() }
            .onFailure { Log.w(TAG, "Unable to clean recording temp files: " + it.message) }
        runCatching {
            audioManager?.registerAudioRecordingCallback(recordingCallback, Handler(Looper.getMainLooper()))
        }.onFailure { Log.w(TAG, "registerAudioRecordingCallback failed: " + it.message) }
    }

    // --- Public state / permission ------------------------------------------------------------

    /** Thread-safe state snapshot serialized for the SFNative bridge. */
    fun getStateJson(): String = runCatching {
        val snap = snapshot()
        buildJsonObject {
            put("state", snap.state)
            put("recording_id", snap.recordingId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("elapsed_ms", snap.elapsedMs)
            put("duration_ms", snap.durationMs)
            put("level", snap.level)
            put("peaks", JsonArray(snap.peaks.map { JsonPrimitive(it) }))
            put("size_bytes", snap.sizeBytes)
            put("sample_rate", SAMPLE_RATE)
            put("channels", CHANNELS)
            put("max_duration_ms", MAX_DURATION_MS)
            put("error", snap.error?.let { JsonPrimitive(it) } ?: JsonNull)
            put("warning", snap.warning?.let { JsonPrimitive(it) } ?: JsonNull)
            put("permission", snap.permission)
            put("can_ask_again", snap.canAskAgain)
        }.toString()
    }.getOrElse { "{\"state\":\"error\",\"error\":\"录音状态读取失败\"}" }

    fun currentState(): String = synchronized(lock) { state }

    /** True while an AudioRecord capture thread is active (does not include a pending start). */
    fun hasActiveCapture(): Boolean = activeSession != null

    fun setStateListener(listener: ((String) -> Unit)?) {
        stateListener = listener
    }

    fun clearStateListener(listener: ((String) -> Unit)?) {
        if (stateListener === listener) stateListener = null
    }

    /** Temp file for a validated recording id; the server previews/saves this exact path. */
    fun tempFileFor(recordingId: String): File? {
        if (!isValidRecordingId(recordingId)) return null
        return File(paths.recordingsTmpDir, recordingId + ".wav")
    }

    /** Called from MainActivity onResume / permission result with the live permission snapshot. */
    fun updatePermission(granted: Boolean, canAskAgain: Boolean) {
        val previous = permission
        permission = when {
            granted -> PERMISSION_GRANTED
            canAskAgain -> PERMISSION_DENIED
            else -> PERMISSION_PERMANENTLY_DENIED
        }
        this.canAskAgain = if (granted) true else canAskAgain
        if (granted && previous != PERMISSION_GRANTED) {
            var changed = false
            synchronized(lock) {
                if (state == STATE_PERMISSION_DENIED && activeSession == null) {
                    resetTakeLocked()
                    state = STATE_IDLE
                    error = null
                    warning = null
                    changed = true
                }
            }
            if (changed) notifyStateChanged(STATE_IDLE)
        }
    }

    // --- Lifecycle ----------------------------------------------------------------------------

    /**
     * Marks a fresh recording as requested (state -> starting) so the JS bridge sees the
     * transition synchronously. The microphone is only opened by the foreground service through
     * [startIfPending] after startForeground().
     */
    @Synchronized
    fun markStartRequested(): String {
        if (!hasMicPermission()) {
            enterPermissionDenied(canAskAgain)
            return getStateJson()
        }
        permission = PERMISSION_GRANTED
        canAskAgain = true
        var changed = false
        synchronized(lock) {
            if (!isActiveCaptureLocked()) {
                discardTakeFileLocked()
                resetTakeLocked()
                startPending = true
                state = STATE_STARTING
                error = null
                warning = null
                changed = true
            }
        }
        if (changed) notifyStateChanged(STATE_STARTING)
        return getStateJson()
    }

    /** Direct start; discards any previous unsaved take. Idempotent while already recording. */
    @Synchronized
    fun start(): String {
        if (!hasMicPermission()) {
            enterPermissionDenied(canAskAgain)
            return getStateJson()
        }
        permission = PERMISSION_GRANTED
        canAskAgain = true
        val alreadyActive = synchronized(lock) {
            if (isActiveCaptureLocked()) {
                true
            } else {
                startPending = true
                false
            }
        }
        if (alreadyActive) return getStateJson()
        return startCaptureLocked()
    }

    /**
     * Called by RecordingService.onStartCommand after startForeground(). Starts the pending take
     * requested by markStartRequested(); no-op when already active or when the pending start was
     * cancelled before the service came up.
     */
    @Synchronized
    fun startIfPending(): String {
        var shouldStart = false
        val alreadyActive = synchronized(lock) {
            if (isActiveCaptureLocked()) {
                true
            } else {
                if (startPending) shouldStart = true
                startPending = false
                false
            }
        }
        if (alreadyActive || !shouldStart) return getStateJson()
        if (!hasMicPermission()) {
            enterPermissionDenied(canAskAgain)
            return getStateJson()
        }
        permission = PERMISSION_GRANTED
        canAskAgain = true
        return startCaptureLocked()
    }

    /**
     * Stops the active capture, joins the capture thread (which patches the WAV header and keeps
     * the temp file), and returns the resulting state JSON. Also clears a pending start that never
     * reached the microphone. Stopped/error takes are left untouched.
     */
    @Synchronized
    fun stop(): String {
        val session = activeSession
        if (session != null) {
            session.userStopRequested = true
            joinCaptureThread(session)
            return getStateJson()
        }
        var changed = false
        synchronized(lock) {
            if (state == STATE_STARTING) {
                startPending = false
                discardTakeFileLocked()
                resetTakeLocked()
                state = STATE_IDLE
                error = null
                warning = null
                changed = true
            }
        }
        if (changed) notifyStateChanged(STATE_IDLE)
        return getStateJson()
    }

    /**
     * Cancels the active take (recordingId empty or matching it) by stopping and deleting its temp
     * file, or deletes a temp file for a validated recording id. Empty id also clears the current
     * stopped take / pending state. Always returns to idle with the microphone released.
     */
    @Synchronized
    fun cancel(recordingId: String): String {
        val raw = recordingId.trim()
        if (raw.isNotEmpty() && !isValidRecordingId(raw)) return getStateJson()

        val session = activeSession
        if (session != null) {
            if (raw.isEmpty() || raw == session.id) {
                session.cancelRequested = true
                session.userStopRequested = true
                joinCaptureThread(session)
                var changed = false
                synchronized(lock) {
                    if (this.recordingId == session.id) {
                        // Capture thread did not finalize in time: enforce idle and clean up here.
                        if (activeSession === session) activeSession = null
                        captureThread = null
                        runCatching { session.file.delete() }
                        resetTakeLocked()
                        startPending = false
                        state = STATE_IDLE
                        error = null
                        warning = null
                        changed = true
                    }
                }
                if (changed) notifyStateChanged(STATE_IDLE)
                return getStateJson()
            }
            // Different id while a take is active: only remove that stale temp file.
            tempFileFor(raw)?.let { runCatching { it.delete() } }
            return getStateJson()
        }

        var changed = false
        synchronized(lock) {
            val currentId = this.recordingId
            val targetId = if (raw.isEmpty()) currentId else raw
            if (targetId != null && isValidRecordingId(targetId)) {
                tempFileFor(targetId)?.let { runCatching { it.delete() } }
                if (targetId == currentId) {
                    startPending = false
                    resetTakeLocked()
                    state = STATE_IDLE
                    error = null
                    warning = null
                    changed = true
                }
            } else if (raw.isEmpty() && currentId == null && state != STATE_IDLE) {
                startPending = false
                discardTakeFileLocked()
                resetTakeLocked()
                state = STATE_IDLE
                error = null
                warning = null
                changed = true
            }
        }
        if (changed) notifyStateChanged(STATE_IDLE)
        return getStateJson()
    }

    // --- Permission transitions from MainActivity --------------------------------------------

    @Synchronized
    fun onPermissionRequesting() {
        synchronized(lock) {
            if (isActiveCaptureLocked() || state == STATE_RECORDING) return
            startPending = false
            discardTakeFileLocked()
            resetTakeLocked()
            state = STATE_REQUESTING_PERMISSION
            error = null
            warning = null
        }
        notifyStateChanged(STATE_REQUESTING_PERMISSION)
    }

    @Synchronized
    fun onPermissionDenied(canAskAgain: Boolean) {
        enterPermissionDenied(canAskAgain)
    }

    @Synchronized
    fun onPermissionRequestFailed(message: String) {
        enterErrorIfInactive(message)
    }

    @Synchronized
    fun onServiceStartFailed(message: String) {
        enterErrorIfInactive(message)
    }

    private fun enterPermissionDenied(canAskAgain: Boolean) {
        permission = if (canAskAgain) PERMISSION_DENIED else PERMISSION_PERMANENTLY_DENIED
        this.canAskAgain = canAskAgain
        var changed = false
        synchronized(lock) {
            startPending = false
            if (activeSession == null && state != STATE_RECORDING) {
                discardTakeFileLocked()
                resetTakeLocked()
                state = STATE_PERMISSION_DENIED
                error = "未授予麦克风权限，无法录音"
                warning = null
                changed = true
            }
        }
        if (changed) notifyStateChanged(STATE_PERMISSION_DENIED)
    }

    private fun enterErrorIfInactive(message: String) {
        var changed = false
        synchronized(lock) {
            startPending = false
            if (!isActiveCaptureLocked() && state != STATE_RECORDING) {
                discardTakeFileLocked()
                resetTakeLocked()
                state = STATE_ERROR
                error = message
                warning = null
                changed = true
            }
        }
        if (changed) notifyStateChanged(STATE_ERROR)
    }

    // --- Capture ------------------------------------------------------------------------------

    /** Creates the temp WAV, launches the capture thread and leaves state at starting. */
    private fun startCaptureLocked(): String {
        var createdSession: CaptureSession? = null
        var threadToStart: Thread? = null
        var headerError: String? = null
        synchronized(lock) {
            if (isActiveCaptureLocked()) return getStateJson()
            startPending = false
            discardTakeFileLocked()
            cleanupOrphanFilesLocked()
            val dir = paths.recordingsTmpDir
            if (!dir.exists()) dir.mkdirs()

            var newId: String? = null
            var newFile: File? = null
            var attempts = 0
            while (attempts < 8) {
                val candidateId = generateRecordingId()
                val candidateFile = File(dir, candidateId + ".wav")
                if (!candidateFile.exists()) {
                    newId = candidateId
                    newFile = candidateFile
                    break
                }
                attempts++
            }

            val chosenId = newId
            val chosenFile = newFile
            if (chosenId == null || chosenFile == null) {
                resetTakeLocked()
                state = STATE_ERROR
                error = "无法创建录音文件，请检查存储空间"
                warning = null
                headerError = error
            } else {
                val headerWritten = runCatching {
                    RandomAccessFile(chosenFile, "rw").use { raf ->
                        raf.setLength(0)
                        raf.write(wavHeader(0))
                    }
                    true
                }.getOrElse {
                    Log.w(TAG, "Unable to create recording temp file: " + it.message)
                    false
                }
                if (!headerWritten) {
                    runCatching { chosenFile.delete() }
                    resetTakeLocked()
                    state = STATE_ERROR
                    error = "无法创建录音文件，请检查存储空间"
                    warning = null
                    headerError = error
                } else {
                    resetTakeLocked()
                    recordingId = chosenId
                    tempFile = chosenFile
                    sizeBytes = WAV_HEADER_SIZE.toLong()
                    state = STATE_STARTING
                    error = null
                    warning = null
                    val session = CaptureSession(chosenId, chosenFile)
                    activeSession = session
                    val thread = Thread({ captureLoop(session) }, "sf-recording-" + chosenId).apply {
                        isDaemon = true
                    }
                    captureThread = thread
                    createdSession = session
                    threadToStart = thread
                }
            }
        }

        val thread = threadToStart
        if (thread == null) {
            if (headerError != null) notifyStateChanged(STATE_ERROR)
            return getStateJson()
        }
        val started = runCatching {
            thread.start()
            true
        }.getOrElse {
            Log.w(TAG, "Unable to start recording thread: " + it.message)
            false
        }
        if (!started) {
            var changed = false
            synchronized(lock) {
                val session = createdSession
                if (session != null && activeSession === session) {
                    activeSession = null
                    captureThread = null
                    discardTakeFileLocked()
                    resetTakeLocked()
                    state = STATE_ERROR
                    error = "无法启动录音线程，请重试"
                    warning = null
                    changed = true
                }
            }
            if (changed) notifyStateChanged(STATE_ERROR)
        }
        return getStateJson()
    }

    @SuppressLint("MissingPermission")
    private fun captureLoop(session: CaptureSession) {
        val file = session.file
        var cause = STOP_CAUSE_USER
        var failureMessage: String? = null
        var dataBytes = 0L
        var record: AudioRecord? = null
        var raf: RandomAccessFile? = null
        try {
            val out = RandomAccessFile(file, "rw")
            raf = out
            out.seek(WAV_HEADER_SIZE.toLong())
            if (!session.userStopRequested && !session.interruptStopRequested && !session.cancelRequested) {
                val audioRecord = createAudioRecord()
                if (audioRecord == null) {
                    failureMessage = "无法初始化麦克风，请检查是否被其他应用占用"
                    cause = STOP_CAUSE_ERROR
                } else {
                    record = audioRecord
                    session.record = audioRecord
                    audioRecord.startRecording()
                    if (audioRecord.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                        failureMessage = "麦克风无法开始录音，请检查是否被其他应用占用"
                        cause = STOP_CAUSE_ERROR
                    } else {
                        var markedRecording = false
                        synchronized(lock) {
                            if (recordingId == session.id && state == STATE_STARTING) {
                                state = STATE_RECORDING
                                markedRecording = true
                            }
                        }
                        if (markedRecording) notifyStateChanged(STATE_RECORDING)

                        val buffer = ShortArray(CHUNK_SAMPLES)
                        val bytes = ByteArray(CHUNK_SAMPLES * BYTES_PER_SAMPLE)
                        var windowPeak = 0
                        var windowSamples = 0
                        var readError: String? = null

                        while (!session.userStopRequested && !session.interruptStopRequested && !session.cancelRequested) {
                            val read = audioRecord.read(buffer, 0, CHUNK_SAMPLES)
                            if (read < 0) {
                                readError = describeReadError(read)
                                break
                            }
                            if (read == 0) continue
                            val remainingBytes = MAX_PCM_BYTES - dataBytes
                            val samplesToWrite = minOf(read.toLong(), remainingBytes / BYTES_PER_SAMPLE).toInt()
                            if (samplesToWrite <= 0) {
                                cause = limitCauseFor(dataBytes)
                                break
                            }
                            var chunkPeak = 0
                            var completedPeak: Double? = null
                            var i = 0
                            while (i < samplesToWrite) {
                                val sample = buffer[i].toInt()
                                bytes[i * 2] = (sample and 0xFF).toByte()
                                bytes[i * 2 + 1] = ((sample shr 8) and 0xFF).toByte()
                                val magnitude = if (sample < 0) -sample else sample
                                if (magnitude > chunkPeak) chunkPeak = magnitude
                                if (magnitude > windowPeak) windowPeak = magnitude
                                windowSamples++
                                if (windowSamples >= PEAK_WINDOW_SAMPLES) {
                                    completedPeak = (windowPeak / 32768.0).coerceIn(0.0, 1.0)
                                    windowPeak = 0
                                    windowSamples = 0
                                }
                                i++
                            }
                            val writeBytes = samplesToWrite * BYTES_PER_SAMPLE
                            out.write(bytes, 0, writeBytes)
                            dataBytes += writeBytes.toLong()
                            val elapsed = durationMsForBytes(dataBytes)
                            val levelNow = (chunkPeak / 32768.0).coerceIn(0.0, 1.0)
                            updateProgress(session.id, elapsed, WAV_HEADER_SIZE + dataBytes, levelNow, completedPeak)
                            if (dataBytes >= MAX_PCM_BYTES) {
                                cause = limitCauseFor(dataBytes)
                                break
                            }
                        }
                        if (readError != null) {
                            failureMessage = readError
                            cause = STOP_CAUSE_ERROR
                        }
                    }
                }
            }
        } catch (e: SecurityException) {
            Log.w(TAG, "Recording permission error: " + e.message)
            failureMessage = "未授予麦克风权限，无法录音"
            cause = STOP_CAUSE_ERROR
        } catch (e: IOException) {
            Log.w(TAG, "Recording I/O error: " + e.message)
            failureMessage = "录音写入失败，请检查存储空间"
            cause = STOP_CAUSE_ERROR
        } catch (e: IllegalStateException) {
            Log.w(TAG, "Recording state error: " + e.message)
            failureMessage = "录音设备状态异常，请重试"
            cause = STOP_CAUSE_ERROR
        } catch (e: IllegalArgumentException) {
            Log.w(TAG, "Recording argument error: " + e.message)
            failureMessage = "设备不支持当前录音格式"
            cause = STOP_CAUSE_ERROR
        } catch (e: Exception) {
            Log.w(TAG, "Recording failed: " + e.javaClass.simpleName + ": " + e.message)
            failureMessage = "录音出现异常，请重试"
            cause = STOP_CAUSE_ERROR
        } finally {
            session.record = null
            val toRelease = record
            if (toRelease != null) {
                runCatching { toRelease.stop() }
                runCatching { toRelease.release() }
            }
        }

        val finalCause = when {
            failureMessage != null || cause == STOP_CAUSE_ERROR -> STOP_CAUSE_ERROR
            session.interruptStopRequested && !session.userStopRequested -> STOP_CAUSE_INTERRUPTED
            else -> cause
        }
        val cancelled = session.cancelRequested
        var patchFailed = false
        if (!cancelled && finalCause != STOP_CAUSE_ERROR) {
            val handle = raf
            if (handle != null) {
                patchFailed = runCatching {
                    handle.seek(0)
                    handle.write(wavHeader(dataBytes))
                    handle.setLength(WAV_HEADER_SIZE + dataBytes)
                }.onFailure { Log.w(TAG, "Unable to finalize WAV header: " + it.message) }.isFailure
            } else {
                patchFailed = true
            }
        }
        runCatching { raf?.close() }

        var notifyState: String? = null
        synchronized(lock) {
            if (recordingId != session.id) {
                if (activeSession === session) activeSession = null
                runCatching { session.file.delete() }
            } else {
                if (activeSession === session) activeSession = null
                captureThread = null
                startPending = false
                level = 0.0
                when {
                    cancelled -> {
                        runCatching { session.file.delete() }
                        resetTakeLocked()
                        state = STATE_IDLE
                        error = null
                        warning = null
                    }
                    finalCause == STOP_CAUSE_ERROR || patchFailed -> {
                        runCatching { session.file.delete() }
                        resetTakeLocked()
                        state = STATE_ERROR
                        error = failureMessage ?: "录音文件保存失败，请检查存储空间"
                        warning = null
                    }
                    finalCause == STOP_CAUSE_INTERRUPTED && dataBytes <= 0L -> {
                        runCatching { session.file.delete() }
                        resetTakeLocked()
                        state = STATE_ERROR
                        error = "录音被系统中断，未捕获到有效内容"
                        warning = null
                    }
                    else -> {
                        val duration = durationMsForBytes(dataBytes)
                        elapsedMs = duration
                        durationMs = duration
                        sizeBytes = WAV_HEADER_SIZE + dataBytes
                        state = STATE_STOPPED
                        error = null
                        warning = when (finalCause) {
                            STOP_CAUSE_INTERRUPTED -> "录音被系统中断，已保留已录内容"
                            STOP_CAUSE_AUTO_DURATION -> "已达到最长录音时长（10 分钟），已自动停止"
                            STOP_CAUSE_AUTO_SIZE -> "录音文件已达到大小上限，已自动停止"
                            else -> null
                        }
                    }
                }
                notifyState = state
            }
        }
        val finishedState = notifyState
        if (finishedState != null) notifyStateChanged(finishedState)
    }

    private fun updateProgress(
        sessionId: String,
        elapsed: Long,
        size: Long,
        levelNow: Double,
        completedPeak: Double?,
    ) {
        synchronized(lock) {
            if (recordingId != sessionId || (state != STATE_RECORDING && state != STATE_STARTING)) return
            elapsedMs = elapsed
            sizeBytes = size
            level = levelNow.coerceIn(0.0, 1.0)
            if (completedPeak != null) {
                while (peaks.size >= MAX_PEAKS) peaks.removeFirst()
                peaks.addLast(completedPeak.coerceIn(0.0, 1.0))
            }
        }
    }

    // --- System interruption ------------------------------------------------------------------

    private fun handleRecordingConfigChanged(configs: MutableList<AudioRecordingConfiguration>?) {
        val session = activeSession ?: return
        if (session.userStopRequested || session.interruptStopRequested || session.cancelRequested) return
        if (currentState() != STATE_RECORDING) return
        val record = session.record ?: return
        if (configs == null) return
        val sessionId = record.audioSessionId
        val ours = configs.firstOrNull { it.clientAudioSessionId == sessionId }
        // Silenced by a phone call / another app, or no longer among the active recordings.
        if (ours == null || ours.isClientSilenced) {
            session.interruptStopRequested = true
        }
    }

    // --- AudioRecord / WAV helpers ------------------------------------------------------------

    private fun createAudioRecord(): AudioRecord? {
        val minBufferBytes = AudioRecord.getMinBufferSize(
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        if (minBufferBytes <= 0) {
            Log.w(TAG, "AudioRecord.getMinBufferSize unsupported for $SAMPLE_RATE Hz mono PCM16: $minBufferBytes")
            return null
        }
        val bufferBytes = maxOf(minBufferBytes * 2, CHUNK_SAMPLES * BYTES_PER_SAMPLE * 4)
        val sources = intArrayOf(MediaRecorder.AudioSource.VOICE_RECOGNITION, MediaRecorder.AudioSource.MIC)
        for (source in sources) {
            var candidate: AudioRecord? = null
            try {
                candidate = AudioRecord(
                    source,
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufferBytes,
                )
                if (candidate.state == AudioRecord.STATE_INITIALIZED) return candidate
                Log.w(TAG, "AudioRecord source=$source not initialized")
            } catch (e: IllegalArgumentException) {
                Log.w(TAG, "AudioRecord source=$source rejected: " + e.message)
            } catch (e: UnsupportedOperationException) {
                Log.w(TAG, "AudioRecord source=$source unsupported: " + e.message)
            }
            runCatching { candidate?.release() }
        }
        return null
    }

    private fun describeReadError(code: Int): String = when (code) {
        AudioRecord.ERROR_INVALID_OPERATION -> "录音设备未就绪，请重试"
        AudioRecord.ERROR_BAD_VALUE -> "录音参数无效，无法继续录音"
        AudioRecord.ERROR_DEAD_OBJECT -> "录音设备已断开，请重试"
        else -> "录音读取失败（错误码 $code）"
    }

    private fun limitCauseFor(dataBytes: Long): Int =
        if (durationMsForBytes(dataBytes) >= MAX_DURATION_MS) STOP_CAUSE_AUTO_DURATION else STOP_CAUSE_AUTO_SIZE

    private fun durationMsForBytes(dataBytes: Long): Long {
        if (dataBytes <= 0L) return 0L
        return dataBytes * 1000L / (SAMPLE_RATE.toLong() * CHANNELS * BYTES_PER_SAMPLE)
    }

    /** Canonical 44-byte PCM WAV header for 48 kHz / 16-bit / mono. */
    private fun wavHeader(dataSize: Long): ByteArray {
        val safeDataSize = dataSize.coerceIn(0L, (Int.MAX_VALUE - 36).toLong()).toInt()
        val header = ByteArray(WAV_HEADER_SIZE)
        header[0] = 'R'.code.toByte()
        header[1] = 'I'.code.toByte()
        header[2] = 'F'.code.toByte()
        header[3] = 'F'.code.toByte()
        writeLe32(header, 4, 36 + safeDataSize)
        header[8] = 'W'.code.toByte()
        header[9] = 'A'.code.toByte()
        header[10] = 'V'.code.toByte()
        header[11] = 'E'.code.toByte()
        header[12] = 'f'.code.toByte()
        header[13] = 'm'.code.toByte()
        header[14] = 't'.code.toByte()
        header[15] = ' '.code.toByte()
        writeLe32(header, 16, 16)
        writeLe16(header, 20, 1)
        writeLe16(header, 22, CHANNELS)
        writeLe32(header, 24, SAMPLE_RATE)
        writeLe32(header, 28, SAMPLE_RATE * CHANNELS * BYTES_PER_SAMPLE)
        writeLe16(header, 32, CHANNELS * BYTES_PER_SAMPLE)
        writeLe16(header, 34, BITS_PER_SAMPLE)
        header[36] = 'd'.code.toByte()
        header[37] = 'a'.code.toByte()
        header[38] = 't'.code.toByte()
        header[39] = 'a'.code.toByte()
        writeLe32(header, 40, safeDataSize)
        return header
    }

    private fun writeLe16(buffer: ByteArray, offset: Int, value: Int) {
        buffer[offset] = (value and 0xFF).toByte()
        buffer[offset + 1] = ((value shr 8) and 0xFF).toByte()
    }

    private fun writeLe32(buffer: ByteArray, offset: Int, value: Int) {
        buffer[offset] = (value and 0xFF).toByte()
        buffer[offset + 1] = ((value shr 8) and 0xFF).toByte()
        buffer[offset + 2] = ((value shr 16) and 0xFF).toByte()
        buffer[offset + 3] = ((value shr 24) and 0xFF).toByte()
    }

    private fun generateRecordingId(): String {
        val bytes = ByteArray(6)
        random.nextBytes(bytes)
        val chars = CharArray(12)
        for (i in bytes.indices) {
            val value = bytes[i].toInt() and 0xFF
            chars[i * 2] = HEX_DIGITS[value ushr 4]
            chars[i * 2 + 1] = HEX_DIGITS[value and 0x0F]
        }
        return "rec_" + String(chars)
    }

    // --- Cleanup / helpers --------------------------------------------------------------------

    private fun cleanupOrphanFiles() {
        val dir = paths.recordingsTmpDir
        if (!dir.exists()) {
            dir.mkdirs()
            return
        }
        dir.listFiles()?.forEach { file ->
            if (file.isFile && RECORDING_FILE_REGEX.matches(file.name)) {
                runCatching { file.delete() }
            }
        }
    }

    private fun cleanupOrphanFilesLocked() = cleanupOrphanFiles()

    private fun joinCaptureThread(session: CaptureSession) {
        val thread = captureThread ?: return
        if (thread === Thread.currentThread()) return
        if (thread.isAlive) {
            runCatching { thread.join(STOP_JOIN_TIMEOUT_MS) }
        }
        if (thread.isAlive) {
            // Unblock a stalled AudioRecord.read(), then wait once more.
            session.record?.let { record ->
                runCatching { record.stop() }
                runCatching { record.release() }
            }
            runCatching { thread.join(FORCE_JOIN_TIMEOUT_MS) }
        }
        if (thread.isAlive) {
            Log.w(TAG, "Capture thread still alive after stop timeout")
        }
    }

    private fun isActiveCaptureLocked(): Boolean =
        activeSession != null && (state == STATE_STARTING || state == STATE_RECORDING)

    private fun discardTakeFileLocked() {
        val file = tempFile
        if (file != null) runCatching { file.delete() }
    }

    private fun resetTakeLocked() {
        recordingId = null
        tempFile = null
        elapsedMs = 0L
        durationMs = 0L
        level = 0.0
        peaks.clear()
        sizeBytes = 0L
    }

    private fun hasMicPermission(): Boolean =
        ContextCompat.checkSelfPermission(appContext, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED

    private fun permissionSnapshot(): Pair<String, Boolean> {
        if (hasMicPermission()) return PERMISSION_GRANTED to true
        val cached = permission
        val askable = canAskAgain
        return when {
            cached == PERMISSION_PERMANENTLY_DENIED -> PERMISSION_PERMANENTLY_DENIED to false
            cached == PERMISSION_DENIED && !askable -> PERMISSION_PERMANENTLY_DENIED to false
            else -> PERMISSION_DENIED to askable
        }
    }

    private fun snapshot(): StateSnapshot {
        val (permissionStatus, askable) = permissionSnapshot()
        return synchronized(lock) {
            StateSnapshot(
                state = state,
                recordingId = recordingId,
                elapsedMs = elapsedMs,
                durationMs = durationMs,
                level = level.coerceIn(0.0, 1.0),
                peaks = peaks.toList(),
                sizeBytes = sizeBytes,
                error = error,
                warning = warning,
                permission = permissionStatus,
                canAskAgain = askable,
            )
        }
    }

    /** Invoked outside [lock] so listeners (e.g. RecordingService) never deadlock the capture. */
    private fun notifyStateChanged(newState: String) {
        val listener = stateListener ?: return
        runCatching { listener(newState) }
            .onFailure { Log.w(TAG, "Recording state listener failed: " + it.message) }
    }

    companion object {
        private const val TAG = "StoryForgeRecording"

        const val STATE_IDLE = "idle"
        const val STATE_REQUESTING_PERMISSION = "requesting_permission"
        const val STATE_STARTING = "starting"
        const val STATE_RECORDING = "recording"
        const val STATE_STOPPED = "stopped"
        const val STATE_PERMISSION_DENIED = "permission_denied"
        const val STATE_ERROR = "error"

        /** Declared by the contract; interrupted captures surface as stopped + warning (or error). */
        const val STATE_INTERRUPTED = "interrupted"

        const val PERMISSION_GRANTED = "granted"
        const val PERMISSION_DENIED = "denied"
        const val PERMISSION_PERMANENTLY_DENIED = "permanently_denied"
        const val PERMISSION_UNKNOWN = "unknown"

        const val SAMPLE_RATE = 48000
        const val CHANNELS = 1
        const val MAX_DURATION_MS = 600_000L
        const val MAX_BYTES = 100L * 1024L * 1024L

        private const val BITS_PER_SAMPLE = 16
        private const val BYTES_PER_SAMPLE = 2
        private const val WAV_HEADER_SIZE = 44
        private const val CHUNK_SAMPLES = 960 // 20 ms at 48 kHz mono 16-bit
        private const val PEAK_WINDOW_SAMPLES = 2400 // 50 ms
        private const val MAX_PEAKS = 160
        private const val STOP_JOIN_TIMEOUT_MS = 1500L
        private const val FORCE_JOIN_TIMEOUT_MS = 800L

        private const val STOP_CAUSE_USER = 0
        private const val STOP_CAUSE_AUTO_DURATION = 1
        private const val STOP_CAUSE_AUTO_SIZE = 2
        private const val STOP_CAUSE_INTERRUPTED = 3
        private const val STOP_CAUSE_ERROR = 4

        /** 600000 ms * 96 bytes/ms = 57,600,000 bytes; well under the 100 MB file cap. */
        private val MAX_PCM_BYTES: Long = minOf(
            MAX_DURATION_MS * SAMPLE_RATE * CHANNELS * BYTES_PER_SAMPLE / 1000L,
            MAX_BYTES - WAV_HEADER_SIZE,
        )
        private val RECORDING_ID_REGEX = Regex("^rec_[a-f0-9]{12}$")
        private val RECORDING_FILE_REGEX = Regex("^rec_[a-f0-9]{12}\\.wav$")
        private val HEX_DIGITS = "0123456789abcdef".toCharArray()

        fun isValidRecordingId(value: String): Boolean = RECORDING_ID_REGEX.matches(value)
    }
}
