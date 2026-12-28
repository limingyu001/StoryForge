package com.storyforge.lite.analysis

import android.media.AudioFormat
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import java.io.BufferedOutputStream
import java.io.ByteArrayOutputStream
import java.io.Closeable
import java.io.File
import java.io.FileOutputStream
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max
import kotlin.math.roundToInt

/** Decodes the first audio track to 16 kHz mono PCM16 WAV using MediaExtractor + MediaCodec. */
object AudioDecoder {
    const val TARGET_RATE = 16000
    private const val TAG = "StoryForgeAnalysis"

    data class DecodedAudio(val wavFile: File, val durationMs: Int)

    fun decodeToWav(source: File, target: File): DecodedAudio? {
        val extractor = MediaExtractor()
        var codec: MediaCodec? = null
        try {
            extractor.setDataSource(source.absolutePath)
            var audioTrack = -1
            var format: MediaFormat? = null
            for (index in 0 until extractor.trackCount) {
                val candidate = extractor.getTrackFormat(index)
                val mime = candidate.getString(MediaFormat.KEY_MIME).orEmpty()
                if (mime.startsWith("audio/")) {
                    audioTrack = index
                    format = candidate
                    break
                }
            }
            if (audioTrack < 0 || format == null) return null
            extractor.selectTrack(audioTrack)
            val mime = format.getString(MediaFormat.KEY_MIME)!!
            val decoder = MediaCodec.createDecoderByType(mime)
            codec = decoder
            runCatching { format.setInteger(MediaFormat.KEY_PCM_ENCODING, AudioFormat.ENCODING_PCM_16BIT) }
            decoder.configure(format, null, null, 0)
            decoder.start()
            target.parentFile?.mkdirs()

            var sampleRate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE, TARGET_RATE)
            var channels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT, 1)
            val resampler = StreamingResampler()
            resampler.configure(sampleRate, channels)
            val info = MediaCodec.BufferInfo()
            var inputDone = false
            var outputDone = false
            var totalOut = 0L
            WavWriter(target).use { writer ->
                while (!outputDone) {
                    if (!inputDone) {
                        val inputIndex = decoder.dequeueInputBuffer(10_000)
                        if (inputIndex >= 0) {
                            val inputBuffer = decoder.getInputBuffer(inputIndex)!!
                            inputBuffer.clear()
                            val sampleSize = extractor.readSampleData(inputBuffer, 0)
                            if (sampleSize < 0) {
                                decoder.queueInputBuffer(inputIndex, 0, 0, 0L, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                                inputDone = true
                            } else {
                                val pts = extractor.sampleTime
                                decoder.queueInputBuffer(inputIndex, 0, sampleSize, pts, 0)
                                extractor.advance()
                            }
                        }
                    }
                    val outputIndex = decoder.dequeueOutputBuffer(info, 10_000)
                    when {
                        outputIndex == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                            val outFormat = decoder.outputFormat
                            val newRate = outFormat.getInteger(MediaFormat.KEY_SAMPLE_RATE, sampleRate)
                            val newChannels = outFormat.getInteger(MediaFormat.KEY_CHANNEL_COUNT, channels)
                            if (newRate != sampleRate || newChannels != channels) {
                                sampleRate = newRate
                                channels = newChannels
                                resampler.configure(sampleRate, channels)
                            }
                        }
                        outputIndex == MediaCodec.INFO_TRY_AGAIN_LATER -> Unit
                        outputIndex >= 0 -> {
                            val outputBuffer = decoder.getOutputBuffer(outputIndex)
                            if (outputBuffer != null && info.size > 0) {
                                outputBuffer.position(info.offset)
                                outputBuffer.limit(info.offset + info.size)
                                val encoding = runCatching {
                                    decoder.outputFormat.getInteger(MediaFormat.KEY_PCM_ENCODING)
                                }.getOrDefault(AudioFormat.ENCODING_PCM_16BIT)
                                val mono = toMonoFloat(outputBuffer, encoding, channels)
                                if (mono.isNotEmpty()) {
                                    val output = resampler.push(mono)
                                    if (output.isNotEmpty()) {
                                        writer.write(output, output.size)
                                        totalOut += output.size
                                    }
                                }
                            }
                            decoder.releaseOutputBuffer(outputIndex, false)
                            if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) outputDone = true
                        }
                    }
                }
                val tail = resampler.flush()
                if (tail.isNotEmpty()) {
                    writer.write(tail, tail.size)
                    totalOut += tail.size
                }
                writer.finish()
            }
            if (totalOut <= 0L) {
                target.delete()
                return null
            }
            return DecodedAudio(target, (totalOut * 1000L / TARGET_RATE).toInt())
        } finally {
            runCatching { codec?.stop() }
            runCatching { codec?.release() }
            runCatching { extractor.release() }
        }
    }

    private fun toMonoFloat(buffer: ByteBuffer, encoding: Int, channels: Int): FloatArray {
        val channelCount = max(1, channels)
        buffer.order(ByteOrder.nativeOrder())
        return when (encoding) {
            AudioFormat.ENCODING_PCM_FLOAT -> {
                val floatBuffer = buffer.asFloatBuffer()
                val frames = floatBuffer.remaining() / channelCount
                FloatArray(frames) {
                    var sum = 0f
                    for (c in 0 until channelCount) sum += floatBuffer.get()
                    sum / channelCount
                }
            }
            AudioFormat.ENCODING_PCM_8BIT -> {
                val frames = buffer.remaining() / channelCount
                FloatArray(frames) {
                    var sum = 0f
                    for (c in 0 until channelCount) {
                        val value = buffer.get().toInt() and 0xff
                        sum += (value - 128) / 128f
                    }
                    sum / channelCount
                }
            }
            else -> {
                val shortBuffer = buffer.asShortBuffer()
                val frames = shortBuffer.remaining() / channelCount
                FloatArray(frames) {
                    var sum = 0f
                    for (c in 0 until channelCount) sum += shortBuffer.get() / 32768f
                    sum / channelCount
                }
            }
        }
    }

    private class StreamingResampler {
        private var sampleRate = TARGET_RATE
        private var channels = 1
        private var step = 1.0
        private var pending = FloatArray(8192)
        private var pendingSize = 0
        private var pendingStartFrame = 0L
        private var nextOutputPos = 0.0

        fun configure(rate: Int, channelCount: Int) {
            sampleRate = max(1, rate)
            channels = max(1, channelCount)
            step = sampleRate.toDouble() / TARGET_RATE.toDouble()
            pendingSize = 0
            pendingStartFrame = 0L
            nextOutputPos = 0.0
        }

        fun push(input: FloatArray): FloatArray {
            if (input.isNotEmpty()) {
                if (pendingSize + input.size > pending.size) {
                    pending = pending.copyOf(max(pending.size * 2, pendingSize + input.size))
                }
                System.arraycopy(input, 0, pending, pendingSize, input.size)
                pendingSize += input.size
            }
            return produce()
        }

        private fun produce(): FloatArray {
            val capacity = (pendingSize / step).toInt() + 4
            val out = FloatArray(max(1, capacity))
            var outSize = 0
            while (true) {
                val index = nextOutputPos
                val i0Global = kotlin.math.floor(index).toLong()
                if (i0Global + 1 - pendingStartFrame >= pendingSize) break
                val frac = index - i0Global
                val i0 = (i0Global - pendingStartFrame).toInt()
                val sample = pending[i0] * (1.0 - frac) + pending[i0 + 1] * frac
                if (outSize >= out.size) break
                out[outSize++] = sample.toFloat()
                nextOutputPos += step
            }
            val drop = (kotlin.math.floor(nextOutputPos).toLong() - pendingStartFrame).toInt().coerceIn(0, pendingSize)
            if (drop > 0) {
                System.arraycopy(pending, drop, pending, 0, pendingSize - drop)
                pendingSize -= drop
                pendingStartFrame += drop
            }
            return out.copyOf(outSize)
        }

        fun flush(): FloatArray {
            if (pendingSize <= 0) return FloatArray(0)
            // Duplicate the last sample so the final output frame can interpolate to the edge.
            val last = pending[pendingSize - 1]
            val padded = FloatArray(1) { last }
            return push(padded)
        }
    }

    private class WavWriter(private val target: File) : Closeable {
        private val output = BufferedOutputStream(FileOutputStream(target), 64 * 1024)
        private var dataBytes = 0L
        private var finished = false

        init {
            output.write(ByteArray(44))
        }

        fun write(samples: FloatArray, count: Int) {
            for (index in 0 until count) {
                val value = (samples[index].coerceIn(-1f, 1f) * 32767f).roundToInt()
                output.write(value and 0xff)
                output.write((value shr 8) and 0xff)
            }
            dataBytes += count * 2L
        }

        fun finish() {
            output.flush()
            output.close()
            RandomAccessFile(target, "rw").use { raf ->
                raf.seek(0)
                raf.write(header(dataBytes))
            }
            finished = true
        }

        override fun close() {
            if (!finished) runCatching { output.close() }
        }

        private fun header(dataSize: Long): ByteArray {
            val capped = minOf(dataSize, 0xffffffffL - 36L)
            val stream = ByteArrayOutputStream(44)
            stream.write("RIFF".toByteArray(Charsets.US_ASCII))
            writeIntLe(stream, (36L + capped).toInt())
            stream.write("WAVE".toByteArray(Charsets.US_ASCII))
            stream.write("fmt ".toByteArray(Charsets.US_ASCII))
            writeIntLe(stream, 16)
            writeShortLe(stream, 1)
            writeShortLe(stream, 1)
            writeIntLe(stream, TARGET_RATE)
            writeIntLe(stream, TARGET_RATE * 2)
            writeShortLe(stream, 2)
            writeShortLe(stream, 16)
            stream.write("data".toByteArray(Charsets.US_ASCII))
            writeIntLe(stream, dataSize.coerceAtMost(0xffffffffL).toInt())
            return stream.toByteArray()
        }

        private fun writeIntLe(stream: ByteArrayOutputStream, value: Int) {
            stream.write(value and 0xff)
            stream.write((value ushr 8) and 0xff)
            stream.write((value ushr 16) and 0xff)
            stream.write((value ushr 24) and 0xff)
        }

        private fun writeShortLe(stream: ByteArrayOutputStream, value: Int) {
            stream.write(value and 0xff)
            stream.write((value ushr 8) and 0xff)
        }
    }
}
