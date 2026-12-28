package com.storyforge.lite.render

import android.content.Context
import com.storyforge.lite.data.StoryForgePaths
import java.io.File

/** Extracts bundled P4 assets (self-made BGM, self-check fixtures) into app-private files on demand. */
class RenderAssets(private val context: Context, private val paths: StoryForgePaths) {
    fun builtinBgmFile(): File = extract("bgm/builtin_bgm.ogg", File(File(paths.dataDir, "bgm"), "builtin_bgm.ogg"))

    fun checkAsset(name: String): File = extract("p4check/$name", File(File(paths.dataDir, "p4check"), name))

    private fun extract(assetPath: String, target: File): File {
        if (target.isFile && target.length() > 0L) return target
        target.parentFile?.mkdirs()
        context.assets.open(assetPath).use { input ->
            target.outputStream().use { output -> input.copyTo(output, 64 * 1024) }
        }
        return target
    }
}
