package com.storyforge.lite

import com.storyforge.lite.editing.TransformSupport
import com.storyforge.lite.render.TransformGeometry
import org.junit.Assert.assertEquals
import org.junit.Test

class TransformRenderMathTest {
    private fun eval(
        x: Double = 0.0,
        y: Double = 0.0,
        scale: Double = 1.0,
        rotation: Double = 0.0,
        opacity: Double = 1.0,
    ) = TransformSupport.Evaluated(x = x, y = y, scale = scale, rotation = rotation, opacity = opacity)

    @Test
    fun samplingMatchesPcZoomRotateTranslateGeometry() {
        val identity = TransformGeometry.sampling(eval(), 1920, 1080)
        assertEquals(0.25, TransformGeometry.sourceU(identity, 0.25, 0.7), 1e-9)
        assertEquals(0.7, TransformGeometry.sourceV(identity, 0.25, 0.7), 1e-9)
        assertEquals(1.0, identity.opacity, 1e-9)

        // scale=2 crops to the center half: output corner samples source (0.25, 0.25).
        val zoom = TransformGeometry.sampling(eval(scale = 2.0), 1920, 1080)
        assertEquals(0.25, TransformGeometry.sourceU(zoom, 0.0, 0.0), 1e-9)
        assertEquals(0.25, TransformGeometry.sourceV(zoom, 0.0, 0.0), 1e-9)
        assertEquals(0.5, TransformGeometry.sourceU(zoom, 0.5, 0.5), 1e-9)
        assertEquals(0.75, TransformGeometry.sourceV(zoom, 1.0, 1.0), 1e-9)

        // Clockwise 90deg: output point right of center samples source point above center (GL v > 0.5).
        val rotated = TransformGeometry.sampling(eval(rotation = 90.0), 1920, 1080)
        assertEquals(0.5, TransformGeometry.sourceU(rotated, 0.75, 0.5), 1e-9)
        assertEquals(0.75, TransformGeometry.sourceV(rotated, 0.75, 0.5), 1e-9)
        // Output point above center samples source point left of center.
        assertEquals(0.25, TransformGeometry.sourceU(rotated, 0.5, 0.75), 1e-9)
        assertEquals(0.5, TransformGeometry.sourceV(rotated, 0.5, 0.75), 1e-9)

        // x=+100 format px / 1920 shifts right; y=+108 down shifts down (GL ty negative).
        val shifted = TransformGeometry.sampling(eval(x = 192.0, y = 108.0), 1920, 1080)
        assertEquals(0.1, shifted.tx, 1e-9)
        assertEquals(-0.1, shifted.ty, 1e-9)
        assertEquals(0.5, TransformGeometry.sourceU(shifted, 0.6, 0.5), 1e-9)
        assertEquals(0.5, TransformGeometry.sourceV(shifted, 0.5, 0.4), 1e-9)

        // Aspect-corrected rotation: on a 16:9 frame a 90deg clockwise turn maps a point right of
        // center (0.1 of width) to the same pixel distance above center (0.1778 of height in GL v).
        val aspect = 16.0 / 9.0
        val rotatedWide = TransformGeometry.sampling(eval(rotation = 90.0), 1920, 1080)
        assertEquals(0.5, TransformGeometry.sourceU(rotatedWide, 0.6, 0.5, aspect), 1e-9)
        assertEquals(0.5 + 0.1 * aspect, TransformGeometry.sourceV(rotatedWide, 0.6, 0.5, aspect), 1e-9)
        // Inverse mapping of an output point above center lands left of center by the same pixel ratio.
        assertEquals(0.5 - 0.1777777777777778 / aspect, TransformGeometry.sourceU(rotatedWide, 0.5, 0.5 + 0.1777777777777778, aspect), 1e-9)
        assertEquals(0.5, TransformGeometry.sourceV(rotatedWide, 0.5, 0.5 + 0.1777777777777778, aspect), 1e-9)

        assertEquals(0.4, TransformGeometry.sampling(eval(opacity = 0.4), 1920, 1080).opacity, 1e-9)
        assertEquals(1.0, TransformGeometry.sampling(eval(opacity = 3.0), 1920, 1080).opacity, 1e-9)
        assertEquals(1.0, TransformGeometry.sampling(eval(scale = 0.0), 1920, 1080).l00, 1e-9)
    }
}
