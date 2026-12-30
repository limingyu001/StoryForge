package com.storyforge.lite.space

import kotlin.math.sqrt

enum class SpaceAction {
    OPEN_MEDIA,
    SWITCH_HERO,
    BACK_TO_WALL,
    RECENTER,
    EXIT_DOOR,
    PAGE_PREV,
    PAGE_NEXT,
    TOGGLE_PLAY,
    START_ANALYSIS,
    START_AUTO_CUT,
    VIEW_RENDER,
    OPEN_PROJECT_EDIT,
    JUMP_PROJECT,
    TOGGLE_VOICE,
    CONFIRM_ACTION,
    CANCEL_ACTION
}

sealed class GazeTarget {
    data class WallItem(val index: Int) : GazeTarget()
    data class OrbitItem(val index: Int) : GazeTarget()
    data class Recenter(val wall: Int) : GazeTarget()
    object PagePrev : GazeTarget()
    object PageNext : GazeTarget()
    object Door : GazeTarget()
    object BackButton : GazeTarget()
    object PlayPause : GazeTarget()
    object StartAnalysis : GazeTarget()
    object AutoCutButton : GazeTarget()
    object ViewRenderButton : GazeTarget()
    object OpenEditButton : GazeTarget()
    data class StatusRow(val projectId: String) : GazeTarget()
    object VoiceToggle : GazeTarget()
    object ConfirmAction : GazeTarget()
    object CancelAction : GazeTarget()
}

/** 确认卡所在平面：origin 为卡片中心，right/up 为卡片轴，normal 朝向观察者。 */
data class ConfirmPanel(
    val origin: Vec3,
    val right: Vec3,
    val up: Vec3,
    val normal: Vec3,
)

/**
 * 舞台平面：中央大屏（origin 为英雄素材中心）与环绕轨道、下方按钮牌共用同一朝向观察者的基。
 */
data class StagePanel(
    val heroIndex: Int,
    val origin: Vec3,
    val right: Vec3,
    val up: Vec3,
    val normal: Vec3,
    val photoWidth: Float,
    val photoHeight: Float,
    val backCenterU: Float,
    val backCenterV: Float,
    val backWidth: Float,
    val backHeight: Float,
    val playCenterU: Float,
    val playCenterV: Float,
    val playWidth: Float,
    val playHeight: Float
)

data class GazeUpdate(
    val target: GazeTarget?,
    val progress: Float,
    val hitDistance: Float,
    val firedAction: SpaceAction?
)

/**
 * 注视/点按命中与停留控制器（纯 Kotlin/JVM）：
 * - 墙面态：素材卡、翻页牌、页码牌、四面墙回正牌、身后的门；
 * - 舞台态：同项目环绕素材、下方返回素材墙与播放/暂停按钮；
 * - 头显模式按 dwellSeconds（默认 1.3s）累计并触发，移开清零；手持模式不累计停留，
 *   由 [tap] 直接触发当前准星命中的目标。
 */
class GazeController(
    private val aspects: List<Float>,
    private val peersByIndex: List<List<Int>>,
    val dwellSeconds: Float = DEFAULT_DWELL_SECONDS
) {
    var wallRects: List<PhotoRect> = emptyList()
        private set
    var wallIndices: List<Int> = emptyList()
        private set
    var pageIndex: Int = 0
        private set
    var pageCount: Int = 1
        private set

    var stagePanel: StagePanel? = null
        private set
    var orbitTiles: List<OrbitTile> = emptyList()
        private set

    val isStage: Boolean get() = stagePanel != null
    val canPrev: Boolean get() = wallRects.isNotEmpty() && pageIndex > 0
    val canNext: Boolean get() = wallRects.isNotEmpty() && pageIndex < pageCount - 1

    /** 舞台关闭动画期间锁住输入，避免在飞回途中误触墙面目标。 */
    var inputLocked: Boolean = false
        private set

    private var dwellTarget: GazeTarget? = null
    private var dwellTime = 0f
    private var currentTarget: GazeTarget? = null
    private var lastDir: Vec3 = Vec3.FORWARD
    private var lastRight: Vec3 = Vec3.RIGHT
    private var lastUp: Vec3 = Vec3.UP
    private var lastHitDistance = NO_TARGET_DISTANCE_WALL

    private var rearmAfterStage = false
    private var blockedIndex = NO_INDEX

    private var analysisStartAvailable = false
    private var viewRenderAvailable = false
    private var statusRowProjects: List<String> = emptyList()
    private var suppressTarget: GazeTarget? = null

    private var confirmPanel: ConfirmPanel? = null
    private var confirmAwayTime = 0f
    private var confirmShownAge = 0f

    val hasConfirm: Boolean get() = confirmPanel != null
    val confirmPanelState: ConfirmPanel? get() = confirmPanel

    /** 干活确认卡：模态接管注视/点按，显示期间其他世界目标不参与命中。 */
    fun openConfirm(dir: Vec3, right: Vec3, up: Vec3) {
        val f = dir.normalized()
        val r = right.normalized()
        val u = up.normalized()
        val normal = (r cross u).normalized()
        confirmPanel = ConfirmPanel(f * FocusLayout.CONFIRM_DISTANCE, r, u, normal)
        confirmAwayTime = 0f
        confirmShownAge = 0f
        dwellTarget = null
        dwellTime = 0f
        currentTarget = null
        suppressTarget = null
    }

    fun closeConfirm() {
        confirmPanel = null
        confirmAwayTime = 0f
        confirmShownAge = 0f
        dwellTarget = null
        dwellTime = 0f
        currentTarget = null
    }

    fun setWall(rects: List<PhotoRect>, itemIndices: List<Int>, pageIndex: Int, pageCount: Int) {
        wallRects = rects.toList()
        wallIndices = itemIndices.toList()
        this.pageIndex = if (pageCount <= 0) 0 else pageIndex.coerceIn(0, pageCount - 1)
        this.pageCount = pageCount.coerceAtLeast(0)
        dwellTarget = null
        dwellTime = 0f
        currentTarget = null
    }

    fun setInputLocked(locked: Boolean) {
        inputLocked = locked
        if (locked) {
            dwellTarget = null
            dwellTime = 0f
            currentTarget = null
            suppressTarget = null
        }
    }

    /** 更新舞台右侧分析牌与查看成片按钮是否可触发（不满足时按钮仍绘制但不可命中）。 */
    fun setStageActions(startAnalysisAvailable: Boolean, viewRenderAvailable: Boolean) {
        this.analysisStartAvailable = startAnalysisAvailable
        this.viewRenderAvailable = viewRenderAvailable
    }

    /** 状态板可见任务行对应的项目 id（最多 6 行，顺序与状态板绘制一致）。 */
    fun setStatusRows(projectIds: List<String>) {
        val next = projectIds.take(SpaceTaskRules.MAX_ROWS)
        if (next == statusRowProjects) return
        statusRowProjects = next
        val suppressed = suppressTarget
        if (suppressed is GazeTarget.StatusRow && next.none { it == suppressed.projectId }) {
            suppressTarget = null
        }
        if (currentTarget is GazeTarget.StatusRow || dwellTarget is GazeTarget.StatusRow) {
            dwellTarget = null
            dwellTime = 0f
            currentTarget = null
        }
    }

    /** 注视状态板项目行/跳转后：把指定素材设为中央英雄；[reposition] 为 true 时按传入相机基重新放置舞台。 */
    fun openHero(index: Int, dir: Vec3, right: Vec3, up: Vec3, reposition: Boolean = false): Boolean {
        if (index !in aspects.indices) return false
        val panel = stagePanel
        stagePanel = if (panel != null && !reposition) {
            val hero = FocusLayout.heroSize(aspectAt(index))
            panel.copy(heroIndex = index, photoWidth = hero[0], photoHeight = hero[1])
        } else {
            createStagePanel(index, dir, right, up)
        }
        orbitTiles = buildOrbitTiles(index)
        rearmAfterStage = false
        blockedIndex = NO_INDEX
        dwellTarget = null
        dwellTime = 0f
        currentTarget = null
        suppressTarget = null
        return true
    }

    fun resetDwell() {
        if (stagePanel == null) {
            dwellTarget = null
            dwellTime = 0f
            currentTarget = null
        }
    }

    /** 系统返回键：舞台态先关闭返回墙面（屏蔽同一素材的立即重新停留），墙面态返回 false。 */
    fun closeStageFromBackKey(): Boolean {
        val panel = stagePanel ?: return false
        stagePanel = null
        orbitTiles = emptyList()
        rearmAfterStage = true
        blockedIndex = panel.heroIndex
        dwellTarget = null
        dwellTime = 0f
        currentTarget = null
        return true
    }

    /** 回正/音量键长按：强制关闭舞台回墙面，不设置防重复停留屏蔽。 */
    fun forceCloseStage(): Boolean {
        if (stagePanel == null) return false
        stagePanel = null
        orbitTiles = emptyList()
        rearmAfterStage = false
        blockedIndex = NO_INDEX
        dwellTarget = null
        dwellTime = 0f
        currentTarget = null
        return true
    }

    /**
     * 手持模式点按：直接触发当前准星命中的目标；没有目标或锁定时返回 null。
     */
    fun tap(): SpaceAction? {
        if (confirmPanel != null) {
            val target = currentTarget
            val action = when (target) {
                GazeTarget.ConfirmAction -> SpaceAction.CONFIRM_ACTION
                GazeTarget.CancelAction -> SpaceAction.CANCEL_ACTION
                else -> SpaceAction.CANCEL_ACTION
            }
            closeConfirm()
            return action
        }
        if (inputLocked) return null
        val target = currentTarget ?: return null
        val action = fire(target, lastDir, lastRight, lastUp)
        dwellTarget = null
        dwellTime = 0f
        currentTarget = null
        return action
    }

    fun update(forward: Vec3, right: Vec3, up: Vec3, dtSeconds: Float, dwellEnabled: Boolean = true): GazeUpdate {
        val dt = if (dtSeconds.isFinite() && dtSeconds > 0f) dtSeconds else 0f
        val dir = forward.normalized()
        val r = right.normalized()
        val u = up.normalized()
        lastDir = dir
        lastRight = r
        lastUp = u

        val confirm = confirmPanel
        if (confirm != null) {
            confirmShownAge += dt
            var bestT = Float.MAX_VALUE
            var bestTarget: GazeTarget? = null
            val confirmCenter = confirm.origin + confirm.right * FocusLayout.CONFIRM_CONFIRM_U +
                confirm.up * FocusLayout.CONFIRM_BUTTON_V
            val confirmT = rayRectDistance(
                dir.x, dir.y, dir.z,
                confirmCenter, confirm.normal, confirm.right, confirm.up,
                FocusLayout.CONFIRM_BUTTON_HALF_W, FocusLayout.CONFIRM_BUTTON_HALF_H
            )
            if (confirmT > 0f && confirmT < bestT) {
                bestT = confirmT
                bestTarget = GazeTarget.ConfirmAction
            }
            val cancelCenter = confirm.origin + confirm.right * FocusLayout.CONFIRM_CANCEL_U +
                confirm.up * FocusLayout.CONFIRM_BUTTON_V
            val cancelT = rayRectDistance(
                dir.x, dir.y, dir.z,
                cancelCenter, confirm.normal, confirm.right, confirm.up,
                FocusLayout.CONFIRM_BUTTON_HALF_W, FocusLayout.CONFIRM_BUTTON_HALF_H
            )
            if (cancelT > 0f && cancelT < bestT) {
                bestT = cancelT
                bestTarget = GazeTarget.CancelAction
            }
            if (bestTarget == null) confirmAwayTime += dt else confirmAwayTime = 0f
            if (dwellEnabled && confirmShownAge >= FocusLayout.CONFIRM_GRACE_SECONDS &&
                confirmAwayTime >= FocusLayout.CONFIRM_AWAY_CANCEL_SECONDS
            ) {
                closeConfirm()
                return GazeUpdate(null, 0f, FocusLayout.CONFIRM_DISTANCE, SpaceAction.CANCEL_ACTION)
            }
            if (bestTarget != null && dwellEnabled) {
                if (bestTarget == dwellTarget) {
                    dwellTime += dt
                } else {
                    dwellTarget = bestTarget
                    dwellTime = dt
                }
                if (dwellTime >= dwellSeconds - FIRE_EPS) {
                    val fired = if (bestTarget == GazeTarget.ConfirmAction) {
                        SpaceAction.CONFIRM_ACTION
                    } else {
                        SpaceAction.CANCEL_ACTION
                    }
                    closeConfirm()
                    return GazeUpdate(bestTarget, 1f, bestT, fired)
                }
                currentTarget = bestTarget
                lastHitDistance = bestT
                val progress = if (dwellSeconds > 0f) (dwellTime / dwellSeconds).coerceIn(0f, 1f) else 1f
                return GazeUpdate(bestTarget, progress, bestT, null)
            }
            dwellTarget = bestTarget
            dwellTime = 0f
            currentTarget = bestTarget
            lastHitDistance = if (bestTarget != null) bestT else FocusLayout.CONFIRM_DISTANCE
            return GazeUpdate(bestTarget, 0f, lastHitDistance, null)
        }

        if (inputLocked) {
            currentTarget = null
            return GazeUpdate(null, 0f, NO_TARGET_DISTANCE_WALL, null)
        }

        var target: GazeTarget? = null
        var hitT = 0f
        val panel = stagePanel
        if (panel != null) {
            var bestT = Float.MAX_VALUE
            var bestTarget: GazeTarget? = null

            for (tile in orbitTiles) {
                val center = panel.origin + panel.right * tile.u + panel.up * tile.v - panel.normal * tile.depth
                val t = rayRectDistance(
                    dir.x, dir.y, dir.z,
                    center, panel.normal, panel.right, panel.up,
                    tile.width * 0.5f, tile.height * 0.5f
                )
                if (t > 0f && t < bestT) {
                    bestT = t
                    bestTarget = GazeTarget.OrbitItem(tile.photoIndex)
                }
            }

            val backCenter = panel.origin + panel.right * panel.backCenterU + panel.up * panel.backCenterV
            val backT = rayRectDistance(
                dir.x, dir.y, dir.z,
                backCenter, panel.normal, panel.right, panel.up,
                panel.backWidth * 0.5f, panel.backHeight * 0.5f
            )
            if (backT > 0f && backT < bestT) {
                bestT = backT
                bestTarget = GazeTarget.BackButton
            }

            val playCenter = panel.origin + panel.right * panel.playCenterU + panel.up * panel.playCenterV
            val playT = rayRectDistance(
                dir.x, dir.y, dir.z,
                playCenter, panel.normal, panel.right, panel.up,
                panel.playWidth * 0.5f, panel.playHeight * 0.5f
            )
            if (playT > 0f && playT < bestT) {
                bestT = playT
                bestTarget = GazeTarget.PlayPause
            }

            if (analysisStartAvailable) {
                val c = panel.origin + panel.right * FocusLayout.ANALYSIS_BUTTON_CENTER_U +
                    panel.up * FocusLayout.ANALYSIS_BUTTON_CENTER_V
                val t = rayRectDistance(
                    dir.x, dir.y, dir.z,
                    c, panel.normal, panel.right, panel.up,
                    FocusLayout.ANALYSIS_BUTTON_WIDTH * 0.5f, FocusLayout.ANALYSIS_BUTTON_HEIGHT * 0.5f
                )
                if (t > 0f && t < bestT) {
                    bestT = t
                    bestTarget = GazeTarget.StartAnalysis
                }
            }
            run {
                val c = panel.origin + panel.right * FocusLayout.AUTO_CUT_BUTTON_CENTER_U +
                    panel.up * FocusLayout.STAGE_BUTTON_ROW_V
                val t = rayRectDistance(
                    dir.x, dir.y, dir.z,
                    c, panel.normal, panel.right, panel.up,
                    FocusLayout.AUTO_CUT_BUTTON_WIDTH * 0.5f, FocusLayout.AUTO_CUT_BUTTON_HEIGHT * 0.5f
                )
                if (t > 0f && t < bestT) {
                    bestT = t
                    bestTarget = GazeTarget.AutoCutButton
                }
            }
            if (viewRenderAvailable) {
                val c = panel.origin + panel.right * FocusLayout.VIEW_RENDER_BUTTON_CENTER_U +
                    panel.up * FocusLayout.STAGE_BUTTON_ROW_V
                val t = rayRectDistance(
                    dir.x, dir.y, dir.z,
                    c, panel.normal, panel.right, panel.up,
                    FocusLayout.VIEW_RENDER_BUTTON_WIDTH * 0.5f, FocusLayout.VIEW_RENDER_BUTTON_HEIGHT * 0.5f
                )
                if (t > 0f && t < bestT) {
                    bestT = t
                    bestTarget = GazeTarget.ViewRenderButton
                }
            }
            run {
                val c = panel.origin + panel.right * FocusLayout.OPEN_EDIT_BUTTON_CENTER_U +
                    panel.up * FocusLayout.STAGE_BUTTON_ROW_V
                val t = rayRectDistance(
                    dir.x, dir.y, dir.z,
                    c, panel.normal, panel.right, panel.up,
                    FocusLayout.OPEN_EDIT_BUTTON_WIDTH * 0.5f, FocusLayout.OPEN_EDIT_BUTTON_HEIGHT * 0.5f
                )
                if (t > 0f && t < bestT) {
                    bestT = t
                    bestTarget = GazeTarget.OpenEditButton
                }
            }
            run {
                val c = panel.origin + panel.right * FocusLayout.VOICE_BUTTON_CENTER_U +
                    panel.up * FocusLayout.VOICE_BUTTON_CENTER_V
                val t = rayRectDistance(
                    dir.x, dir.y, dir.z,
                    c, panel.normal, panel.right, panel.up,
                    FocusLayout.VOICE_BUTTON_WIDTH * 0.5f, FocusLayout.VOICE_BUTTON_HEIGHT * 0.5f
                )
                if (t > 0f && t < bestT) {
                    bestT = t
                    bestTarget = GazeTarget.VoiceToggle
                }
            }

            if (bestTarget != null) {
                target = bestTarget
                hitT = bestT
            }
        } else {
            var bestT = Float.MAX_VALUE
            var bestTarget: GazeTarget? = null

            for (i in wallRects.indices) {
                val rect = wallRects[i]
                val idx = wallIndices.getOrNull(i) ?: continue
                val wall = rect.wall
                if (wall < 0 || wall > 3) continue
                val center = RoomSpec.wallPoint(wall, rect.u, rect.v, RoomSpec.CARD_OFFSET)
                val t = rayRectDistance(
                    dir.x, dir.y, dir.z,
                    center, RoomSpec.wallNormals[wall], RoomSpec.wallRights[wall], RoomSpec.wallUps[wall],
                    rect.width * 0.5f, rect.height * 0.5f
                )
                if (t > 0f && t < bestT) {
                    bestT = t
                    bestTarget = GazeTarget.WallItem(idx)
                }
            }

            if (canPrev || canNext) {
                if (canPrev) {
                    val t = rayRectDistance(
                        dir.x, dir.y, dir.z,
                        RoomSpec.pageButtonCenter(RoomSpec.PAGE_PREV_U),
                        RoomSpec.wallNormals[0], RoomSpec.wallRights[0], RoomSpec.wallUps[0],
                        RoomSpec.PAGE_BUTTON_HALF_W, RoomSpec.PAGE_BUTTON_HALF_H
                    )
                    if (t > 0f && t < bestT) {
                        bestT = t
                        bestTarget = GazeTarget.PagePrev
                    }
                }
                if (canNext) {
                    val t = rayRectDistance(
                        dir.x, dir.y, dir.z,
                        RoomSpec.pageButtonCenter(RoomSpec.PAGE_NEXT_U),
                        RoomSpec.wallNormals[0], RoomSpec.wallRights[0], RoomSpec.wallUps[0],
                        RoomSpec.PAGE_BUTTON_HALF_W, RoomSpec.PAGE_BUTTON_HALF_H
                    )
                    if (t > 0f && t < bestT) {
                        bestT = t
                        bestTarget = GazeTarget.PageNext
                    }
                }
            }

            for (wall in 0 until 4) {
                val t = rayRectDistance(
                    dir.x, dir.y, dir.z,
                    RoomSpec.recenterPlaqueCenter(wall),
                    RoomSpec.wallNormals[wall], RoomSpec.wallRights[wall], RoomSpec.wallUps[wall],
                    RoomSpec.PLAQUE_HALF_W, RoomSpec.PLAQUE_HALF_H
                )
                if (t > 0f && t < bestT) {
                    bestT = t
                    bestTarget = GazeTarget.Recenter(wall)
                }
            }

            val doorT = rayRectDistance(
                dir.x, dir.y, dir.z,
                RoomSpec.DOOR_CENTER, RoomSpec.DOOR_NORMAL, RoomSpec.DOOR_RIGHT, RoomSpec.DOOR_UP,
                RoomSpec.DOOR_HALF_WIDTH, RoomSpec.DOOR_HALF_HEIGHT
            )
            if (doorT > 0f && doorT < bestT) {
                bestT = doorT
                bestTarget = GazeTarget.Door
            }

            val voiceT = rayRectDistance(
                dir.x, dir.y, dir.z,
                RoomSpec.voicePlateCenter(), RoomSpec.wallNormals[0], RoomSpec.wallRights[0], RoomSpec.wallUps[0],
                RoomSpec.VOICE_HALF_W, RoomSpec.VOICE_HALF_H
            )
            if (voiceT > 0f && voiceT < bestT) {
                bestT = voiceT
                bestTarget = GazeTarget.VoiceToggle
            }

            if (bestTarget != null) {
                target = bestTarget
                hitT = bestT
            }
        }

        // 侧墙状态板项目行：墙面态与舞台态都参与命中，按最近距离优先。
        if (statusRowProjects.isNotEmpty()) {
            var bestStatusT = Float.MAX_VALUE
            var bestStatusTarget: GazeTarget? = null
            val count = statusRowProjects.size
            for (i in 0 until count) {
                val rect = RoomSpec.statusRowRect(i, count) ?: continue
                val center = RoomSpec.statusRowCenter(rect)
                val t = rayRectDistance(
                    dir.x, dir.y, dir.z,
                    center, RoomSpec.wallNormals[rect.wall], RoomSpec.wallRights[rect.wall], RoomSpec.wallUps[rect.wall],
                    rect.width * 0.5f, rect.height * 0.5f
                )
                if (t > 0f && t < bestStatusT) {
                    bestStatusT = t
                    bestStatusTarget = GazeTarget.StatusRow(statusRowProjects[i])
                }
            }
            if (bestStatusTarget != null && (target == null || bestStatusT < hitT)) {
                target = bestStatusTarget
                hitT = bestStatusT
            }
        }

        // 新触发的按钮/状态行保持抑制，避免持续注视反复触发；移开视线后解除。
        if (suppressTarget != null) {
            if (!dwellEnabled) {
                suppressTarget = null
            } else if (target == suppressTarget) {
                target = null
                hitT = if (panel != null) STAGE_DISTANCE else NO_TARGET_DISTANCE_WALL
            } else {
                suppressTarget = null
            }
        }

        // 回到墙面后，屏蔽仍停留在原英雄素材上的停留累计；移开视线或改看其他目标后解除。
        var blockDwell = false
        if (panel == null && rearmAfterStage && dwellEnabled) {
            val wallTarget = target as? GazeTarget.WallItem
            if (wallTarget == null) {
                rearmAfterStage = false
                blockedIndex = NO_INDEX
            } else if (wallTarget.index == blockedIndex) {
                blockDwell = true
            } else {
                rearmAfterStage = false
                blockedIndex = NO_INDEX
            }
        } else if (panel == null && !dwellEnabled) {
            rearmAfterStage = false
            blockedIndex = NO_INDEX
        }

        var fired: SpaceAction? = null
        var progress = 0f
        if (blockDwell) {
            dwellTarget = null
            dwellTime = 0f
        } else if (target != null) {
            if (dwellEnabled) {
                if (target == dwellTarget) {
                    dwellTime += dt
                } else {
                    dwellTarget = target
                    dwellTime = dt
                }
                if (dwellTime >= dwellSeconds - FIRE_EPS) {
                    fired = fire(target, dir, r, u)
                    progress = 1f
                    dwellTime = 0f
                    dwellTarget = null
                    currentTarget = null
                } else {
                    progress = if (dwellSeconds > 0f) (dwellTime / dwellSeconds).coerceIn(0f, 1f) else 1f
                }
            } else {
                dwellTarget = target
                dwellTime = 0f
                progress = 0f
            }
        } else {
            dwellTarget = null
            dwellTime = 0f
        }

        currentTarget = target
        val hitDistance = when {
            target != null -> hitT
            panel != null -> STAGE_DISTANCE
            else -> NO_TARGET_DISTANCE_WALL
        }
        lastHitDistance = hitDistance
        return GazeUpdate(target, progress, hitDistance, fired)
    }

    private fun fire(target: GazeTarget, dir: Vec3, right: Vec3, up: Vec3): SpaceAction = when (target) {
        is GazeTarget.WallItem -> {
            val panel = createStagePanel(target.index, dir, right, up)
            stagePanel = panel
            orbitTiles = buildOrbitTiles(panel.heroIndex)
            rearmAfterStage = false
            blockedIndex = NO_INDEX
            SpaceAction.OPEN_MEDIA
        }
        is GazeTarget.OrbitItem -> {
            val old = stagePanel
            if (old == null) {
                SpaceAction.SWITCH_HERO
            } else {
                val hero = FocusLayout.heroSize(aspectAt(target.index))
                val next = old.copy(
                    heroIndex = target.index,
                    photoWidth = hero[0],
                    photoHeight = hero[1]
                )
                stagePanel = next
                orbitTiles = buildOrbitTiles(next.heroIndex)
                SpaceAction.SWITCH_HERO
            }
        }
        GazeTarget.BackButton -> {
            val closedHero = stagePanel?.heroIndex ?: NO_INDEX
            stagePanel = null
            orbitTiles = emptyList()
            rearmAfterStage = true
            blockedIndex = closedHero
            SpaceAction.BACK_TO_WALL
        }
        GazeTarget.PlayPause -> SpaceAction.TOGGLE_PLAY
        GazeTarget.StartAnalysis -> {
            suppressTarget = target
            SpaceAction.START_ANALYSIS
        }
        GazeTarget.AutoCutButton -> {
            suppressTarget = target
            SpaceAction.START_AUTO_CUT
        }
        GazeTarget.ViewRenderButton -> {
            suppressTarget = target
            SpaceAction.VIEW_RENDER
        }
        GazeTarget.OpenEditButton -> {
            suppressTarget = target
            SpaceAction.OPEN_PROJECT_EDIT
        }
        is GazeTarget.StatusRow -> {
            suppressTarget = target
            SpaceAction.JUMP_PROJECT
        }
        GazeTarget.VoiceToggle -> {
            suppressTarget = target
            SpaceAction.TOGGLE_VOICE
        }
        GazeTarget.ConfirmAction -> SpaceAction.CONFIRM_ACTION
        GazeTarget.CancelAction -> SpaceAction.CANCEL_ACTION
        GazeTarget.PagePrev -> SpaceAction.PAGE_PREV
        GazeTarget.PageNext -> SpaceAction.PAGE_NEXT
        is GazeTarget.Recenter -> SpaceAction.RECENTER
        GazeTarget.Door -> SpaceAction.EXIT_DOOR
    }

    private fun createStagePanel(index: Int, dir: Vec3, right: Vec3, up: Vec3): StagePanel {
        val aspect = aspectAt(index)
        val hero = FocusLayout.heroSize(aspect)
        val panelRight = right.normalized()
        val panelUp = up.normalized()
        val panelNormal = (panelRight cross panelUp).normalized()
        val origin = dir * STAGE_DISTANCE + panelUp * FocusLayout.HERO_CENTER_UP
        return StagePanel(
            heroIndex = index,
            origin = origin,
            right = panelRight,
            up = panelUp,
            normal = panelNormal,
            photoWidth = hero[0],
            photoHeight = hero[1],
            backCenterU = FocusLayout.BACK_BUTTON_CENTER_U,
            backCenterV = FocusLayout.BACK_CENTER_V,
            backWidth = FocusLayout.BACK_BUTTON_WIDTH,
            backHeight = FocusLayout.BACK_BUTTON_HEIGHT,
            playCenterU = FocusLayout.PLAY_BUTTON_CENTER_U,
            playCenterV = FocusLayout.BACK_CENTER_V,
            playWidth = FocusLayout.PLAY_BUTTON_WIDTH,
            playHeight = FocusLayout.PLAY_BUTTON_HEIGHT
        )
    }

    private fun buildOrbitTiles(heroIndex: Int): List<OrbitTile> {
        val peers = peersByIndex.getOrElse(heroIndex) { emptyList() }.filter { it != heroIndex && it in aspects.indices }
        return FocusLayout.peerOrbitTiles(aspects, peers)
    }

    private fun aspectAt(index: Int): Float = aspects.getOrElse(index) { 1f }

    companion object {
        const val DEFAULT_DWELL_SECONDS = 1.3f
        const val STAGE_DISTANCE = FocusLayout.STAGE_DISTANCE
        const val NO_TARGET_DISTANCE_WALL = 2.0f
        private const val FIRE_EPS = 1e-5f
        private const val PARALLEL_EPS = 1e-7f
        private const val NO_INDEX = -1

        private fun rayRectDistance(
            dx: Float, dy: Float, dz: Float,
            center: Vec3, normal: Vec3, axisU: Vec3, axisV: Vec3,
            halfW: Float, halfH: Float
        ): Float {
            val denom = dx * normal.x + dy * normal.y + dz * normal.z
            if (denom > -PARALLEL_EPS && denom < PARALLEL_EPS) return -1f
            val t = (center.x * normal.x + center.y * normal.y + center.z * normal.z) / denom
            if (t <= 0f) return -1f
            val px = dx * t - center.x
            val py = dy * t - center.y
            val pz = dz * t - center.z
            val localU = px * axisU.x + py * axisU.y + pz * axisU.z
            if (localU < -halfW || localU > halfW) return -1f
            val localV = px * axisV.x + py * axisV.y + pz * axisV.z
            if (localV < -halfH || localV > halfH) return -1f
            return t
        }
    }
}
