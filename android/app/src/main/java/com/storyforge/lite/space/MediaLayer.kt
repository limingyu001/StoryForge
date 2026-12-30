package com.storyforge.lite.space

import android.opengl.GLES30
import kotlin.math.PI
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * 素材层：
 * - 墙面态：当前页素材按 WallLayout.layoutSingleWall 铺在正面墙上（圆角相纸卡、悬停暖金边/抬升）；
 * - 舞台态：同一批素材在墙面矩形与舞台目标（中央大屏英雄 + 同项目其他素材的环绕轨道）之间连续形变飞行。
 *   OPEN 从墙面错峰起飞，SWITCH 在舞台内重新排布（新英雄飞回中央、旧英雄回到轨道），CLOSE 沿原路径飞回墙面。
 * - 封面纹理复用 MediaTextureCache（现有缩略图/占位卡）；中央视频由 VideoTextureBridge 的 FBO 纹理提供。
 */
class MediaLayer(
    private val media: List<SpaceMedia>,
    private val peersByIndex: List<List<Int>>,
    private val res: GlResources,
    val cache: MediaTextureCache,
) {
    enum class Phase { IDLE, OPEN, STEADY, SWITCH, CLOSE }

    private data class Pose(
        val center: Vec3,
        val right: Vec3,
        val up: Vec3,
        val normal: Vec3,
        val halfW: Float,
        val halfH: Float,
    )

    private data class StageLayout(
        val poses: Map<Int, Pose>,
        val delays: Map<Int, Float>,
        val items: List<Int>,
    )

    private val aspects: List<Float> = media.map { it.aspect }
    private val model = FloatArray(16)
    private val hoverAnims = FloatArray(media.size)

    private var pageIndices: List<Int> = emptyList()
    private var wallRects: List<PhotoRect> = emptyList()
    private var wallCenters: Array<Vec3> = emptyArray()
    private var wallDirs: Array<Vec3> = emptyArray()
    private var pageFade = 1f

    var phase: Phase = Phase.IDLE
        private set
    private var animLinear = 0f
    private var animDuration = OPEN_SECONDS
    private var panel: StagePanel? = null
    private var animItems: List<Int> = emptyList()
    private var startPoses: Map<Int, Pose> = emptyMap()
    private var endPoses: Map<Int, Pose> = emptyMap()
    private var delays: Map<Int, Float> = emptyMap()
    private var heroIndex = -1
    private var detailBlend = 0f
    private var detailKeyActive: String? = null

    /** 舞台显隐程度：0 = 完全墙面，1 = 完整舞台（用于压暗、按钮、光尘透明度）。 */
    val stageAmount: Float
        get() = when (phase) {
            Phase.IDLE -> 0f
            Phase.OPEN -> animLinear.coerceIn(0f, 1f)
            Phase.STEADY, Phase.SWITCH -> 1f
            Phase.CLOSE -> 1f - animLinear.coerceIn(0f, 1f)
        }

    val isStageRendering: Boolean get() = phase != Phase.IDLE
    val stagePanel: StagePanel? get() = panel
    val activeHeroIndex: Int get() = heroIndex
    val activeItems: Set<Int> get() = animItems.toSet()

    fun onSurfaceCreated() {
        detailBlend = 0f
        detailKeyActive = null
        for (i in pageIndices) cache.requestCover(media[i])
        for (i in animItems) cache.requestCover(media[i])
    }

    fun setPage(indices: List<Int>, rects: List<PhotoRect>) {
        pageIndices = indices
        wallRects = rects
        wallCenters = Array(rects.size) { i ->
            val r = rects[i]
            RoomSpec.wallPoint(r.wall, r.u, r.v, RoomSpec.CARD_OFFSET)
        }
        wallDirs = Array(rects.size) { i -> wallCenters[i].normalized() }
        pageFade = 0f
        for (i in pageIndices) cache.requestCover(media[i])
    }

    fun beginOpen(newPanel: StagePanel) {
        val layout = buildStageLayout(newPanel)
        val items = layout.items
        val starts = HashMap<Int, Pose>(items.size)
        for (idx in items) starts[idx] = wallPoseForIndex(idx)
        panel = newPanel
        heroIndex = newPanel.heroIndex
        animItems = items
        startPoses = starts
        endPoses = layout.poses
        delays = layout.delays
        phase = Phase.OPEN
        animLinear = 0f
        animDuration = OPEN_SECONDS
        detailBlend = 0f
        detailKeyActive = null
        for (idx in items) cache.requestCover(media[idx])
        requestDetailForHero()
    }

    fun beginSwitch(newPanel: StagePanel) {
        val oldPanel = panel
        if (oldPanel == null) {
            beginOpen(newPanel)
            return
        }
        val oldLayout = buildStageLayout(oldPanel)
        val newLayout = buildStageLayout(newPanel)
        val items = LinkedHashSet<Int>()
        items.addAll(oldLayout.items)
        items.addAll(newLayout.items)
        val starts = HashMap<Int, Pose>()
        val ends = HashMap<Int, Pose>()
        val d = HashMap<Int, Float>()
        for (idx in items) {
            starts[idx] = oldLayout.poses[idx] ?: wallPoseForIndex(idx)
            ends[idx] = newLayout.poses[idx] ?: wallPoseForIndex(idx)
            d[idx] = if (idx == oldPanel.heroIndex || idx == newPanel.heroIndex) {
                0f
            } else {
                0.03f + 0.07f * (((idx * 7) % 5) / 4f)
            }
        }
        panel = newPanel
        heroIndex = newPanel.heroIndex
        animItems = items.toList()
        startPoses = starts
        endPoses = ends
        delays = d
        phase = Phase.SWITCH
        animLinear = 0f
        animDuration = SWITCH_SECONDS
        detailBlend = 0f
        detailKeyActive = null
        for (idx in items) cache.requestCover(media[idx])
        requestDetailForHero()
    }

    fun beginClose() {
        val current = panel ?: return
        val layout = buildStageLayout(current)
        val items = layout.items
        val starts = HashMap<Int, Pose>(items.size)
        val ends = HashMap<Int, Pose>(items.size)
        for (idx in items) {
            starts[idx] = layout.poses[idx] ?: wallPoseForIndex(idx)
            ends[idx] = wallPoseForIndex(idx)
        }
        animItems = items
        startPoses = starts
        endPoses = ends
        delays = layout.delays
        phase = Phase.CLOSE
        animLinear = 0f
        animDuration = CLOSE_SECONDS
        detailBlend = 0f
        cache.requestDetail(null)
        detailKeyActive = null
    }

    fun update(dt: Float) {
        pageFade = (pageFade + dt * 4f).coerceIn(0f, 1f)
        if (phase == Phase.OPEN || phase == Phase.SWITCH || phase == Phase.CLOSE) {
            animLinear = (animLinear + dt / animDuration).coerceIn(0f, 1f)
            if (animLinear >= 1f) {
                when (phase) {
                    Phase.OPEN, Phase.SWITCH -> {
                        phase = Phase.STEADY
                        animLinear = 1f
                    }
                    Phase.CLOSE -> {
                        phase = Phase.IDLE
                        panel = null
                        heroIndex = -1
                        animItems = emptyList()
                        startPoses = emptyMap()
                        endPoses = emptyMap()
                        delays = emptyMap()
                        animLinear = 0f
                    }
                    else -> {}
                }
            }
        }
    }

    private fun requestDetailForHero() {
        val hero = media.getOrNull(heroIndex)
        if (hero != null && hero.fileType == "image") {
            cache.requestDetail(hero)
            detailKeyActive = hero.key
        } else {
            cache.requestDetail(null)
            detailKeyActive = null
        }
    }

    private fun buildStageLayout(panel: StagePanel): StageLayout {
        val hero = panel.heroIndex
        val poses = HashMap<Int, Pose>()
        val delaysOut = HashMap<Int, Float>()
        val items = ArrayList<Int>()
        if (hero !in media.indices) return StageLayout(emptyMap(), emptyMap(), emptyList())
        val heroPose = Pose(
            center = panel.origin + panel.normal * 0.002f,
            right = panel.right,
            up = panel.up,
            normal = panel.normal,
            halfW = panel.photoWidth * 0.5f,
            halfH = panel.photoHeight * 0.5f,
        )
        poses[hero] = heroPose
        delaysOut[hero] = 0f
        items.add(hero)
        val peers = peersByIndex.getOrElse(hero) { emptyList() }
            .filter { it != hero && it in media.indices }
        val tiles = FocusLayout.peerOrbitTiles(aspects, peers)
        for (tile in tiles) {
            val center = panel.origin + panel.right * tile.u + panel.up * tile.v - panel.normal * tile.depth
            poses[tile.photoIndex] = Pose(
                center = center,
                right = panel.right,
                up = panel.up,
                normal = panel.normal,
                halfW = tile.width * 0.5f,
                halfH = tile.height * 0.5f,
            )
            delaysOut[tile.photoIndex] = FocusLayout.orbitDelay(tile.ring, tile.photoIndex)
            items.add(tile.photoIndex)
        }
        return StageLayout(poses, delaysOut, items)
    }

    private fun wallPoseForIndex(index: Int): Pose {
        val local = pageIndices.indexOf(index)
        if (local >= 0 && local < wallRects.size) {
            val r = wallRects[local]
            return Pose(
                center = RoomSpec.wallPoint(r.wall, r.u, r.v, RoomSpec.CARD_OFFSET),
                right = RoomSpec.wallRights[r.wall],
                up = RoomSpec.wallUps[r.wall],
                normal = RoomSpec.wallNormals[r.wall],
                halfW = r.width * 0.5f,
                halfH = r.height * 0.5f,
            )
        }
        val page = index / SpaceCatalog.PAGE_SIZE
        val start = page * SpaceCatalog.PAGE_SIZE
        val end = minOf(start + SpaceCatalog.PAGE_SIZE, media.size)
        if (start >= end || index !in start until end) {
            return Pose(Vec3(0f, 0f, -RoomSpec.WALL_HALF), Vec3.RIGHT, Vec3.UP, Vec3(0f, 0f, 1f), 0.2f, 0.15f)
        }
        val indices = (start until end).toList()
        val raw = WallLayout.layoutSingleWall(indices.map { aspects[it] })
        val rects = WallLayout.limitCardSize(raw, RoomSpec.WALL_CARD_MAX_WIDTH, RoomSpec.WALL_CARD_MAX_HEIGHT)
        val r = rects[index - start]
        return Pose(
            center = RoomSpec.wallPoint(r.wall, r.u, r.v, RoomSpec.CARD_OFFSET),
            right = RoomSpec.wallRights[r.wall],
            up = RoomSpec.wallUps[r.wall],
            normal = RoomSpec.wallNormals[r.wall],
            halfW = r.width * 0.5f,
            halfH = r.height * 0.5f,
        )
    }

    private fun updateHover(highlightIndex: Int?, dt: Float) {
        for (i in hoverAnims.indices) {
            val target = if (i == highlightIndex) 1f else 0f
            hoverAnims[i] = Fx.approach(hoverAnims[i], target, 11f, dt)
        }
    }

    /**
     * 墙面态绘制当前页；[skipIndices] 在舞台开合期间跳过正在飞行的素材，避免重复绘制。
     */
    fun drawWall(
        viewProj: FloatArray,
        forward: Vec3,
        highlightIndex: Int?,
        time: Float,
        dt: Float,
        opacity: Float = 1f,
        skipIndices: Set<Int> = emptySet(),
    ) {
        cache.drainAndUpload(4)
        val wallOpacity = opacity.coerceIn(0f, 1f)
        if (wallOpacity <= 0.01f) return
        updateHover(highlightIndex, dt)

        for (i in pageIndices.indices) {
            val idx = pageIndices[i]
            if (idx in skipIndices) continue
            if (i < wallDirs.size && (forward dot wallDirs[i]) > 0.15f) cache.requestCover(media[idx])
        }

        // 悬停卡片背后的暖金柔光
        if (highlightIndex != null) {
            val local = pageIndices.indexOf(highlightIndex)
            if (local >= 0 && local < wallRects.size && highlightIndex !in skipIndices) {
                val hover = hoverAnims[highlightIndex]
                if (hover > 0.01f) {
                    val r = wallRects[local]
                    val wall = r.wall
                    val center = wallCenters[local] + RoomSpec.wallNormals[wall] * 0.004f
                    Mat4.modelFromBasis(
                        center, RoomSpec.wallRights[wall], RoomSpec.wallUps[wall], RoomSpec.wallNormals[wall],
                        r.width * 0.5f * 1.55f, r.height * 0.5f * 1.55f, model
                    )
                    GLES30.glDisable(GLES30.GL_DEPTH_TEST)
                    GLES30.glDepthMask(false)
                    GLES30.glEnable(GLES30.GL_BLEND)
                    GLES30.glBlendFunc(GLES30.GL_ONE, GLES30.GL_ONE)
                    GLES30.glUseProgram(res.auraProgram)
                    GLES30.glUniformMatrix4fv(res.auraViewProjLoc, 1, false, viewProj, 0)
                    GLES30.glUniformMatrix4fv(res.auraModelLoc, 1, false, model, 0)
                    GLES30.glUniform1f(res.auraFalloffLoc, 1.7f)
                    GLES30.glUniform4f(res.auraColorLoc, 1.0f, 0.70f, 0.30f, 0.62f * hover * wallOpacity)
                    res.quad.draw()
                    GLES30.glDisable(GLES30.GL_BLEND)
                    GLES30.glDepthMask(true)
                    GLES30.glEnable(GLES30.GL_DEPTH_TEST)
                }
            }
        }

        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
        GLES30.glDepthFunc(GLES30.GL_LEQUAL)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_SRC_ALPHA, GLES30.GL_ONE_MINUS_SRC_ALPHA)
        GLES30.glUseProgram(res.photoProgram)
        GLES30.glUniformMatrix4fv(res.photoViewProjLoc, 1, false, viewProj, 0)
        GLES30.glUniform1i(res.photoTexLoc, 0)
        GLES30.glUniform1i(res.photoTexAltLoc, 1)
        GLES30.glUniform1f(res.photoTexMixLoc, 0f)
        GLES30.glUniform1f(res.photoTimeLoc, time)
        GLES30.glUniform1f(res.photoModeLoc, 0f)
        GLES30.glUniform1f(res.photoOpacityLoc, wallOpacity)

        for (local in wallRects.indices) {
            val idx = pageIndices.getOrNull(local) ?: continue
            if (idx in skipIndices) continue
            val r = wallRects[local]
            val wall = r.wall
            val hover = hoverAnims[idx]
            val lift = 0.032f * hover
            val scale = 1f + 0.065f * hover
            val normal = RoomSpec.wallNormals[wall]
            Mat4.modelFromBasis(
                wallCenters[local], RoomSpec.wallRights[wall], RoomSpec.wallUps[wall], normal,
                r.width * 0.5f * scale, r.height * 0.5f * scale, model
            )
            if (lift != 0f) {
                model[12] += normal.x * lift
                model[13] += normal.y * lift
                model[14] += normal.z * lift
            }
            val texId = cache.coverTextureId(media[idx])
            GLES30.glUniformMatrix4fv(res.photoModelLoc, 1, false, model, 0)
            GLES30.glUniform1f(res.photoHighlightLoc, hover)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, texId)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, texId)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            res.quad.draw()
        }

        GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glDisable(GLES30.GL_BLEND)
    }

    fun drawFocusBackdrop(alpha: Float) {
        if (alpha <= 0.001f) return
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_SRC_ALPHA, GLES30.GL_ONE_MINUS_SRC_ALPHA)
        GLES30.glDepthMask(false)
        GLES30.glUseProgram(res.dimProgram)
        GLES30.glUniform1f(res.dimAlphaLoc, alpha.coerceIn(0f, 1f))
        res.quad.draw()
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
    }

    /**
     * 舞台/形变态绘制：OPEN 从墙面错峰飞向舞台，SWITCH 舞台内重排，CLOSE 沿原路径飞回。
     * [videoFboTex] 为当前中央视频帧纹理（0 表示尚无帧，回退封面）。
     */
    fun drawStage(
        viewProj: FloatArray,
        highlightIndex: Int?,
        time: Float,
        dt: Float,
        videoFboTex: Int,
        viewingRender: Boolean = false,
        renderAspect: Float = 16f / 9f,
    ) {
        cache.drainAndUpload(4)
        val p = panel ?: return
        updateHover(highlightIndex, dt)
        for (idx in animItems) cache.requestCover(media[idx])

        val hero = heroIndex
        val heroMedia = media.getOrNull(hero)
        val heroDetailTex = if (heroMedia != null && heroMedia.fileType == "image" &&
            cache.detailKey() == heroMedia.key && detailKeyActive == heroMedia.key
        ) cache.detailTextureId() else 0
        if (heroDetailTex != 0) {
            detailBlend = Fx.approach(detailBlend, 1f, 9f, dt)
        } else {
            detailBlend = 0f
        }

        val phaseNow = phase
        val lin = animLinear.coerceIn(0f, 1f)
        val arcAmp = if (phaseNow == Phase.SWITCH) 0.022f else 0.035f

        // 非英雄先画、英雄最后画（配合深度测试让外圈在更深处）
        val ordered = animItems.filter { it != hero } + listOfNotNull(animItems.find { it == hero })

        // 高亮素材的暖金柔光（墙/环绕通用）
        if (highlightIndex != null && highlightIndex in animItems) {
            val hover = hoverAnims[highlightIndex]
            if (hover > 0.01f) {
                val idx = highlightIndex
                if (idx in startPoses && idx in endPoses) {
                    val localT = itemProgress(idx, phaseNow, lin)
                    val pose = interpolatePose(startPoses[idx]!!, endPoses[idx]!!, localT, idx, time, phaseNow, arcAmp)
                    val center = pose.center + pose.normal * 0.004f
                    Mat4.modelFromBasis(
                        center, pose.right, pose.up, pose.normal,
                        pose.halfW * 1.55f, pose.halfH * 1.55f, model
                    )
                    GLES30.glDisable(GLES30.GL_DEPTH_TEST)
                    GLES30.glDepthMask(false)
                    GLES30.glEnable(GLES30.GL_BLEND)
                    GLES30.glBlendFunc(GLES30.GL_ONE, GLES30.GL_ONE)
                    GLES30.glUseProgram(res.auraProgram)
                    GLES30.glUniformMatrix4fv(res.auraViewProjLoc, 1, false, viewProj, 0)
                    GLES30.glUniformMatrix4fv(res.auraModelLoc, 1, false, model, 0)
                    GLES30.glUniform1f(res.auraFalloffLoc, 1.7f)
                    GLES30.glUniform4f(res.auraColorLoc, 1.0f, 0.70f, 0.30f, 0.62f * hover)
                    res.quad.draw()
                    GLES30.glDisable(GLES30.GL_BLEND)
                    GLES30.glDepthMask(true)
                    GLES30.glEnable(GLES30.GL_DEPTH_TEST)
                }
            }
        }

        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
        GLES30.glDepthFunc(GLES30.GL_LEQUAL)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_SRC_ALPHA, GLES30.GL_ONE_MINUS_SRC_ALPHA)
        GLES30.glUseProgram(res.photoProgram)
        GLES30.glUniformMatrix4fv(res.photoViewProjLoc, 1, false, viewProj, 0)
        GLES30.glUniform1i(res.photoTexLoc, 0)
        GLES30.glUniform1i(res.photoTexAltLoc, 1)
        GLES30.glUniform1f(res.photoTimeLoc, time)
        GLES30.glUniform1f(res.photoOpacityLoc, 1f)

        val renderFrame = viewingRender && videoFboTex != 0
        for (idx in ordered) {
            val start = startPoses[idx] ?: continue
            val end = endPoses[idx] ?: continue
            val m = media.getOrNull(idx) ?: continue
            val delay = delays[idx] ?: 0f
            val local = if (phaseNow == Phase.STEADY) 1f else FocusLayout.morphProgress(lin, delay)
            val t = Fx.easeInOutCubic(local)
            val pose = interpolatePose(start, end, t, idx, time, phaseNow, arcAmp)

            val isHero = idx == hero
            if (renderFrame && isHero) continue
            var texA: Int
            var texB: Int
            var texMix = 0f
            var mode = 0f
            val cover = cache.coverTextureId(m)
            if (isHero) {
                mode = when (phaseNow) {
                    Phase.STEADY, Phase.SWITCH -> 1f
                    Phase.OPEN -> t
                    Phase.CLOSE -> 1f - t
                    Phase.IDLE -> 1f
                }
                if (m.fileType == "video") {
                    texA = if (videoFboTex != 0) videoFboTex else cover
                    texB = cover
                    texMix = if (videoFboTex != 0) 0f else 1f
                } else if (heroDetailTex != 0 && detailBlend > 0.01f) {
                    texA = heroDetailTex
                    texB = cover
                    texMix = 1f - detailBlend
                } else {
                    texA = cover
                    texB = cover
                }
            } else {
                texA = cover
                texB = cover
            }

            val hover = if (isHero) 0f else hoverAnims[idx]
            Mat4.modelFromBasis(
                pose.center, pose.right, pose.up, pose.normal,
                pose.halfW, pose.halfH, model
            )
            GLES30.glUniformMatrix4fv(res.photoModelLoc, 1, false, model, 0)
            GLES30.glUniform1f(res.photoHighlightLoc, hover)
            GLES30.glUniform1f(res.photoModeLoc, mode)
            GLES30.glUniform1f(res.photoTexMixLoc, texMix)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, texA)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, texB)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            res.quad.draw()
        }

        // 查看成片：在中央大屏以成片宽高比显示导出视频帧（与素材视频互斥，共用同一 videoFboTex）。
        if (renderFrame) {
            val renderSize = FocusLayout.heroSize(renderAspect)
            val center = p.origin + p.normal * 0.006f
            Mat4.modelFromBasis(
                center, p.right, p.up, p.normal,
                renderSize[0] * 0.5f, renderSize[1] * 0.5f, model
            )
            GLES30.glUniformMatrix4fv(res.photoModelLoc, 1, false, model, 0)
            GLES30.glUniform1f(res.photoHighlightLoc, 0f)
            GLES30.glUniform1f(res.photoModeLoc, 1f)
            GLES30.glUniform1f(res.photoTexMixLoc, 0f)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, videoFboTex)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, videoFboTex)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            res.quad.draw()
        }

        GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glDisable(GLES30.GL_BLEND)
    }

    private fun itemProgress(idx: Int, phaseNow: Phase, lin: Float): Float {
        val delay = delays[idx] ?: 0f
        val local = if (phaseNow == Phase.STEADY) 1f else FocusLayout.morphProgress(lin, delay)
        return Fx.easeInOutCubic(local)
    }

    private fun interpolatePose(
        start: Pose,
        end: Pose,
        t: Float,
        idx: Int,
        time: Float,
        phaseNow: Phase,
        arcAmp: Float,
    ): Pose {
        val arc = arcAmp * (0.7f + 0.3f * ((idx % 5) / 4f)) * sin(PI.toFloat() * t)
        val bob = if (phaseNow == Phase.OPEN || phaseNow == Phase.STEADY || phaseNow == Phase.SWITCH) {
            Fx.smoothstep(0.90f, 1f, t) * 0.006f * sin(time * 0.8f + idx * 1.3f)
        } else {
            0f
        }
        val cx = start.center.x + (end.center.x - start.center.x) * t + end.normal.x * arc + end.up.x * bob
        val cy = start.center.y + (end.center.y - start.center.y) * t + end.normal.y * arc + end.up.y * bob
        val cz = start.center.z + (end.center.z - start.center.z) * t + end.normal.z * arc + end.up.z * bob
        val center = Vec3(cx, cy, cz)

        var rx = start.right.x + (end.right.x - start.right.x) * t
        var ry = start.right.y + (end.right.y - start.right.y) * t
        var rz = start.right.z + (end.right.z - start.right.z) * t
        var rl = sqrt(rx * rx + ry * ry + rz * rz)
        if (rl < 1e-6f) { rx = 1f; ry = 0f; rz = 0f; rl = 1f }
        rx /= rl; ry /= rl; rz /= rl

        var ux = start.up.x + (end.up.x - start.up.x) * t
        var uy = start.up.y + (end.up.y - start.up.y) * t
        var uz = start.up.z + (end.up.z - start.up.z) * t
        val dotRU = rx * ux + ry * uy + rz * uz
        ux -= rx * dotRU; uy -= ry * dotRU; uz -= rz * dotRU
        var ul = sqrt(ux * ux + uy * uy + uz * uz)
        if (ul < 1e-6f) { ux = 0f; uy = 1f; uz = 0f; ul = 1f }
        ux /= ul; uy /= ul; uz /= ul

        val nx = ry * uz - rz * uy
        val ny = rz * ux - rx * uz
        val nz = rx * uy - ry * ux
        val hw = start.halfW + (end.halfW - start.halfW) * t
        val hh = start.halfH + (end.halfH - start.halfH) * t
        return Pose(center, Vec3(rx, ry, rz), Vec3(ux, uy, uz), Vec3(nx, ny, nz), hw, hh)
    }

    companion object {
        const val OPEN_SECONDS = 0.72f
        const val SWITCH_SECONDS = 0.40f
        const val CLOSE_SECONDS = 0.55f
    }
}
