package com.storyforge.lite.space

import java.io.File
import java.io.FileOutputStream
import java.io.IOException

/**
 * 工作室房间六面原始 RGBA 数据的磁盘缓存（filesDir/env/studio_room_v1_1024.rgba，约 25MB）。
 * 首次生成后一直复用；照片增删不会触碰它。
 */
object EnvironmentCache {
    const val DIR_NAME = "env"

    private fun expectedBytes(): Long =
        StudioEnvironment.FACE_COUNT.toLong() * StudioEnvironment.SIZE.toLong() * StudioEnvironment.SIZE.toLong() * 4L

    @Synchronized
    fun ensureCached(envDir: File): File {
        if (!envDir.exists()) envDir.mkdirs()
        val outFile = File(envDir, StudioEnvironment.CACHE_FILE_NAME)
        if (outFile.exists() && outFile.length() == expectedBytes()) return outFile

        val faces = StudioEnvironment.generate(StudioEnvironment.SIZE)
        val tmp = File(envDir, StudioEnvironment.CACHE_FILE_NAME + ".tmp")
        try {
            FileOutputStream(tmp).use { outs ->
                for (face in faces) outs.write(face)
                outs.flush()
            }
            if (tmp.length() != expectedBytes()) throw IOException("Environment cache truncated")
            if (outFile.exists()) outFile.delete()
            if (!tmp.renameTo(outFile)) {
                tmp.copyTo(outFile, overwrite = true)
                tmp.delete()
            }
        } catch (e: Exception) {
            tmp.delete()
            throw e
        }
        return outFile
    }
}
