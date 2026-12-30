package com.storyforge.lite.space

import android.app.Activity
import android.graphics.Typeface
import android.graphics.Color
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.TextView
import java.util.Locale

/**
 * 普通模式可进入的空间校准页：瞳距 / 水平偏移 / 垂直偏移 / 视野 / 畸变，
 * 沿用 AlbumPro 默认值与范围并通过 CalibrationStore 持久化，下次进入空间生效。
 */
class CalibrationActivity : Activity() {
    private lateinit var ipdSeek: SeekBar
    private lateinit var hShiftSeek: SeekBar
    private lateinit var vShiftSeek: SeekBar
    private lateinit var fovSeek: SeekBar
    private lateinit var distortionSeek: SeekBar

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val loaded = CalibrationStore.load(this)

        val scroll = ScrollView(this).apply {
            setBackgroundColor(Color.rgb(24, 18, 14))
            isFillViewport = true
        }
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(28), dp(24), dp(28))
        }
        scroll.addView(container, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        container.addView(text("空间校准", 24f, Color.rgb(246, 236, 220), true))
        container.addView(text("瞳距、偏移、视野与畸变用于头显左右眼双画面；保存后在本机持久化。", 14f, Color.rgb(214, 197, 172), false).apply {
            setPadding(0, dp(8), 0, dp(20))
        })

        ipdSeek = addSlider(
            container, "瞳距（IPD）", 50, 75, (loaded.ipdMm - 50f).toInt().coerceIn(0, 25)
        ) { v -> String.format(Locale.US, "%d mm", v) }

        hShiftSeek = addSlider(
            container, "水平偏移", -12, 12, (loaded.horizontalShiftPercent + 12f).toInt().coerceIn(0, 24)
        ) { v -> String.format(Locale.US, "%+d%%", v) }

        vShiftSeek = addSlider(
            container, "垂直偏移", -12, 12, (loaded.verticalShiftPercent + 12f).toInt().coerceIn(0, 24)
        ) { v -> String.format(Locale.US, "%+d%%", v) }

        fovSeek = addSlider(
            container, "垂直视野（FOV）", 60, 100, (loaded.fovYDeg - 60f).toInt().coerceIn(0, 40)
        ) { v -> String.format(Locale.US, "%d°", v) }

        distortionSeek = addSlider(
            container, "镜片畸变校正", 0, 150, loaded.distortionPercent.toInt().coerceIn(0, 150)
        ) { v -> String.format(Locale.US, "%d%%", v) }

        container.addView(text("提示：参数在下次进入头显模式时生效；空间内也可注视回正牌或长按音量键回正。", 13f, Color.rgb(196, 178, 152), false).apply {
            setPadding(0, dp(18), 0, dp(16))
        })

        val buttons = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END
        }
        val resetBtn = button("恢复默认")
        resetBtn.setOnClickListener {
            ipdSeek.progress = 63 - 50
            hShiftSeek.progress = 12
            vShiftSeek.progress = 12
            fovSeek.progress = 75 - 60
            distortionSeek.progress = 100
        }
        val cancelBtn = button("取消").apply { setOnClickListener { finish() } }
        val saveBtn = button("保存").apply {
            setOnClickListener {
                val data = CalibrationData(
                    ipdMm = ipdSeek.progress + 50f,
                    horizontalShiftPercent = hShiftSeek.progress - 12f,
                    verticalShiftPercent = vShiftSeek.progress - 12f,
                    fovYDeg = fovSeek.progress + 60f,
                    distortionPercent = distortionSeek.progress.toFloat(),
                )
                CalibrationStore.save(this@CalibrationActivity, data)
                setResult(RESULT_OK)
                finish()
            }
        }
        buttons.addView(resetBtn)
        buttons.addView(cancelBtn)
        buttons.addView(saveBtn)
        container.addView(buttons, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        setContentView(scroll)
    }

    private fun addSlider(
        parent: LinearLayout,
        label: String,
        min: Int,
        max: Int,
        initial: Int,
        format: (Int) -> String,
    ): SeekBar {
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(10), 0, dp(4))
        }
        row.addView(text(label, 16f, Color.rgb(246, 236, 220), false), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        val value = text("", 16f, Color.rgb(236, 178, 78), true).apply {
            gravity = Gravity.END
            minWidth = dp(72)
        }
        row.addView(value)
        parent.addView(row, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        val gold = android.content.res.ColorStateList.valueOf(Color.rgb(236, 178, 78))
        val seek = SeekBar(this).apply {
            this.max = max - min
            progress = initial.coerceIn(0, max - min)
            progressTintList = gold
            thumbTintList = gold
        }
        seek.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(seekBar: SeekBar?, progress: Int, fromUser: Boolean) {
                value.text = format(progress + min)
            }
            override fun onStartTrackingTouch(seekBar: SeekBar?) {}
            override fun onStopTrackingTouch(seekBar: SeekBar?) {}
        })
        value.text = format(seek.progress + min)
        parent.addView(seek, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        return seek
    }

    private fun text(value: String, sizeSp: Float, color: Int, bold: Boolean): TextView =
        TextView(this).apply {
            text = value
            setTextColor(color)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp)
            if (bold) setTypeface(typeface, Typeface.BOLD)
        }

    private fun button(label: String): Button =
        Button(this).apply {
            text = label
            setTextColor(Color.rgb(246, 236, 220))
            setBackgroundColor(Color.rgb(66, 46, 35))
            setPadding(dp(18), dp(8), dp(18), dp(8))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                marginStart = dp(10)
            }
        }

    private fun dp(value: Int): Int =
        (value * resources.displayMetrics.density).toInt()
}
