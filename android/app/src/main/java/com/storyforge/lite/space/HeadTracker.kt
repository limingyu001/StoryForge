package com.storyforge.lite.space

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import kotlin.math.acos
import kotlin.math.sqrt

/**
 * 3DoF 头部姿态跟踪 + 完整姿态校准。
 *
 * 传感器：优先 TYPE_GAME_ROTATION_VECTOR（陀螺仪+加速度计融合），降级 TYPE_ROTATION_VECTOR，
 * 再降级为陀螺仪四元数积分；SENSOR_DELAY_FASTEST，独立 HandlerThread 采样，GL 线程每帧只取最新值。
 *
 * 校准：与旧版“只调水平朝向”不同，这里保存一个完整的 3x3 偏移 M（虚拟房间→传感器世界）。
 * 校准瞬间把当前 raw 相机姿态 W 与期望的虚拟视角 V_des 对齐（M = W * V_des），
 * 之后 view = W^T * M。因此可以同时修正俯仰、横滚和水平朝向：
 * - 进入头显并戴好后，检测到屏幕上方朝上且静止约 0.9 秒，自动把当前正前方校准为 0 号墙中心；
 * - 长按音量键：把当前抬头方向校准为“最近一面墙的中心、水平线调平”；
 * - 注视任意墙顶「视角回正」牌：以该牌在虚拟房间中的已知方向为参考做完整校准，
 *   之后视线回到自然水平位置时正好面对那面墙的中心（墙顶牌位不会把视角带偏）。
 */
class HeadTracker(
    context: Context,
    private val rotationProvider: (() -> Int)? = null
) : SensorEventListener {

    private enum class Mode { NONE, ROTATION_VECTOR, GYRO }

    private val sensorManager =
        context.applicationContext.getSystemService(Context.SENSOR_SERVICE) as SensorManager

    private val lock = Any()
    private val latestQuat = floatArrayOf(0f, 0f, 0f, 1f)
    private var hasSample = false
    private var gyroLastTimestampNs = 0L

    private var mode = Mode.NONE
    private var worker: HandlerThread? = null
    private var sensorHandler: Handler? = null
    private var started = false

    // ---- 以下校准/姿态状态只在 GL 线程读写（start/stop 在 UI 线程且早于 GL 恢复） ----
    private var displayRotation = 0

    @Volatile
    private var pendingDisplayRotation = -1
    private var lastRotationPollNs = 0L

    private var provisionalInitialized = false
    private var provisionalYaw = 0f

    @Volatile
    private var fullCalibrated = false
    private val poseOffset = FloatArray(9) // M: 虚拟房间 → 传感器世界（行主序）

    @Volatile
    private var autoCalibrationActive = false
    private var autoWindowStartNs = 0L
    private var stableNs = 0L
    private var lastFrameNs = 0L
    private val prevRawW = FloatArray(9)
    private var havePrevRawW = false

    @Volatile
    private var hintVisible = false

    @Volatile
    private var hintProgress = 0f

    @Volatile
    private var calibrationSerial = 0

    /** 最近一次完整校准的来源：0 自动校准，1 回正牌，2 音量键/最近墙回正。 */
    @Volatile
    private var lastCalibrationCode = 0

    private var pendingNearestWall = false
    private var pendingPlaqueCalibration = false
    private val pendingTargetDir = FloatArray(3)

    // GL 线程复用缓冲
    private val deviceToWorld = FloatArray(9)
    private val rawW = FloatArray(9)
    private val finalWt = FloatArray(9)
    private val finalBasis = FloatArray(9)
    private val tmpUp = FloatArray(3)
    private val result = FloatArray(9)
    private val desiredScratch = FloatArray(9)

    val hasSensor: Boolean
        get() = mode != Mode.NONE

    /** GL 线程读取：是否显示“自动校准中”的提示条。 */
    val shouldShowCalibrationHint: Boolean
        get() = hintVisible

    /** GL 线程读取：自动校准保持进度 0..1，用于提示条底部进度条。 */
    val calibrationHintProgress: Float
        get() = hintProgress

    /** GL 线程读取：每次完整姿态校准成功递增，渲染器据此弹出回正 Toast。 */
    val calibrationCount: Int
        get() = calibrationSerial

    /** GL 线程读取：最近一次完整校准是否由自动稳定触发。 */
    val lastCalibrationWasAuto: Boolean
        get() = lastCalibrationCode == 0

    fun start(displayRotation: Int) {
        if (started) return
        this.displayRotation = displayRotation
        pendingDisplayRotation = -1
        lastRotationPollNs = 0L

        provisionalInitialized = false
        provisionalYaw = 0f
        fullCalibrated = false
        autoCalibrationActive = true
        autoWindowStartNs = 0L
        stableNs = 0L
        lastFrameNs = 0L
        havePrevRawW = false
        hintVisible = false
        hintProgress = 0f
        pendingNearestWall = false
        pendingPlaqueCalibration = false

        hasSample = false
        synchronized(lock) {
            latestQuat[0] = 0f; latestQuat[1] = 0f; latestQuat[2] = 0f; latestQuat[3] = 1f
            gyroLastTimestampNs = 0L
        }

        val ht = HandlerThread("HeadSensor").apply { start() }
        val handler = Handler(ht.looper)
        worker = ht
        sensorHandler = handler

        var registered = false
        setMode(Mode.NONE)

        val game = sensorManager.getDefaultSensor(Sensor.TYPE_GAME_ROTATION_VECTOR)
        if (game != null) {
            registered = sensorManager.registerListener(this, game, SensorManager.SENSOR_DELAY_FASTEST, handler)
            if (registered) setMode(Mode.ROTATION_VECTOR)
        }
        if (!registered) {
            val rot = sensorManager.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR)
            if (rot != null) {
                registered = sensorManager.registerListener(this, rot, SensorManager.SENSOR_DELAY_FASTEST, handler)
                if (registered) setMode(Mode.ROTATION_VECTOR)
            }
        }
        if (!registered) {
            val gyro = sensorManager.getDefaultSensor(Sensor.TYPE_GYROSCOPE)
            if (gyro != null) {
                registered = sensorManager.registerListener(this, gyro, SensorManager.SENSOR_DELAY_FASTEST, handler)
                if (registered) setMode(Mode.GYRO)
            }
        }

        if (!registered) {
            ht.quitSafely()
            worker = null
            sensorHandler = null
            setMode(Mode.NONE)
            autoCalibrationActive = false
            hintVisible = false
        }
        started = true
    }

    fun stop() {
        if (!started) return
        started = false
        autoCalibrationActive = false
        hintVisible = false
        hintProgress = 0f
        runCatching { sensorManager.unregisterListener(this) }
        worker?.quitSafely()
        worker = null
        sensorHandler = null
        setMode(Mode.NONE)
    }

    private fun setMode(m: Mode) {
        mode = m
    }

    /** 屏幕旋转变化（sensorLandscape 下 90↔270 或配置回调）。GL 线程每帧也会主动轮询真实旋转。 */
    fun updateDisplayRotation(rotation: Int) {
        pendingDisplayRotation = rotation
    }

    /** 长按音量键：把当前正前方校准为最近一面墙的中心并调平水平线。 */
    fun requestRecenterToNearestWall() {
        pendingNearestWall = true
    }

    /** 兼容旧调用名。 */
    fun requestRecenter() {
        requestRecenterToNearestWall()
    }

    /**
     * 注视「视角回正」牌触发：plaqueDirection 为该牌中心在虚拟房间中的方向（眼位原点指向牌中心）。
     * 校准后视线从牌位回到自然水平位置时，正好面对该牌所在墙的中心且水平线调平。
     */
    fun requestCalibrationToPlaqueDirection(plaqueDirection: Vec3) {
        val n = plaqueDirection.normalized()
        pendingTargetDir[0] = n.x
        pendingTargetDir[1] = n.y
        pendingTargetDir[2] = n.z
        pendingPlaqueCalibration = true
    }

    /** 用户已经开始注视/放大等交互时，取消尚未完成的自动校准，避免过程中画面突然跳转。 */
    fun cancelAutoCalibration() {
        autoCalibrationActive = false
        hintVisible = false
        hintProgress = 0f
    }

    override fun onSensorChanged(event: SensorEvent) {
        when (event.sensor.type) {
            Sensor.TYPE_GAME_ROTATION_VECTOR, Sensor.TYPE_ROTATION_VECTOR -> {
                val v = event.values
                if (v.size < 3) return
                val x = v[0]
                val y = v[1]
                val z = v[2]
                var w: Float
                if (v.size >= 4) {
                    w = v[3]
                } else {
                    val rem = 1f - x * x - y * y - z * z
                    w = if (rem > 0f) sqrt(rem) else 0f
                }
                var inv = 1f / sqrt(x * x + y * y + z * z + w * w)
                if (!inv.isFinite()) {
                    inv = 1f
                    w = 1f
                }
                synchronized(lock) {
                    latestQuat[0] = x * inv
                    latestQuat[1] = y * inv
                    latestQuat[2] = z * inv
                    latestQuat[3] = w * inv
                    hasSample = true
                }
            }

            Sensor.TYPE_GYROSCOPE -> {
                val v = event.values
                if (v.size < 3) return
                val wx = v[0]
                val wy = v[1]
                val wz = v[2]
                synchronized(lock) {
                    val prev = gyroLastTimestampNs
                    gyroLastTimestampNs = event.timestamp
                    if (prev != 0L) {
                        val dt = ((event.timestamp - prev) * 1e-9f).coerceIn(0f, 0.05f)
                        if (dt > 0f) {
                            val qx = latestQuat[0]
                            val qy = latestQuat[1]
                            val qz = latestQuat[2]
                            val qw = latestQuat[3]
                            val dx = 0.5f * wx * dt
                            val dy = 0.5f * wy * dt
                            val dz = 0.5f * wz * dt
                            // q_new = q ⊗ dq，dq = (dx,dy,dz,1) 表示机体坐标系增量旋转
                            var nx = qw * dx + qx + qy * dz - qz * dy
                            var ny = qw * dy - qx * dz + qy + qz * dx
                            var nz = qw * dz + qx * dy - qy * dx + qz
                            var nw = qw - qx * dx - qy * dy - qz * dz
                            val inv = 1f / sqrt(nx * nx + ny * ny + nz * nz + nw * nw)
                            if (inv.isFinite()) {
                                nx *= inv; ny *= inv; nz *= inv; nw *= inv
                                latestQuat[0] = nx
                                latestQuat[1] = ny
                                latestQuat[2] = nz
                                latestQuat[3] = nw
                            }
                        }
                    }
                    hasSample = true
                }
            }
        }
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {
        // 不使用磁力计，不依赖精度事件。
    }

    /**
     * GL 线程每帧调用：返回行主序 3x3 world(虚拟房间)→display/camera 旋转矩阵。
     * @param nowNs 单调时钟纳秒（System.nanoTime），用于自动校准稳定检测与旋转轮询。
     */
    fun getViewRotation(out: FloatArray, nowNs: Long = System.nanoTime()) {
        val qx: Float
        val qy: Float
        val qz: Float
        val qw: Float
        val valid: Boolean
        synchronized(lock) {
            valid = hasSample
            qx = latestQuat[0]; qy = latestQuat[1]; qz = latestQuat[2]; qw = latestQuat[3]
        }
        if (!valid) {
            setIdentity(out)
            hintVisible = false
            return
        }

        // 1. 屏幕旋转：处理回调通知 + 主动轮询真实 Display 旋转（防止启动/切换时缓存过期）。
        val pending = pendingDisplayRotation
        if (pending >= 0) {
            pendingDisplayRotation = -1
            applyDisplayRotation(pending)
        }
        val provider = rotationProvider
        if (provider != null && (lastRotationPollNs == 0L || nowNs - lastRotationPollNs >= ROTATION_POLL_NS)) {
            lastRotationPollNs = nowNs
            val actual = runCatching { provider.invoke() }.getOrDefault(displayRotation)
            if (actual != displayRotation) applyDisplayRotation(actual)
        }

        // 2. 当前 raw 相机→世界矩阵 W。
        val r = OrientationMath.deviceToWorldFromQuaternion(qx, qy, qz, qw, deviceToWorld)
        OrientationMath.rawCameraToWorld(r, displayRotation, rawW)

        // 3. 未完成完整校准时，先以“重力+yaw”作为临时视角；并维护自动校准窗口。
        if (!fullCalibrated) {
            if (!provisionalInitialized) {
                val f = OrientationMath.rawForward(r, displayRotation)
                provisionalYaw = OrientationMath.yawOffsetForForward(f)
                provisionalInitialized = true
            }
            if (autoCalibrationActive) {
                if (autoWindowStartNs == 0L) autoWindowStartNs = nowNs
                if (nowNs - autoWindowStartNs > AUTO_WINDOW_NS) {
                    autoCalibrationActive = false
                    hintProgress = 0f
                    Log.d(TAG, "auto-calibration window expired; keeping provisional gravity+yaw view")
                }
            }
        }

        // 4. 手动校准请求优先：音量键 → 最近墙中心；回正牌 → 牌位参考方向。
        if (pendingNearestWall) {
            pendingNearestWall = false
            calibrateToNearestWall("volume-key")
        }
        if (pendingPlaqueCalibration) {
            pendingPlaqueCalibration = false
            val dir = Vec3(pendingTargetDir[0], pendingTargetDir[1], pendingTargetDir[2])
            OrientationMath.facingView(dir, desiredScratch)
            applyFullCalibration(desiredScratch, "recenter-plaque")
        }

        // 5. 自动校准：仅在尚未校准时、屏幕上方大致朝上且静止约 0.9 秒后触发。
        if (!fullCalibrated && autoCalibrationActive) {
            val upY = OrientationMath.worldUpInDisplay(rawW, tmpUp)[1]
            val upright = upY > AUTO_UPRIGHT_MIN
            val dtNs = if (lastFrameNs == 0L) 0L else (nowNs - lastFrameNs).coerceIn(0L, 200_000_000L)
            val dt = dtNs * 1e-9f
            var stableNow = false
            if (havePrevRawW && dt > 0f && upright) {
                var inner = 0f
                for (i in 0 until 9) inner += prevRawW[i] * rawW[i]
                val cosAngle = ((inner - 1f) * 0.5f).coerceIn(-1f, 1f)
                val angle = acos(cosAngle)
                val speed = angle / dt
                if (speed < AUTO_MAX_ANGULAR_SPEED_RAD_S) {
                    stableNs += dtNs
                    stableNow = true
                }
            }
            if (!stableNow) stableNs = 0L
            hintProgress = if (upright) (stableNs.toFloat() / AUTO_STABLE_NS).coerceIn(0f, 1f) else 0f
            System.arraycopy(rawW, 0, prevRawW, 0, 9)
            havePrevRawW = true
            lastFrameNs = nowNs

            if (upright && stableNs >= AUTO_STABLE_NS) {
                // 以当前正前方=0 号墙中心、当前屏幕上方=世界正上方。
                setIdentity(desiredScratch)
                applyFullCalibration(desiredScratch, "auto-stable")
            }
        }
        hintVisible = autoCalibrationActive && !fullCalibrated

        // 6. 输出最终视图。
        val wt = OrientationMath.transpose3(rawW, finalWt)
        if (fullCalibrated) {
            OrientationMath.multiply3(wt, poseOffset, result)
        } else {
            OrientationMath.yawRotation(provisionalYaw, finalBasis)
            OrientationMath.multiply3(wt, finalBasis, result)
        }
        System.arraycopy(result, 0, out, 0, 9)
    }

    private fun applyDisplayRotation(rotation: Int) {
        if (rotation == displayRotation) return
        displayRotation = rotation
        Log.d(TAG, "displayRotation -> " + rotation + " (fullCalibrated=" + fullCalibrated + ")")
        if (!fullCalibrated) {
            provisionalInitialized = false
            havePrevRawW = false
            stableNs = 0L
            lastFrameNs = 0L
        }
    }

    /** 以当前（校准前）虚拟前向的水面投影选择最近一面墙，然后完整校准到该墙中心、水平线调平。 */
    private fun calibrateToNearestWall(reason: String) {
        val wt = OrientationMath.transpose3(rawW)
        val cur: FloatArray
        if (fullCalibrated) {
            cur = OrientationMath.multiply3(wt, poseOffset)
        } else {
            cur = OrientationMath.multiply3(wt, OrientationMath.yawRotation(provisionalYaw))
        }
        // 当前虚拟前向（相机看向 -Z）：-row2(V) = (-V[6], -V[7], -V[8])。
        val fx = -cur[6]
        val fz = -cur[8]
        val targetDir = OrientationMath.nearestCardinalWallDirection(Vec3(fx, 0f, fz))
        OrientationMath.facingView(targetDir, desiredScratch)
        applyFullCalibration(desiredScratch, reason)
    }

    private fun applyFullCalibration(desiredView: FloatArray, reason: String) {
        OrientationMath.calibrationOffset(rawW, desiredView, poseOffset)
        fullCalibrated = true
        autoCalibrationActive = false
        hintVisible = false
        hintProgress = 0f
        stableNs = 0L
        lastCalibrationCode = when (reason) {
            "auto-stable" -> 0
            "recenter-plaque" -> 1
            else -> 2
        }
        calibrationSerial++
        Log.d(TAG, "full-pose calibrated by " + reason + " displayRotation=" + displayRotation)
    }

    private fun setIdentity(out: FloatArray) {
        out[0] = 1f; out[1] = 0f; out[2] = 0f
        out[3] = 0f; out[4] = 1f; out[5] = 0f
        out[6] = 0f; out[7] = 0f; out[8] = 1f
    }

    companion object {
        private const val TAG = "HeadTracker"
        private const val ROTATION_POLL_NS = 150_000_000L
        private const val AUTO_WINDOW_NS = 10_000_000_000L
        private const val AUTO_STABLE_NS = 900_000_000L
        /** 低于约 4.6°/s 的角速度视为“基本静止”。 */
        private const val AUTO_MAX_ANGULAR_SPEED_RAD_S = 0.08f
        /** 世界 +Y 在相机 up 轴上的分量 > 0.65：屏幕上方大致朝上（适合佩戴时自动校准）。 */
        private const val AUTO_UPRIGHT_MIN = 0.65f
    }
}
