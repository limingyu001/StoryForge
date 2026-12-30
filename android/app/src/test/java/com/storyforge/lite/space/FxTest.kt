package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class FxTest {

    @Test
    fun approach_movesTowardTargetMonotonically() {
        var v = 0f
        for (i in 0 until 300) {
            val next = Fx.approach(v, 1f, 10f, 0.016f)
            assertTrue("must not overshoot: next=$next", next <= 1f && next >= v)
            v = next
        }
        assertEquals(1f, v, 0.002f)
    }

    @Test
    fun approach_isFrameRateIndependent() {
        val oneStep = Fx.approach(0f, 1f, 8f, 0.1f)
        var many = 0f
        for (i in 0 until 10) many = Fx.approach(many, 1f, 8f, 0.01f)
        assertEquals(oneStep, many, 0.002f)
    }

    @Test
    fun approach_handlesInvalidInputs() {
        assertEquals(0.3f, Fx.approach(0.3f, 1f, 10f, 0f), 0f)
        assertEquals(0.3f, Fx.approach(0.3f, 1f, 10f, -1f), 0f)
        assertEquals(0.3f, Fx.approach(0.3f, 1f, 0f, 0.016f), 0f)
        assertEquals(0.3f, Fx.approach(0.3f, 1f, 10f, Float.NaN), 0f)
        assertEquals(1f, Fx.approach(Float.NaN, 1f, 10f, 0.016f), 0f)
        assertEquals(0.4f, Fx.approach(0.4f, Float.NaN, 10f, 0.016f), 0f)
    }

    @Test
    fun approach_supportsNegativeTargets() {
        var v = 1f
        repeat(200) { v = Fx.approach(v, -1f, 12f, 0.016f) }
        assertEquals(-1f, v, 0.002f)
    }

    @Test
    fun easeOutCubic_endpointsMidpointAndClamp() {
        assertEquals(0f, Fx.easeOutCubic(0f), 1e-6f)
        assertEquals(0.875f, Fx.easeOutCubic(0.5f), 1e-6f)
        assertEquals(1f, Fx.easeOutCubic(1f), 1e-6f)
        assertEquals(0f, Fx.easeOutCubic(-2f), 0f)
        assertEquals(1f, Fx.easeOutCubic(3f), 0f)
        var prev = 0f
        for (i in 0..100) {
            val v = Fx.easeOutCubic(i / 100f)
            assertTrue(v >= prev)
            prev = v
        }
    }

    @Test
    fun easeInOutCubic_symmetricAndClamped() {
        assertEquals(0f, Fx.easeInOutCubic(0f), 1e-6f)
        assertEquals(0.5f, Fx.easeInOutCubic(0.5f), 1e-6f)
        assertEquals(1f, Fx.easeInOutCubic(1f), 1e-6f)
        assertEquals(0.032f, Fx.easeInOutCubic(0.2f), 1e-5f)
        assertEquals(0.968f, Fx.easeInOutCubic(0.8f), 1e-5f)
        assertEquals(0f, Fx.easeInOutCubic(-1f), 0f)
        assertEquals(1f, Fx.easeInOutCubic(2f), 0f)
    }

    @Test
    fun easeOutBack_endpointsAndOvershoot() {
        assertEquals(0f, Fx.easeOutBack(0f), 1e-6f)
        assertEquals(1f, Fx.easeOutBack(1f), 1e-5f)
        assertTrue("should overshoot above 1", Fx.easeOutBack(0.6f) > 1f)
        assertEquals(0f, Fx.easeOutBack(-1f), 0f)
        assertEquals(1f, Fx.easeOutBack(2f), 1e-5f)
    }

    @Test
    fun pulse_decaysLinearlyThenZero() {
        assertEquals(1f, Fx.pulse(0f, 0.5f), 1e-6f)
        assertEquals(0.5f, Fx.pulse(0.25f, 0.5f), 1e-6f)
        assertEquals(0f, Fx.pulse(0.5f, 0.5f), 0f)
        assertEquals(0f, Fx.pulse(0.8f, 0.5f), 0f)
        assertEquals(0f, Fx.pulse(-0.1f, 0.5f), 0f)
        assertEquals(0f, Fx.pulse(0.1f, 0f), 0f)
        assertEquals(0f, Fx.pulse(Float.NaN, 0.5f), 0f)
    }

    @Test
    fun fadeInOut_fadesInHoldsAndFadesOut() {
        assertEquals(0f, Fx.fadeInOut(0f, 1.8f, 0.16f, 0.45f), 0f)
        assertEquals(1f, Fx.fadeInOut(0.6f, 1.8f, 0.16f, 0.45f), 1e-6f)
        assertEquals(1f, Fx.fadeInOut(1.35f, 1.8f, 0.16f, 0.45f), 1f)
        assertEquals(0f, Fx.fadeInOut(1.8f, 1.8f, 0.16f, 0.45f), 0f)
        assertEquals(0f, Fx.fadeInOut(2.5f, 1.8f, 0.16f, 0.45f), 0f)
        assertEquals(0f, Fx.fadeInOut(-0.1f, 1.8f, 0.16f, 0.45f), 0f)
        val entering = Fx.fadeInOut(0.08f, 1.8f, 0.16f, 0.45f)
        assertTrue(entering > 0.3f && entering < 0.8f)
        val leaving = Fx.fadeInOut(1.6f, 1.8f, 0.16f, 0.45f)
        assertTrue(leaving > 0.1f && leaving < 0.8f)
        assertEquals(0f, Fx.fadeInOut(1f, 0f, 0.16f, 0.45f), 0f)
    }

    @Test
    fun smoothstep_andClamp01() {
        assertEquals(0f, Fx.smoothstep(0f, 1f, -1f), 0f)
        assertEquals(1f, Fx.smoothstep(0f, 1f, 2f), 1f)
        assertEquals(0.5f, Fx.smoothstep(0f, 1f, 0.5f), 1e-6f)
        assertEquals(0f, Fx.smoothstep(2f, 2f, 1.9f), 0f)
        assertEquals(1f, Fx.smoothstep(2f, 2f, 2f), 0f)
        assertEquals(0f, Fx.clamp01(Float.NaN), 0f)
        assertEquals(0f, Fx.clamp01(-3f), 0f)
        assertEquals(1f, Fx.clamp01(9f), 0f)
        assertEquals(0.25f, Fx.clamp01(0.25f), 0f)
    }
}
