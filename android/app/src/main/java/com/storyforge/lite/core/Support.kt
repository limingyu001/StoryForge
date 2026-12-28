package com.storyforge.lite.core

import java.security.SecureRandom
import java.time.Instant
import java.time.temporal.ChronoUnit
import java.util.Base64
import java.util.UUID

object Ids {
    private val random = SecureRandom()

    fun project(): String = "project_" + hex(6)
    fun media(): String = "media_" + hex(6)
    fun run(): String = "run_" + hex(6)

    private fun hex(bytes: Int): String {
        val buffer = ByteArray(bytes)
        random.nextBytes(buffer)
        return buffer.joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }
    }
}

object TimeUtil {
    fun nowIso(): String = Instant.now().truncatedTo(ChronoUnit.MILLIS).toString()
}

object LocalTokens {
    private val random = SecureRandom()

    fun newToken(): String {
        val buffer = ByteArray(32)
        random.nextBytes(buffer)
        return Base64.getUrlEncoder().withoutPadding().encodeToString(buffer)
    }

    fun newGeneration(): String = UUID.randomUUID().toString().take(8)
}

object TextSafety {
    fun sanitizeFileName(raw: String): String {
        val base = raw.replace('\\', '/').substringAfterLast('/').trim()
        val cleaned = base.map { ch ->
            if (ch.code < 0x20 || ch in "<>:\"/\\|?*") '_' else ch
        }.joinToString("").trim('.', ' ')
        return cleaned.ifBlank { "media" }.take(120)
    }

    fun maskSecret(value: String): String {
        if (value.isBlank()) return ""
        if (value.length <= 8) return "••••••••"
        return value.take(4) + "••••" + value.takeLast(4)
    }
}
