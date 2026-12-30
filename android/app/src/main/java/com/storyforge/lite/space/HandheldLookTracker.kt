package com.storyforge.lite.space

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler
import android.os.HandlerThread
import kotlin.math.sqrt

/**
 * 手持模式“转手机看”的轻量姿态跟踪：
 * - 用旋转向量求相邻采样的世界系旋转增量，再用重力方向（重力/加速度传感器）投影出
 *   绕世界竖直轴的偏航增量与绕虚拟右轴的俯仰增量，忽略横滚，保证画面水平线始终水平；
 * - 起始朝向固定为正前方（0 号墙），因此手机平放、竖持或横持都从同一水平视角开始；
 * - 传感器增量累积后由 GL 线程每帧取走，与手指拖动偏移叠加。
 */
class HandheldLookTracker(context: Context) : SensorEventListener {
    private val sensorManager =
        context.applicationContext.getSystemService(Context.SENSOR_SERVICE) as SensorManager

    private val lock = Any()
    private var hasPrevR = false
    private val deltaVec = FloatArray(3)
    private val yawPitchScratch = FloatArray(2)
    private var warmupSamples = 0

    private val prevRMatrix = FloatArray(9)
    private var currentRMatrix = FloatArray(9)

    // 设备坐标系中的世界向上方向（重力反方向 / 加速度计静止读数），平滑滤波
    private var upDeviceX = 0f
    private var upDeviceY = 1f
    private var upDeviceZ = 0f
    private var haveUpDevice = false

    // 世界系中的向上方向与初始水平右轴（由首帧旋转矩阵与设备向上方向确定）
    private var upWorldX = 0f
    private var upWorldY = 1f
    private var upWorldZ = 0f
    private var right0X = 1f
    private var right0Y = 0f
    private var right0Z = 0f
    private var haveFrame = false

    private var accumYaw = 0f
    private var accumPitch = 0f
    private var virtualYaw = 0f

    private var worker: HandlerThread? = null
    private var sensorHandler: Handler? = null
    private var started = false
    private var rotMode = MODE_NONE

    @Volatile
    var hasSensor: Boolean = false
        private set

    fun start() {
        if (started) return
        started = true
        val ht = HandlerThread("HandheldLookSensor").apply { start() }
        val handler = Handler(ht.looper)
        worker = ht
        sensorHandler = handler
        synchronized(lock) {
            hasPrevR = false
            haveFrame = false
            haveUpDevice = false
            warmupSamples = 0
            accumYaw = 0f
            accumPitch = 0f
            virtualYaw = 0f
        }
        var registered = false
        val game = sensorManager.getDefaultSensor(Sensor.TYPE_GAME_ROTATION_VECTOR)
        if (game != null && sensorManager.registerListener(this, game, SensorManager.SENSOR_DELAY_GAME, handler)) {
            registered = true
            rotMode = MODE_ROTATION
        }
        if (!registered) {
            val rot = sensorManager.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR)
            if (rot != null && sensorManager.registerListener(this, rot, SensorManager.SENSOR_DELAY_GAME, handler)) {
                registered = true
                rotMode = MODE_ROTATION
            }
        }
        if (!registered) rotMode = MODE_NONE
        hasSensor = registered
        // 重力方向：优先 TYPE_GRAVITY，否则加速度计低通
        val gravity = sensorManager.getDefaultSensor(Sensor.TYPE_GRAVITY)
        if (gravity != null) {
            sensorManager.registerListener(this, gravity, SensorManager.SENSOR_DELAY_GAME, handler)
        } else {
            val accel = sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
            if (accel != null) sensorManager.registerListener(this, accel, SensorManager.SENSOR_DELAY_GAME, handler)
        }
    }

    fun stop() {
        if (!started) return
        started = false
        runCatching { sensorManager.unregisterListener(this) }
        worker?.quitSafely()
        worker = null
        sensorHandler = null
        rotMode = MODE_NONE
        hasSensor = false
    }

    /**
     * GL 线程每帧调用：取走自上次以来的 yaw/pitch 增量（弧度）。
     * out[0] 叠加到视角偏航（右为正），out[1] 叠加到视角俯仰（下为正，与拖动一致）。
     */
    fun consumeDeltas(out: FloatArray): Boolean {
        synchronized(lock) {
            val y = accumYaw
            val p = accumPitch
            accumYaw = 0f
            accumPitch = 0f
            if (!hasPrevR && y == 0f && p == 0f) return false
            out[0] = y
            out[1] = p
            return true
        }
    }

    fun reset() {
        synchronized(lock) {
            accumYaw = 0f
            accumPitch = 0f
            virtualYaw = 0f
        }
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}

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
                val r = OrientationMath.deviceToWorldFromQuaternion(x, y, z, w, currentRMatrix)
                synchronized(lock) {
                    if (!hasPrevR) {
                        System.arraycopy(r, 0, prevRMatrix, 0, 9)
                        hasPrevR = true
                        warmupSamples = 0
                        updateFrameLocked(r)
                    } else if (warmupSamples < WARMUP_SAMPLES) {
                        // 传感器启动后的前若干帧只同步基准，避免首帧抖动造成视角跳变
                        warmupSamples++
                        System.arraycopy(r, 0, prevRMatrix, 0, 9)
                        updateFrameLocked(r)
                    } else {
                        updateFrameLocked(r)
                        HandheldLookMath.deltaVector(prevRMatrix, r, deltaVec)
                        // 当前虚拟右轴：right0 绕 upWorld 旋转 -virtualYaw
                        rotateRightLocked()
                        HandheldLookMath.yawPitchDelta(
                            deltaVec[0], deltaVec[1], deltaVec[2],
                            upWorldX, upWorldY, upWorldZ,
                            rightWX, rightWY, rightWZ,
                            yawPitchScratch,
                        )
                        val yawStep = yawPitchScratch[0].coerceIn(-MAX_STEP, MAX_STEP)
                        val pitchStep = yawPitchScratch[1].coerceIn(-MAX_STEP, MAX_STEP)
                        accumYaw += yawStep
                        accumPitch += pitchStep
                        virtualYaw += yawStep
                        if (virtualYaw > PI_F) virtualYaw -= TWO_PI_F
                        if (virtualYaw < -PI_F) virtualYaw += TWO_PI_F
                        System.arraycopy(r, 0, prevRMatrix, 0, 9)
                    }
                }
            }
            Sensor.TYPE_GRAVITY, Sensor.TYPE_ACCELEROMETER -> {
                val v = event.values
                if (v.size < 3) return
                val len = sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
                if (len < 0.5f) return
                val nx = v[0] / len
                val ny = v[1] / len
                val nz = v[2] / len
                synchronized(lock) {
                    if (!haveUpDevice) {
                        upDeviceX = nx; upDeviceY = ny; upDeviceZ = nz
                        haveUpDevice = true
                    } else {
                        val k = 0.2f
                        upDeviceX += (nx - upDeviceX) * k
                        upDeviceY += (ny - upDeviceY) * k
                        upDeviceZ += (nz - upDeviceZ) * k
                        val l = sqrt(upDeviceX * upDeviceX + upDeviceY * upDeviceY + upDeviceZ * upDeviceZ)
                        if (l > 1e-5f) {
                            upDeviceX /= l; upDeviceY /= l; upDeviceZ /= l
                        }
                    }
                    if (hasPrevR) updateFrameLocked(prevRMatrix)
                }
            }
        }
    }

    private var rightWX = 1f
    private var rightWY = 0f
    private var rightWZ = 0f

    /** 用当前旋转矩阵 R 与设备向上方向求世界向上；首帧确定初始右轴。 */
    private fun updateFrameLocked(r: FloatArray) {
        var ux = 0f
        var uy = 1f
        var uz = 0f
        if (haveUpDevice) {
            // R * upDevice
            ux = r[0] * upDeviceX + r[1] * upDeviceY + r[2] * upDeviceZ
            uy = r[3] * upDeviceX + r[4] * upDeviceY + r[5] * upDeviceZ
            uz = r[6] * upDeviceX + r[7] * upDeviceY + r[8] * upDeviceZ
            val l = sqrt(ux * ux + uy * uy + uz * uz)
            if (l > 1e-5f) {
                ux /= l; uy /= l; uz /= l
            } else {
                ux = 0f; uy = 1f; uz = 0f
            }
        }
        upWorldX = ux; upWorldY = uy; upWorldZ = uz
        if (!haveFrame) {
            // 取任意与 upWorld 垂直的水平向量作为初始右轴
            var rx = 1f
            var ry = 0f
            var rz = 0f
            val dot = rx * ux + ry * uy + rz * uz
            rx -= ux * dot; ry -= uy * dot; rz -= uz * dot
            var l = sqrt(rx * rx + ry * ry + rz * rz)
            if (l < 1e-4f) {
                rx = 0f; ry = 0f; rz = 1f
                val d2 = rx * ux + ry * uy + rz * uz
                rx -= ux * d2; ry -= uy * d2; rz -= uz * d2
                l = sqrt(rx * rx + ry * ry + rz * rz)
            }
            if (l > 1e-5f) {
                right0X = rx / l; right0Y = ry / l; right0Z = rz / l
            }
            haveFrame = true
        }
        rotateRightLocked()
    }

    /** rightW = right0 绕 upWorld 旋转 -virtualYaw（罗德里格公式）。 */
    private fun rotateRightLocked() {
        val axisX = upWorldX; val axisY = upWorldY; val axisZ = upWorldZ
        val angle = -virtualYaw
        val c = kotlin.math.cos(angle.toDouble()).toFloat()
        val s = kotlin.math.sin(angle.toDouble()).toFloat()
        val vx = right0X; val vy = right0Y; val vz = right0Z
        val dot = axisX * vx + axisY * vy + axisZ * vz
        val cx = axisY * vz - axisZ * vy
        val cy = axisZ * vx - axisX * vz
        val cz = axisX * vy - axisY * vx
        rightWX = vx * c + cx * s + axisX * dot * (1f - c)
        rightWY = vy * c + cy * s + axisY * dot * (1f - c)
        rightWZ = vz * c + cz * s + axisZ * dot * (1f - c)
    }

    companion object {
        private const val MODE_NONE = 0
        private const val MODE_ROTATION = 1
        private const val PI_F = 3.1415927f
        private const val TWO_PI_F = 6.2831855f
        private const val WARMUP_SAMPLES = 12
        private const val MAX_STEP = 0.25f
    }
}
