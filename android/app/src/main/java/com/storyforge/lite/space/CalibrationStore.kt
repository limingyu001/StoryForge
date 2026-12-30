package com.storyforge.lite.space

import android.content.Context

/** 头显校准参数。水平/垂直偏移以单眼视口的一半宽高为 100% 的 NDC 比例存储。 */
data class CalibrationData(
    val ipdMm: Float = DEFAULT_IPD_MM,
    val horizontalShiftPercent: Float = DEFAULT_H_OFFSET_PERCENT,
    val verticalShiftPercent: Float = DEFAULT_V_OFFSET_PERCENT,
    val fovYDeg: Float = DEFAULT_FOV_Y_DEG,
    val distortionPercent: Float = DEFAULT_DISTORTION_PERCENT
) {
    fun sanitized(): CalibrationData = CalibrationData(
        ipdMm = ipdMm.coerceIn(MIN_IPD_MM, MAX_IPD_MM),
        horizontalShiftPercent = horizontalShiftPercent.coerceIn(MIN_OFFSET_PERCENT, MAX_OFFSET_PERCENT),
        verticalShiftPercent = verticalShiftPercent.coerceIn(MIN_OFFSET_PERCENT, MAX_OFFSET_PERCENT),
        fovYDeg = fovYDeg.coerceIn(MIN_FOV_Y_DEG, MAX_FOV_Y_DEG),
        distortionPercent = distortionPercent.coerceIn(MIN_DISTORTION_PERCENT, MAX_DISTORTION_PERCENT)
    )

    /** 单眼水平 NDC 偏移大小（正值 = 双眼画面向外扩）。 */
    val horizontalShiftNdc: Float get() = sanitized().horizontalShiftPercent / 100f

    /** 单眼垂直 NDC 偏移（正值 = 画面上移）。 */
    val verticalShiftNdc: Float get() = sanitized().verticalShiftPercent / 100f

    val distortionScale: Float get() = sanitized().distortionPercent / 100f

    companion object {
        const val DEFAULT_IPD_MM = 63f
        const val DEFAULT_H_OFFSET_PERCENT = 0f
        const val DEFAULT_V_OFFSET_PERCENT = 0f
        const val DEFAULT_FOV_Y_DEG = 75f
        const val DEFAULT_DISTORTION_PERCENT = 100f

        const val MIN_IPD_MM = 50f
        const val MAX_IPD_MM = 75f
        const val MIN_OFFSET_PERCENT = -12f
        const val MAX_OFFSET_PERCENT = 12f
        const val MIN_FOV_Y_DEG = 60f
        const val MAX_FOV_Y_DEG = 100f
        const val MIN_DISTORTION_PERCENT = 0f
        const val MAX_DISTORTION_PERCENT = 150f

        /** 100% 畸变强度时的多项式系数：d(r) = 1 + k1*r^2 + k2*r^4。 */
        const val BASE_K1 = 0.25f
        const val BASE_K2 = 0.10f
        const val BASE_CHROMA = 0.0015f

        val DEFAULTS = CalibrationData()
    }
}

object CalibrationStore {
    private const val PREFS = "headset_calibration"
    private const val KEY_IPD = "ipd_mm"
    private const val KEY_H = "h_offset_percent"
    private const val KEY_V = "v_offset_percent"
    private const val KEY_FOV = "fov_y_deg"
    private const val KEY_DISTORTION = "distortion_percent"

    fun load(context: Context): CalibrationData {
        val p = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val d = CalibrationData(
            ipdMm = p.getFloat(KEY_IPD, CalibrationData.DEFAULT_IPD_MM),
            horizontalShiftPercent = p.getFloat(KEY_H, CalibrationData.DEFAULT_H_OFFSET_PERCENT),
            verticalShiftPercent = p.getFloat(KEY_V, CalibrationData.DEFAULT_V_OFFSET_PERCENT),
            fovYDeg = p.getFloat(KEY_FOV, CalibrationData.DEFAULT_FOV_Y_DEG),
            distortionPercent = p.getFloat(KEY_DISTORTION, CalibrationData.DEFAULT_DISTORTION_PERCENT)
        )
        return d.sanitized()
    }

    fun save(context: Context, data: CalibrationData) {
        val d = data.sanitized()
        context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putFloat(KEY_IPD, d.ipdMm)
            .putFloat(KEY_H, d.horizontalShiftPercent)
            .putFloat(KEY_V, d.verticalShiftPercent)
            .putFloat(KEY_FOV, d.fovYDeg)
            .putFloat(KEY_DISTORTION, d.distortionPercent)
            .apply()
    }
}
