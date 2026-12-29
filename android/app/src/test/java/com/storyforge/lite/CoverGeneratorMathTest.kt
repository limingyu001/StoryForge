package com.storyforge.lite

import com.storyforge.lite.render.CoverGenerator
import org.junit.Assert.assertEquals
import org.junit.Test

class CoverGeneratorMathTest {
    @Test
    fun cropPlanMatchesPcImageOpsFit() {
        // Landscape 16:9 source into 16:9 target scales to fill with no crop.
        val exact = CoverGenerator.cropPlan(1600, 900, 1280, 720)
        assertEquals(0.8, exact.scale, 1e-9)
        assertEquals(0.0, exact.srcLeft, 1e-9)
        assertEquals(0.0, exact.srcTop, 1e-9)
        assertEquals(1600.0, exact.srcWidth, 1e-9)
        assertEquals(900.0, exact.srcHeight, 1e-9)

        // Square source into 16:9 target crops top/bottom equally.
        val square = CoverGenerator.cropPlan(1000, 1000, 1280, 720)
        assertEquals(1.28, square.scale, 1e-9)
        assertEquals(0.0, square.srcLeft, 1e-9)
        assertEquals(218.75, square.srcTop, 1e-9)
        assertEquals(1000.0, square.srcWidth, 1e-9)
        assertEquals(562.5, square.srcHeight, 1e-9)

        // Tall source into 16:9 target crops left/right equally.
        val tall = CoverGenerator.cropPlan(1080, 1920, 720, 1280)
        assertEquals(720.0 / 1080.0, tall.scale, 1e-9)
        assertEquals(0.0, tall.srcTop, 1e-9)
        assertEquals(1080.0, tall.srcWidth, 1e-9)
        assertEquals(1920.0, tall.srcHeight, 1e-9)
    }
}
