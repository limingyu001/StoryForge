package com.storyforge.lite

import com.storyforge.lite.editing.AudioStudioSupport
import com.storyforge.lite.editing.AudioStudioSupport.AudioTooLargeException
import com.storyforge.lite.editing.AudioStudioSupport.AudioValidationException
import com.storyforge.lite.editing.AudioStudioSupport.TtsResponseException
import com.storyforge.lite.editing.AudioStudioSupport.WavFormatException
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.util.Base64

class AudioStudioSupportTest {
    private val fixedDefault = "录音-20261229-145000"

    private fun expectWavFormat(block: () -> Unit) {
        try {
            block()
            fail("expected WavFormatException")
        } catch (_: WavFormatException) {
        }
    }

    private fun expectValidation(code: String, block: () -> Unit) {
        try {
            block()
            fail("expected AudioValidationException $code")
        } catch (error: AudioValidationException) {
            assertEquals(code, error.code)
        }
    }

    private fun expectTtsResponseError(block: () -> Unit) {
        try {
            block()
            fail("expected TtsResponseException")
        } catch (error: TtsResponseException) {
            assertTrue(error.message.orEmpty().isNotBlank())
        }
    }

    private fun wavWithDataFirstAndUnknownChunk(): ByteArray {
        val pcm = ByteArray(96_000) // 48000 frames mono 16-bit = 1000 ms
        val out = ByteArrayOutputStream()
        fun ascii(text: String) = out.write(text.toByteArray(Charsets.US_ASCII))
        fun intLe(value: Int) {
            out.write(value and 0xff)
            out.write((value ushr 8) and 0xff)
            out.write((value ushr 16) and 0xff)
            out.write((value ushr 24) and 0xff)
        }
        fun shortLe(value: Int) {
            out.write(value and 0xff)
            out.write((value ushr 8) and 0xff)
        }
        ascii("RIFF")
        intLe(0)
        ascii("WAVE")
        ascii("data")
        intLe(pcm.size)
        out.write(pcm)
        ascii("LIST")
        intLe(3)
        out.write(byteArrayOf(1, 2, 3))
        out.write(0) // odd chunk padding
        ascii("fmt ")
        intLe(16)
        shortLe(1)
        shortLe(1)
        intLe(48_000)
        intLe(96_000)
        shortLe(2)
        shortLe(16)
        return out.toByteArray()
    }

    @Test
    fun parseRecordingWavAcceptsMonoAndStereo48k16Bit() {
        val mono = AudioStudioSupport.parseRecordingWav(AudioStudioSupport.generateWav(48_000, 1, 16, 1000, toneHz = 440.0))
        assertEquals(1000, mono.durationMs)
        assertEquals(48_000, mono.sampleRate)
        assertEquals(1, mono.channels)
        assertEquals(16, mono.bitsPerSample)
        assertEquals(48_000L, mono.frames)
        assertEquals(96_000L, mono.dataBytes)

        val stereo = AudioStudioSupport.parseRecordingWav(AudioStudioSupport.generateWav(48_000, 2, 16, 500, toneHz = 440.0))
        assertEquals(500, stereo.durationMs)
        assertEquals(2, stereo.channels)
        assertEquals(24_000L, stereo.frames)
        assertEquals(96_000L, stereo.dataBytes)
    }

    @Test
    fun parseRecordingWavRejectsWrongSampleRateBitsAndChannels() {
        expectWavFormat { AudioStudioSupport.parseRecordingWav(AudioStudioSupport.generateWav(44_100, 1, 16, 500, toneHz = 440.0)) }
        expectWavFormat { AudioStudioSupport.parseRecordingWav(AudioStudioSupport.generateWav(48_000, 1, 8, 500)) }
        expectWavFormat { AudioStudioSupport.parseRecordingWav(AudioStudioSupport.generateWav(48_000, 1, 24, 500)) }
        expectWavFormat { AudioStudioSupport.parseRecordingWav(AudioStudioSupport.generateWav(48_000, 3, 16, 200)) }
    }

    @Test
    fun parseWavRejectsNonRiffNonPcmTruncatedAndEmpty() {
        expectWavFormat { AudioStudioSupport.parseWav(ByteArray(64)) }
        expectWavFormat { AudioStudioSupport.parseWav("RIFF".toByteArray(Charsets.US_ASCII)) }
        expectWavFormat { AudioStudioSupport.parseRecordingWav(ByteArray(0)) }

        val valid = AudioStudioSupport.generateWav(48_000, 1, 16, 200, toneHz = 440.0)
        val nonPcm = valid.copyOf()
        nonPcm[20] = 3
        nonPcm[21] = 0
        expectWavFormat { AudioStudioSupport.parseWav(nonPcm) }
        expectWavFormat { AudioStudioSupport.parseRecordingWav(nonPcm) }

        val wrongWave = valid.copyOf()
        wrongWave[8] = 'A'.code.toByte()
        expectWavFormat { AudioStudioSupport.parseWav(wrongWave) }

        // Truncated data chunk.
        expectWavFormat { AudioStudioSupport.parseRecordingWav(valid.copyOf(valid.size - 100)) }
        // Header-only WAV with zero-length data chunk.
        val emptyData = valid.copyOf(44)
        for (i in 40..43) emptyData[i] = 0
        expectWavFormat { AudioStudioSupport.parseWav(emptyData) }
    }

    @Test
    fun parseRecordingWavRejectsRecordingLongerThanTenMinutes() {
        // 600_001 ms of 48 kHz 16-bit mono PCM (~57.6 MB, below the 100 MB size cap).
        val tooLong = AudioStudioSupport.generateWav(48_000, 1, 16, 600_001)
        try {
            AudioStudioSupport.parseRecordingWav(tooLong)
            fail("expected AudioValidationException RECORDING_TOO_LONG")
        } catch (error: AudioValidationException) {
            assertEquals("RECORDING_TOO_LONG", error.code)
        }
    }

    @Test
    fun recordingSizeCapDistinguishesTooLargeFromValidation() {
        AudioStudioSupport.ensureRecordingSize(AudioStudioSupport.MAX_RECORDING_BYTES)
        try {
            AudioStudioSupport.ensureRecordingSize(AudioStudioSupport.MAX_RECORDING_BYTES + 1)
            fail("expected AudioTooLargeException")
        } catch (_: AudioTooLargeException) {
        }
    }

    @Test
    fun parseWavSkipsUnknownChunksAndSupportsArbitraryChunkOrder() {
        val info = AudioStudioSupport.parseRecordingWav(wavWithDataFirstAndUnknownChunk())
        assertEquals(1000, info.durationMs)
        assertEquals(48_000, info.sampleRate)
        assertEquals(1, info.channels)
        assertEquals(16, info.bitsPerSample)
        assertEquals(96_000L, info.dataBytes)
    }

    @Test
    fun parseWavAcceptsAnyValidPcmForTts() {
        val lowRate = AudioStudioSupport.parseWav(AudioStudioSupport.generateWav(16_000, 1, 16, 500, toneHz = 440.0))
        assertEquals(500, lowRate.durationMs)
        assertEquals(16_000, lowRate.sampleRate)

        val stereo = AudioStudioSupport.parseWav(AudioStudioSupport.generateWav(22_050, 2, 16, 500))
        assertEquals(500, stereo.durationMs)
        assertEquals(2, stereo.channels)
        assertEquals(22_050, stereo.sampleRate)

        // TTS parser accepts 8-bit 8 kHz while the recording validator rejects it.
        val tiny = AudioStudioSupport.generateWav(8_000, 1, 8, 100, toneHz = 440.0)
        assertEquals(100, AudioStudioSupport.parseWav(tiny).durationMs)
        expectWavFormat { AudioStudioSupport.parseRecordingWav(tiny) }
    }

    @Test
    fun recordingFileNameSanitizesAndFallsBackToDefault() {
        val defaultName = AudioStudioSupport.recordingFileName(null, fixedDefault)
        assertEquals("录音-20261229-145000", defaultName.stem)
        assertEquals("录音-20261229-145000.wav", defaultName.fileName)

        val blank = AudioStudioSupport.recordingFileName("   ...   ", fixedDefault)
        assertEquals("录音-20261229-145000", blank.stem)

        val custom = AudioStudioSupport.recordingFileName("  我的/录音:第1条?.wav  ", fixedDefault)
        assertEquals("录音_第1条_", custom.stem)
        assertEquals("录音_第1条_.wav", custom.fileName)

        val windowsPath = AudioStudioSupport.recordingFileName("C:\\Users\\a\\b\\  .hidden.wav  ", fixedDefault)
        assertEquals("hidden", windowsPath.stem)
        assertEquals("hidden.wav", windowsPath.fileName)

        val noExt = AudioStudioSupport.recordingFileName("第2条", fixedDefault)
        assertEquals("第2条.wav", noExt.fileName)

        val capped = AudioStudioSupport.recordingFileName("x".repeat(150), fixedDefault)
        assertEquals(100, capped.stem.length)
        assertEquals(104, capped.fileName.length)
        assertTrue(capped.fileName.endsWith(".wav"))
    }

    @Test
    fun defaultRecordingStemMatchesPcPattern() {
        val stem = AudioStudioSupport.defaultRecordingStem()
        assertTrue(stem, Regex("^录音-\\d{8}-\\d{6}$").matches(stem))
    }

    @Test
    fun validateTtsRequestTrimsAndAppliesLimits() {
        val plain = AudioStudioSupport.validateTtsRequest("  你好，世界  ", null, null)
        assertEquals("你好，世界", plain.text)
        assertEquals("mimo_default", plain.voice)
        assertNull(plain.style)

        val blankExtras = AudioStudioSupport.validateTtsRequest("你好", "   ", "   ", defaultVoice = "mimo_custom")
        assertEquals("mimo_custom", blankExtras.voice)
        assertNull(blankExtras.style)

        val filled = AudioStudioSupport.validateTtsRequest("你好", " alloy ", " 温柔 ")
        assertEquals("alloy", filled.voice)
        assertEquals("温柔", filled.style)

        val exact = AudioStudioSupport.validateTtsRequest("1234", null, null, maxChars = 4)
        assertEquals("1234", exact.text)

        expectValidation("TTS_TEXT_EMPTY") { AudioStudioSupport.validateTtsRequest("   ", null, null) }
        expectValidation("TTS_TEXT_TOO_LONG") { AudioStudioSupport.validateTtsRequest("12345", null, null, maxChars = 4) }
        expectValidation("TTS_VOICE_INVALID") { AudioStudioSupport.validateTtsRequest("你好", "v".repeat(65), null) }
        expectValidation("TTS_STYLE_TOO_LONG") { AudioStudioSupport.validateTtsRequest("你好", null, "s".repeat(501)) }
        assertEquals(64, AudioStudioSupport.validateTtsRequest("你好", "v".repeat(64), null).voice.length)
        assertEquals(500, AudioStudioSupport.validateTtsRequest("你好", null, "s".repeat(500)).style?.length)
    }

    @Test
    fun ttsFileNameUsesCollapsedSnippetWithFallback() {
        val simple = AudioStudioSupport.ttsFileName("  你好   世界  ")
        assertEquals("配音-你好 世界", simple.stem)
        assertEquals("配音-你好 世界.wav", simple.fileName)

        val long = AudioStudioSupport.ttsFileName("一".repeat(30))
        assertEquals("配音-" + "一".repeat(20), long.stem)
        assertEquals(23, long.stem.length)

        val blank = AudioStudioSupport.ttsFileName("   ")
        assertEquals("配音-配音", blank.stem)
        assertEquals("配音-配音.wav", blank.fileName)

        val unsafe = AudioStudioSupport.ttsFileName("////::::")
        assertEquals("配音-配音", unsafe.stem)

        val mixed = AudioStudioSupport.ttsFileName("a/b:c?d*e")
        assertEquals("配音-a_b_c_d_e", mixed.stem)
        assertEquals("a_b_c_d_e", AudioStudioSupport.ttsSnippet("a/b:c?d*e"))
    }

    @Test
    fun buildMimoTtsPayloadMatchesPcShape() {
        val withoutStyle = AudioStudioSupport.buildMimoTtsPayload("mimo-v2.5-tts", "你好", null, null)
        assertEquals("mimo-v2.5-tts", (withoutStyle["model"] as JsonPrimitive).content)
        val messages1 = withoutStyle["messages"] as JsonArray
        assertEquals(1, messages1.size)
        val msg1 = messages1[0] as JsonObject
        assertEquals("assistant", (msg1["role"] as JsonPrimitive).content)
        assertEquals("你好", (msg1["content"] as JsonPrimitive).content)
        val audio1 = withoutStyle["audio"] as JsonObject
        assertEquals("wav", (audio1["format"] as JsonPrimitive).content)
        assertEquals("mimo_default", (audio1["voice"] as JsonPrimitive).content)

        val withStyle = AudioStudioSupport.buildMimoTtsPayload("mimo-v2.5-tts", "你好", "alloy", "  温柔  ")
        val messages2 = withStyle["messages"] as JsonArray
        assertEquals(2, messages2.size)
        val styleMsg = messages2[0] as JsonObject
        assertEquals("user", (styleMsg["role"] as JsonPrimitive).content)
        assertEquals("温柔", (styleMsg["content"] as JsonPrimitive).content)
        val textMsg = messages2[1] as JsonObject
        assertEquals("assistant", (textMsg["role"] as JsonPrimitive).content)
        assertEquals("你好", (textMsg["content"] as JsonPrimitive).content)
        assertEquals("alloy", ((withStyle["audio"] as JsonObject)["voice"] as JsonPrimitive).content)

        val blankStyle = AudioStudioSupport.buildMimoTtsPayload("m", "你好", "  ", "   ")
        assertEquals(1, (blankStyle["messages"] as JsonArray).size)
        assertEquals("mimo_default", ((blankStyle["audio"] as JsonObject)["voice"] as JsonPrimitive).content)
    }

    private fun ttsBody(data: String): String =
        "{\"id\":\"mock-tts-1\",\"object\":\"chat.completion\",\"model\":\"mimo-v2.5-tts\"," +
            "\"choices\":[{\"index\":0,\"message\":{\"role\":\"assistant\",\"content\":\"\",\"audio\":{\"data\":\"" + data + "\"}},\"finish_reason\":\"stop\"}]}"

    @Test
    fun parseMimoTtsResponseDecodesBase64Wav() {
        val wav = AudioStudioSupport.generateWav(48_000, 1, 16, 100, toneHz = 440.0)
        val encoded = Base64.getEncoder().encodeToString(wav)
        assertTrue(AudioStudioSupport.parseMimoTtsResponse(ttsBody(encoded)).contentEquals(wav))

        // Whitespace/newlines inside base64 are tolerated.
        val wrapped = encoded.chunked(16).joinToString("\\n")
        assertTrue(AudioStudioSupport.parseMimoTtsResponse(ttsBody(wrapped)).contentEquals(wav))
    }

    @Test
    fun parseMimoTtsResponseRejectsMalformedPayloads() {
        expectTtsResponseError { AudioStudioSupport.parseMimoTtsResponse("not-json") }
        expectTtsResponseError { AudioStudioSupport.parseMimoTtsResponse("{}") }
        expectTtsResponseError { AudioStudioSupport.parseMimoTtsResponse("{\"choices\":[]}") }
        expectTtsResponseError {
            AudioStudioSupport.parseMimoTtsResponse("{\"choices\":[{\"message\":{\"role\":\"assistant\"}}]}")
        }
        expectTtsResponseError {
            AudioStudioSupport.parseMimoTtsResponse("{\"choices\":[{\"message\":{\"audio\":{}}}]}")
        }
        expectTtsResponseError {
            AudioStudioSupport.parseMimoTtsResponse("{\"choices\":[{\"message\":{\"audio\":{\"data\":\"\"}}}]}")
        }
        expectTtsResponseError { AudioStudioSupport.parseMimoTtsResponse(ttsBody("!!!!")) }
    }

    @Test
    fun isRiffWaveChecksHeaderOnly() {
        assertTrue(AudioStudioSupport.isRiffWave(AudioStudioSupport.generateWav(48_000, 1, 16, 10)))
        assertFalse(AudioStudioSupport.isRiffWave(ByteArray(64)))
        assertFalse(AudioStudioSupport.isRiffWave(ByteArray(8)))
    }
}
