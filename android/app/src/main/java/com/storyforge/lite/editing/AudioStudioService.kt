package com.storyforge.lite.editing

import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.analysis.CloudModelClient
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.data.ProjectRepository
import com.storyforge.lite.data.StoryForgePaths
import com.storyforge.lite.settings.ModelCatalog
import com.storyforge.lite.settings.ModelSettingsStore
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import java.io.File
import java.util.Date

/** Thrown when a recording temp file (or its id) does not exist; routes map it to 404. */
class AudioStudioNotFoundException(message: String) : Exception(message)

/** Domain error with an explicit HTTP status/code/message; routes map it verbatim. */
class AudioStudioException(
    val httpStatus: Int,
    val code: String,
    override val message: String,
) : Exception(message)

/**
 * P16 backend for local recording save + TTS synthesis. Pure WAV/naming/TTS payload logic lives in
 * [AudioStudioSupport]; this service wires temp recording files, project media rows and the
 * workbench asset list together.
 */
class AudioStudioService(
    private val paths: StoryForgePaths,
    private val projects: ProjectRepository,
    @Suppress("UNUSED_PARAMETER") docs: EditingDocumentStore,
    private val workbench: EditingWorkbenchService,
    private val cloud: CloudModelClient,
    private val settings: ModelSettingsStore,
) {
    private val saveLock = Any()

    /**
     * Validates the temp recording written by the native recorder, stores it under
     * assets/audio/<name>.wav, inserts a media row and registers the audio asset with its duration.
     */
    fun saveRecording(projectId: String, recordingId: String, name: String?): JsonObject {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        workbench.ensureEditable(projectId)
        if (!RECORDING_ID_PATTERN.matches(recordingId)) {
            throw AudioStudioException(422, "RECORDING_ID_INVALID", "录音编号不合法")
        }
        val canonicalDir = paths.recordingsTmpDir.canonicalFile
        val tempFile = File(canonicalDir, "$recordingId.wav").canonicalFile
        if (tempFile.parentFile != canonicalDir || !tempFile.isFile) {
            throw AudioStudioNotFoundException("录音文件不存在或已过期")
        }
        try {
            if (tempFile.length() > AudioStudioSupport.MAX_RECORDING_BYTES) {
                throw AudioStudioException(413, "RECORDING_TOO_LARGE", "录音文件超过 100MB 上限")
            }
            val bytes = tempFile.readBytes()
            val wav = try {
                AudioStudioSupport.parseRecordingWav(bytes)
            } catch (error: AudioStudioSupport.AudioTooLargeException) {
                throw AudioStudioException(413, "RECORDING_TOO_LARGE", error.message ?: "录音文件超过 100MB 上限")
            } catch (error: AudioStudioSupport.WavFormatException) {
                throw AudioStudioException(415, "RECORDING_FORMAT_UNSUPPORTED", error.message ?: "录音格式不支持")
            } catch (error: AudioStudioSupport.AudioValidationException) {
                throw AudioStudioException(422, error.code, error.message)
            }
            val naming = AudioStudioSupport.recordingFileName(name, AudioStudioSupport.defaultRecordingStem(Date()))
            val saved = synchronized(saveLock) {
                val current = projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
                persistGeneratedAudio(current, bytes, naming.stem, wav.durationMs)
            }
            runCatching { tempFile.delete() }
            return buildJsonObject {
                put("media_id", saved.mediaId)
                put("file_name", saved.fileName)
                put("name", saved.stem)
                put("duration_ms", wav.durationMs)
                put("size_bytes", saved.sizeBytes)
                put("sample_rate", wav.sampleRate)
                put("channels", wav.channels)
                put("asset_id", saved.assetId)
            }
        } catch (error: Exception) {
            // Invalid data can never be saved later; drop the stale temp file. Lock/project errors keep it.
            if (error is AudioStudioException && error.httpStatus in setOf(413, 415, 422)) {
                runCatching { tempFile.delete() }
            }
            throw error
        }
    }

    /**
     * Synthesizes speech via the configured MiMo TTS model, stores the WAV under assets/audio and
     * registers the audio asset. The network call runs before any lock/doc mutation; the agent lock
     * is re-checked when the asset is registered.
     */
    fun synthesizeTts(projectId: String, text: String, voice: String?, style: String?): JsonObject {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        workbench.ensureEditable(projectId)
        val params = settings.getParams("tts")
        val maxChars = ((params["max_chars"] as? JsonPrimitive)?.takeIf { !it.isString })?.intOrNull
            ?.takeIf { it > 0 }
            ?: AudioStudioSupport.DEFAULT_TTS_MAX_CHARS
        val defaultVoice = (params["voice"] as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim()
            ?.takeIf { it.isNotEmpty() }
            ?: AudioStudioSupport.DEFAULT_TTS_VOICE
        val request = try {
            AudioStudioSupport.validateTtsRequest(text, voice, style, maxChars, defaultVoice)
        } catch (error: AudioStudioSupport.AudioValidationException) {
            throw AudioStudioException(422, "TTS_VALIDATION_FAILED", error.message)
        }
        val model = settings.getPurpose("tts")?.model?.takeIf { it.isNotBlank() }
            ?: ModelCatalog.byKey["tts"]?.defaultModel
            ?: DEFAULT_TTS_MODEL
        // ModelNotConfiguredException / ModelCallException propagate to the route (503 / 502).
        val bytes = cloud.synthesizeTts(request.text, request.voice, request.style)
        val wav = try {
            AudioStudioSupport.parseWav(bytes)
        } catch (error: AudioStudioSupport.WavFormatException) {
            throw AudioStudioException(502, "TTS_FAILED", "TTS 合成失败：" + (error.message ?: "模型返回的音频不是合法 WAV"))
        }
        val naming = AudioStudioSupport.ttsFileName(request.text)
        val saved = synchronized(saveLock) {
            val current = projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
            persistGeneratedAudio(current, bytes, naming.stem, wav.durationMs)
        }
        return buildJsonObject {
            put("media_id", saved.mediaId)
            put("file_name", saved.fileName)
            put("name", saved.stem)
            put("duration_ms", wav.durationMs)
            put("size_bytes", saved.sizeBytes)
            put("voice", request.voice)
            put("model", model)
            put("asset_id", saved.assetId)
        }
    }

    /** Resolves a temp recording file for preview streaming; null when the id is invalid or missing. */
    fun recordingTempFile(recordingId: String): File? {
        if (!RECORDING_ID_PATTERN.matches(recordingId)) return null
        val canonicalDir = paths.recordingsTmpDir.canonicalFile
        val file = File(canonicalDir, "$recordingId.wav").canonicalFile
        if (file.parentFile != canonicalDir) return null
        return file.takeIf { it.isFile }
    }

    private data class SavedAudio(
        val mediaId: String,
        val fileName: String,
        val stem: String,
        val sizeBytes: Long,
        val assetId: String,
    )

    /**
     * Caller holds [saveLock]. Writes assets/audio/<unique>.wav atomically, inserts the media row and
     * registers the asset in the workbench document; any later failure rolls back file + DB row.
     */
    private fun persistGeneratedAudio(
        project: ProjectRecord,
        bytes: ByteArray,
        preferredStem: String,
        durationMs: Int,
    ): SavedAudio {
        val dir = paths.resolveProjectFile(project.id, "assets/audio")
            ?: error("无法解析音频保存目录")
        if (!dir.isDirectory && !dir.mkdirs() && !dir.isDirectory) {
            error("无法创建音频保存目录")
        }
        val unique = uniqueFileName(dir, preferredStem)
        val stem = unique.removeSuffix(".wav")
        val target = File(dir, unique)
        try {
            AnalysisJson.writeAtomically(target, bytes)
        } catch (error: Exception) {
            runCatching { target.delete() }
            throw IllegalStateException("写入音频文件失败", error)
        }
        val media = try {
            projects.addGeneratedMedia(
                project = project,
                fileName = unique,
                relativePath = "assets/audio/$unique",
                fileType = "audio",
                fileSize = bytes.size.toLong(),
                sha256 = AnalysisJson.sha256Hex(bytes),
            )
        } catch (error: Exception) {
            runCatching { target.delete() }
            throw IllegalStateException("登记音频素材失败", error)
        }
        val asset = try {
            workbench.registerGeneratedAudioAsset(project.id, media, durationMs)
        } catch (error: Exception) {
            runCatching { projects.deleteMedia(project.id, media.id) }
            runCatching { target.delete() }
            throw error
        }
        val assetId = asset.strVal("id") ?: EditingDocuments.assetIdForMedia(media.id)
        return SavedAudio(media.id, media.fileName, stem, media.fileSize, assetId)
    }

    private fun uniqueFileName(dir: File, stem: String): String {
        var candidate = "$stem.wav"
        var index = 2
        while (File(dir, candidate).exists()) {
            candidate = "$stem-$index.wav"
            index += 1
        }
        return candidate
    }

    companion object {
        val RECORDING_ID_PATTERN = Regex("^rec_[a-f0-9]{12}$")
        private const val DEFAULT_TTS_MODEL = "mimo-v2.5-tts"
    }
}
