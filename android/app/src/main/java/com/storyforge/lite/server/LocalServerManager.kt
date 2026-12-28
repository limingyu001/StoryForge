package com.storyforge.lite.server

import android.util.Log
import com.storyforge.lite.AppContainer
import com.storyforge.lite.core.LocalTokens
import io.ktor.server.cio.CIO
import io.ktor.server.engine.EmbeddedServer
import io.ktor.server.engine.embeddedServer
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.put
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * Owns the loopback Ktor server for this process.
 * - Port is always 0 (OS-assigned ephemeral); nothing persists it.
 * - Token/cookie is regenerated for every server start; the WebView first loads /__bootstrap?token=...
 * - Bind failures retry up to 3 times with a new token; the app never assumes a fixed port.
 */
class LocalServerManager(private val container: AppContainer) {
    sealed class State {
        data object Starting : State()
        data class Ready(val port: Int, val token: String, val generation: String, val bootstrapUrl: String) : State()
        data class Failed(val message: String) : State()
    }

    @Volatile
    var state: State = State.Starting
        private set

    @Volatile
    private var readyLatch = CountDownLatch(1)

    @Volatile
    private var lastError: String? = null

    @Volatile
    private var startAttempts: Int = 0

    private val startLock = Any()
    private val resumeCount = AtomicInteger(0)
    private var worker: Thread? = null
    private var server: EmbeddedServer<*, *>? = null

    fun start() {
        synchronized(startLock) {
            if (worker?.isAlive == true) return
            worker = Thread({ runStartup() }, "storyforge-local-server").also { it.start() }
        }
    }

    fun restart() {
        synchronized(startLock) {
            runCatching { server?.stop(0, 300) }
            server = null
            state = State.Starting
            readyLatch = CountDownLatch(1)
            worker = Thread({ runStartup() }, "storyforge-local-server").also { it.start() }
        }
    }

    fun awaitReady(timeoutMs: Long = 15_000): State {
        readyLatch.await(timeoutMs, TimeUnit.MILLISECONDS)
        return state
    }

    fun onResume() {
        resumeCount.incrementAndGet()
    }

    /** Diagnostics only: never include the session token or bootstrap URL. */
    fun diagnostics(): JsonObject {
        val snapshot = state
        return buildJsonObject {
            put("server_state", when (snapshot) {
                is State.Starting -> "starting"
                is State.Ready -> "ready"
                is State.Failed -> "failed"
            })
            put("port", (snapshot as? State.Ready)?.port ?: -1)
            put("generation", (snapshot as? State.Ready)?.generation ?: "")
            put("resume_count", resumeCount.get())
            put("start_attempts", startAttempts)
            put("last_error", lastError ?: "")
            put("process_started_at", container.processStartedAt)
            put("interrupted_runs_reconciled", container.reconciledRuns)
            put("projects_count", container.projects.countProjects())
            put("bind_host", "127.0.0.1")
            put("data_dir", "应用私有目录/files/storyforge")
        }
    }

    private fun runStartup() {
        var failure = "未知错误"
        for (attempt in 1..3) {
            startAttempts = attempt
            val token = LocalTokens.newToken()
            val generation = LocalTokens.newGeneration()
            var candidate: EmbeddedServer<*, *>? = null
            try {
                container.initializeStorage()
                candidate = embeddedServer(CIO, port = 0, host = "127.0.0.1") {
                    androidLiteModule(container, token, generation)
                }
                candidate.start(wait = false)
                val port = runBlocking {
                    withTimeout(8_000) { candidate.engine.resolvedConnectors().first().port }
                }
                server = candidate
                state = State.Ready(
                    port = port,
                    token = token,
                    generation = generation,
                    bootstrapUrl = "http://127.0.0.1:$port/__bootstrap?token=$token",
                )
                lastError = null
                readyLatch.countDown()
                Log.i(TAG, "Local server ready host=127.0.0.1 port=$port generation=$generation attempt=$attempt")
                return
            } catch (error: Throwable) {
                failure = error.message?.take(160) ?: error.javaClass.simpleName
                lastError = failure
                Log.e(TAG, "Local server start attempt=$attempt failed: $failure")
                runCatching { candidate?.stop(0, 300) }
                server = null
                runCatching { Thread.sleep(150L * attempt) }
            }
        }
        state = State.Failed("本地服务启动失败：$failure")
        readyLatch.countDown()
    }

    private companion object {
        const val TAG = "StoryForgeServer"
    }
}
