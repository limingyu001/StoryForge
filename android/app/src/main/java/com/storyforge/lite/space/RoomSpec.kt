package com.storyforge.lite.space

/**
 * 空间房间、素材墙、工作室门与按钮牌的几何常量（单位米）。
 *
 * 坐标系原点在眼位（双眼中心）：+X 向右，+Y 向上，初始朝向 -Z。
 * 墙序绕房间：0 = -Z 正面素材墙，1 = +X 右墙，2 = +Z 身后门墙，3 = -X 左墙；
 * 墙面局部坐标 (u, v) 以眼高处的墙面中心为原点，u 沿观察者面向该墙时的右方向，v 向上。
 */
object RoomSpec {
    const val WALL_HALF = 2.5f
    const val ROOM_HEIGHT = 2.8f
    const val EYE_HEIGHT = 1.6f

    const val FLOOR_Y = -EYE_HEIGHT
    const val CEIL_Y = ROOM_HEIGHT - EYE_HEIGHT

    /** 每页最多 12 个素材（与 SpaceCatalog.PAGE_SIZE 一致）。 */
    const val MAX_PHOTOS = 48

    const val SAFE_WIDTH = 4.30f
    const val SAFE_HEIGHT = 1.50f
    const val SAFE_CENTER_V = -0.30f
    const val CARD_GAP = 0.08f
    const val CARD_OFFSET = 0.04f

    /** 正面素材墙安全区。 */
    const val GALLERY_SAFE_WIDTH = 4.50f
    const val GALLERY_SAFE_HEIGHT = 1.80f
    const val GALLERY_SAFE_CENTER_V = -0.42f

    /** 墙面卡片显示尺寸上限：稀疏页也不至于大过中央大屏，同时保持安全区内居中与宽高比。 */
    const val WALL_CARD_MAX_WIDTH = 1.60f
    const val WALL_CARD_MAX_HEIGHT = 1.20f

    /** 回正牌：四面墙各一块，正面墙放在右上角给翻页控件让位，其余墙居中。 */
    const val PLAQUE_CENTER_V = 0.70f
    const val PLAQUE_HALF_W = 0.27f
    const val PLAQUE_HALF_H = 0.09f
    const val PLAQUE_OFFSET = 0.05f
    const val RECENTER_FRONT_U = 1.55f
    const val RECENTER_OTHER_U = 0.0f

    fun recenterU(wall: Int): Float = if (wall == 0) RECENTER_FRONT_U else RECENTER_OTHER_U

    fun recenterPlaqueCenter(wall: Int): Vec3 =
        wallPoint(wall, recenterU(wall), PLAQUE_CENTER_V, PLAQUE_OFFSET)

    /** 正面墙语音开关牌：顶部翻页控件与右上回正牌之间。 */
    const val VOICE_WALL_U = 0.45f
    const val VOICE_WALL_CENTER_V = 0.70f
    const val VOICE_HALF_W = 0.24f
    const val VOICE_HALF_H = 0.07f

    fun voicePlateCenter(): Vec3 = wallPoint(0, VOICE_WALL_U, VOICE_WALL_CENTER_V, PLAQUE_OFFSET)

    /** 正面素材墙顶部的翻页牌与页码牌。 */
    const val PAGE_CENTER_V = 0.70f
    const val PAGE_PREV_U = -1.63f
    const val PAGE_LABEL_U = -1.12f
    const val PAGE_NEXT_U = -0.61f
    const val PAGE_BUTTON_HALF_W = 0.16f
    const val PAGE_BUTTON_HALF_H = 0.085f
    const val PAGE_LABEL_HALF_W = 0.25f
    const val PAGE_LABEL_HALF_H = 0.085f

    fun pageButtonCenter(u: Float): Vec3 = wallPoint(0, u, PAGE_CENTER_V, PLAQUE_OFFSET)

    /** 侧墙任务状态板：挂在右墙（+X）中部偏下，避开该墙回正牌（v=0.70）。 */
    const val STATUS_WALL = 1
    const val STATUS_CENTER_U = 0f
    const val STATUS_CENTER_V = -0.26f
    const val STATUS_HALF_W = 0.95f
    const val STATUS_HALF_H = 0.52f
    const val STATUS_OFFSET = 0.05f
    const val STATUS_HEADER_FRACTION = 0.20f

    fun statusBoardCenter(): Vec3 = wallPoint(STATUS_WALL, STATUS_CENTER_U, STATUS_CENTER_V, STATUS_OFFSET)

    /** 状态板行布局：固定最大行高 0.15m，行数少时在表头下方居中；绘制与命中共用。 */
    data class StatusRowsLayout(val rowHeight: Float, val firstCenterV: Float)

    fun statusRowsLayout(rowCount: Int): StatusRowsLayout? {
        if (rowCount <= 0) return null
        val count = rowCount.coerceAtMost(6)
        val top = STATUS_CENTER_V + STATUS_HALF_H
        val bottom = STATUS_CENTER_V - STATUS_HALF_H
        val regionTop = top - (top - bottom) * STATUS_HEADER_FRACTION
        val regionH = regionTop - bottom
        val rowH = minOf(0.15f, regionH / count)
        val blockH = rowH * count
        val firstTop = regionTop - (regionH - blockH) * 0.5f
        return StatusRowsLayout(rowH, firstTop - rowH * 0.5f)
    }

    /** 状态板第 [rowIndex]/[rowCount] 行的墙面命中矩形（与覆盖层绘制共用同一比例）。 */
    fun statusRowRect(rowIndex: Int, rowCount: Int): PhotoRect? {
        if (rowCount <= 0 || rowIndex < 0 || rowIndex >= rowCount) return null
        val layout = statusRowsLayout(rowCount) ?: return null
        val centerV = layout.firstCenterV - layout.rowHeight * rowIndex
        return PhotoRect(STATUS_WALL, STATUS_CENTER_U, centerV, STATUS_HALF_W * 2f - 0.08f, layout.rowHeight)
    }

    fun statusRowCenter(rect: PhotoRect): Vec3 = wallPoint(rect.wall, rect.u, rect.v, STATUS_OFFSET)

    /** 身后 +Z 墙上的门（世界坐标矩形，中心约在眼高下方）。 */
    const val DOOR_CENTER_X = 0.35f
    const val DOOR_HALF_WIDTH = 0.46f
    const val DOOR_BOTTOM_Y = FLOOR_Y
    const val DOOR_TOP_Y = 0.45f
    const val DOOR_CENTER_Y = (DOOR_BOTTOM_Y + DOOR_TOP_Y) * 0.5f
    const val DOOR_HALF_HEIGHT = (DOOR_TOP_Y - DOOR_BOTTOM_Y) * 0.5f

    val DOOR_CENTER: Vec3 = Vec3(DOOR_CENTER_X, DOOR_CENTER_Y, WALL_HALF)
    val DOOR_NORMAL: Vec3 = Vec3(0f, 0f, -1f)
    val DOOR_RIGHT: Vec3 = Vec3(-1f, 0f, 0f)
    val DOOR_UP: Vec3 = Vec3(0f, 1f, 0f)

    /** 默认初始朝向：0 号墙中心。 */
    val INITIAL_FORWARD: Vec3 = Vec3(0f, 0f, -1f)

    val wallCenters: Array<Vec3> = arrayOf(
        Vec3(0f, 0f, -WALL_HALF),
        Vec3(WALL_HALF, 0f, 0f),
        Vec3(0f, 0f, WALL_HALF),
        Vec3(-WALL_HALF, 0f, 0f)
    )

    /** 观察者面向该墙时的屏幕右方向。 */
    val wallRights: Array<Vec3> = arrayOf(
        Vec3(1f, 0f, 0f),
        Vec3(0f, 0f, 1f),
        Vec3(-1f, 0f, 0f),
        Vec3(0f, 0f, -1f)
    )

    val wallUps: Array<Vec3> = arrayOf(
        Vec3(0f, 1f, 0f),
        Vec3(0f, 1f, 0f),
        Vec3(0f, 1f, 0f),
        Vec3(0f, 1f, 0f)
    )

    /** 指向房间内部的墙面法线，满足 right × up = normal。 */
    val wallNormals: Array<Vec3> = arrayOf(
        Vec3(0f, 0f, 1f),
        Vec3(-1f, 0f, 0f),
        Vec3(0f, 0f, -1f),
        Vec3(1f, 0f, 0f)
    )

    fun wallPoint(wall: Int, u: Float, v: Float, offset: Float): Vec3 =
        wallCenters[wall] + wallRights[wall] * u + wallUps[wall] * v + wallNormals[wall] * offset
}
