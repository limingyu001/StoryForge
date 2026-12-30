package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SpaceCatalogTest {
    private fun media(
        id: String,
        fileType: String = "image",
        createdAt: String = "2026-01-01T00:00:00.000Z",
        relativePath: String = "media/$id.jpg",
        fileName: String = "$id.jpg",
        contentSha256: String? = null,
    ): SpaceMediaSource = SpaceMediaSource(
        id = id,
        fileName = fileName,
        fileType = fileType,
        relativePath = relativePath,
        createdAt = createdAt,
        contentSha256 = contentSha256,
    )

    private fun project(
        id: String,
        name: String = "Project $id",
        media: List<SpaceMediaSource>,
        updatedAt: String = "",
    ): SpaceProjectSource = SpaceProjectSource(
        id = id,
        name = name,
        media = media,
        updatedAt = updatedAt,
    )

    private fun sampleItems(count: Int): List<SpaceItem> = (0 until count).map { index ->
        SpaceItem(
            projectId = "p1",
            projectName = "Project p1",
            mediaId = "m$index",
            fileName = "file$index.jpg",
            fileType = "image",
            relativePath = "media/file$index.jpg",
            createdAt = "2026-01-01T00:00:00.000Z",
            cacheKey = "m$index",
        )
    }

    @Test
    fun emptyCatalogHasZeroPagesAndDefaultPage() {
        assertTrue(SpaceCatalog.buildItems(emptyList()).isEmpty())

        assertEquals(0, SpaceCatalog.pageCount(0))
        assertEquals(0, SpaceCatalog.pageCount(-5))
        assertTrue(SpaceCatalog.pages(emptyList()).isEmpty())
        assertEquals(0, SpaceCatalog.defaultPageIndex(0))
        assertEquals(0, SpaceCatalog.defaultPageIndex(-2))
        assertEquals(0, SpaceCatalog.clampPageIndex(4, 0))
        assertEquals(0, SpaceCatalog.clampPageIndex(-1, 0))
        assertTrue(SpaceCatalog.pageItems(emptyList(), 3).isEmpty())
        assertEquals(SpaceCatalog.WallPage(0, 0, emptyList(), 0), SpaceCatalog.wallPage(emptyList(), 3))
        assertFalse(SpaceCatalog.canFlipPrev(0))
        assertFalse(SpaceCatalog.canFlipNext(0, 0))
    }

    @Test
    fun filtersAudioFontsUnknownTypesAndBlankMediaFields() {
        val source = project(
            id = "p1",
            media = listOf(
                media(id = "img1", fileType = "image"),
                media(id = "vid1", fileType = "video", relativePath = "media/vid1.mp4", fileName = "vid1.mp4"),
                media(id = "img-spaced", fileType = "  IMAGE \t"),
                media(id = "vid-spaced", fileType = " Video "),
                media(id = "audio1", fileType = "audio"),
                media(id = "audio-upper", fileType = " AUDIO "),
                media(id = "font1", fileType = "font"),
                media(id = "unknown", fileType = "document"),
                media(id = "blank-type", fileType = "   "),
                media(id = "   ", fileType = "image"),
                media(id = "blank-path", fileType = "image", relativePath = "   "),
                media(id = "empty-path", fileType = "video", relativePath = ""),
            ),
        )
        val items = SpaceCatalog.buildItems(listOf(source, project(id = "p2", media = emptyList())))

        assertEquals(listOf("img-spaced", "img1", "vid-spaced", "vid1"), items.map { it.mediaId })
        assertEquals(listOf("image", "image", "video", "video"), items.map { it.fileType })
        assertTrue(items.all { it.projectId == "p1" && it.projectName == "Project p1" })
        val video = items.first { it.mediaId == "vid1" }
        assertEquals("vid1.mp4", video.fileName)
        assertEquals("media/vid1.mp4", video.relativePath)
        assertEquals("2026-01-01T00:00:00.000Z", video.createdAt)
    }

    @Test
    fun preservesInputProjectOrder() {
        val older = project(
            id = "p-old",
            name = "Older",
            media = listOf(media(id = "old-img", createdAt = "2026-01-01T00:00:00.000Z")),
            updatedAt = "2026-01-01T00:00:00.000Z",
        )
        val newer = project(
            id = "p-new",
            name = "Newer",
            media = listOf(media(id = "new-img", createdAt = "2026-01-05T00:00:00.000Z")),
            updatedAt = "2026-01-10T00:00:00.000Z",
        )

        val items = SpaceCatalog.buildItems(listOf(older, newer))
        assertEquals(listOf("old-img", "new-img"), items.map { it.mediaId })
        assertEquals(listOf("p-old", "p-new"), items.map { it.projectId })
        assertEquals(listOf("Older", "Newer"), items.map { it.projectName })

        val reversed = SpaceCatalog.buildItems(listOf(newer, older))
        assertEquals(listOf("new-img", "old-img"), reversed.map { it.mediaId })
        assertEquals(listOf("p-new", "p-old"), reversed.map { it.projectId })
    }

    @Test
    fun sortsMediaWithinProjectByCreatedAtThenMediaId() {
        val p1 = project(
            id = "p1",
            media = listOf(
                media(id = "late", createdAt = "2026-01-03T00:00:00.000Z"),
                media(id = "m-b", createdAt = "2026-01-02T00:00:00.000Z"),
                media(id = "m-a", createdAt = "2026-01-02T00:00:00.000Z"),
                media(id = "earliest", createdAt = "2026-01-01T00:00:00.000Z"),
                media(id = "m-c", createdAt = "2026-01-02T00:00:00.000Z"),
            ),
        )
        val p2 = project(
            id = "p2",
            media = listOf(media(id = "p2-first", createdAt = "2025-12-31T00:00:00.000Z")),
        )

        val items = SpaceCatalog.buildItems(listOf(p1, p2))
        assertEquals(
            listOf("earliest", "m-a", "m-b", "m-c", "late", "p2-first"),
            items.map { it.mediaId },
        )
        assertEquals(listOf("p1", "p1", "p1", "p1", "p1", "p2"), items.map { it.projectId })
    }

    @Test
    fun cacheKeyPrefersContentSha256AndFallsBackToMediaId() {
        val sha = "a".repeat(64)
        val items = SpaceCatalog.buildItems(
            listOf(
                project(
                    id = "p1",
                    media = listOf(
                        media(id = "with-sha", createdAt = "2026-01-01T00:00:00.000Z", contentSha256 = sha),
                        media(id = "null-sha", createdAt = "2026-01-02T00:00:00.000Z", contentSha256 = null),
                        media(id = "blank-sha", createdAt = "2026-01-03T00:00:00.000Z", contentSha256 = "   "),
                        media(id = "empty-sha", createdAt = "2026-01-04T00:00:00.000Z", contentSha256 = ""),
                    ),
                ),
            ),
        )

        assertEquals(
            listOf(sha, "null-sha", "blank-sha", "empty-sha"),
            items.map { it.cacheKey },
        )
    }

    @Test
    fun pageCountHandlesBoundaries() {
        assertEquals(0, SpaceCatalog.pageCount(0))
        assertEquals(0, SpaceCatalog.pageCount(-1))
        assertEquals(1, SpaceCatalog.pageCount(1))
        assertEquals(1, SpaceCatalog.pageCount(12))
        assertEquals(2, SpaceCatalog.pageCount(13))
        assertEquals(2, SpaceCatalog.pageCount(24))
        assertEquals(3, SpaceCatalog.pageCount(25))
        assertEquals(3, SpaceCatalog.pageCount(36))
        assertEquals(4, SpaceCatalog.pageCount(37))
    }

    @Test
    fun pagesChunkByTwelveAndPreserveOrder() {
        assertEquals(12, SpaceCatalog.PAGE_SIZE)
        assertTrue(SpaceCatalog.pages(emptyList()).isEmpty())

        assertEquals(listOf(12, 12, 1), SpaceCatalog.pages(sampleItems(25)).map { it.size })
        assertEquals(listOf(12), SpaceCatalog.pages(sampleItems(12)).map { it.size })
        assertEquals(listOf(12, 1), SpaceCatalog.pages(sampleItems(13)).map { it.size })
        assertEquals(listOf(1), SpaceCatalog.pages(sampleItems(1)).map { it.size })

        for (count in listOf(1, 12, 13, 25)) {
            val items = sampleItems(count)
            val pages = SpaceCatalog.pages(items)
            assertEquals(SpaceCatalog.pageCount(count), pages.size)
            assertEquals(items, pages.flatten())
            assertTrue(pages.dropLast(1).all { it.size == SpaceCatalog.PAGE_SIZE })
        }
    }

    @Test
    fun defaultPageIndexPointsToLatestPage() {
        assertEquals(0, SpaceCatalog.defaultPageIndex(SpaceCatalog.pageCount(0)))
        assertEquals(0, SpaceCatalog.defaultPageIndex(SpaceCatalog.pageCount(1)))
        assertEquals(0, SpaceCatalog.defaultPageIndex(SpaceCatalog.pageCount(12)))
        assertEquals(1, SpaceCatalog.defaultPageIndex(SpaceCatalog.pageCount(13)))
        assertEquals(2, SpaceCatalog.defaultPageIndex(SpaceCatalog.pageCount(25)))

        val items = sampleItems(25)
        val last = SpaceCatalog.pageItems(items, SpaceCatalog.defaultPageIndex(SpaceCatalog.pageCount(items.size)))
        assertEquals(listOf("m24"), last.map { it.mediaId })
    }

    @Test
    fun clampPageIndexKeepsIndexWithinPageRange() {
        assertEquals(0, SpaceCatalog.clampPageIndex(-10, 3))
        assertEquals(0, SpaceCatalog.clampPageIndex(0, 3))
        assertEquals(1, SpaceCatalog.clampPageIndex(1, 3))
        assertEquals(2, SpaceCatalog.clampPageIndex(2, 3))
        assertEquals(2, SpaceCatalog.clampPageIndex(3, 3))
        assertEquals(2, SpaceCatalog.clampPageIndex(99, 3))
        assertEquals(0, SpaceCatalog.clampPageIndex(-1, 1))
        assertEquals(0, SpaceCatalog.clampPageIndex(5, 1))
        assertEquals(0, SpaceCatalog.clampPageIndex(2, 0))
    }

    @Test
    fun pageItemsClampsOutOfRangeIndexes() {
        val items = sampleItems(25)
        assertEquals((0 until 12).map { "m$it" }, SpaceCatalog.pageItems(items, 0).map { it.mediaId })
        assertEquals((12 until 24).map { "m$it" }, SpaceCatalog.pageItems(items, 1).map { it.mediaId })
        assertEquals(listOf("m24"), SpaceCatalog.pageItems(items, 2).map { it.mediaId })
        assertEquals(SpaceCatalog.pageItems(items, 0), SpaceCatalog.pageItems(items, -4))
        assertEquals(SpaceCatalog.pageItems(items, 2), SpaceCatalog.pageItems(items, 9))
        assertTrue(SpaceCatalog.pageItems(emptyList(), 0).isEmpty())
        assertTrue(SpaceCatalog.pageItems(emptyList(), 7).isEmpty())
    }

    @Test
    fun wallPageReportsClampedIndexCountAndItems() {
        val items = sampleItems(25)

        val first = SpaceCatalog.wallPage(items, -1)
        assertEquals(0, first.pageIndex)
        assertEquals(3, first.pageCount)
        assertEquals(25, first.totalItems)
        assertEquals(SpaceCatalog.pageItems(items, 0), first.items)

        val last = SpaceCatalog.wallPage(items, 8)
        assertEquals(2, last.pageIndex)
        assertEquals(3, last.pageCount)
        assertEquals(25, last.totalItems)
        assertEquals(listOf("m24"), last.items.map { it.mediaId })

        val single = SpaceCatalog.wallPage(sampleItems(1), 0)
        assertEquals(0, single.pageIndex)
        assertEquals(1, single.pageCount)
        assertEquals(1, single.totalItems)
        assertEquals(listOf("m0"), single.items.map { it.mediaId })

        val empty = SpaceCatalog.wallPage(emptyList(), 2)
        assertEquals(0, empty.pageIndex)
        assertEquals(0, empty.pageCount)
        assertEquals(0, empty.totalItems)
        assertTrue(empty.items.isEmpty())
    }

    @Test
    fun canFlipPrevAndNextMatchPageBounds() {
        assertFalse(SpaceCatalog.canFlipPrev(0))
        assertFalse(SpaceCatalog.canFlipPrev(-1))
        assertTrue(SpaceCatalog.canFlipPrev(1))
        assertTrue(SpaceCatalog.canFlipPrev(2))

        assertFalse(SpaceCatalog.canFlipNext(0, 0))
        assertFalse(SpaceCatalog.canFlipNext(0, 1))
        assertFalse(SpaceCatalog.canFlipNext(-1, 3))
        assertTrue(SpaceCatalog.canFlipNext(0, 3))
        assertTrue(SpaceCatalog.canFlipNext(1, 3))
        assertFalse(SpaceCatalog.canFlipNext(2, 3))
        assertFalse(SpaceCatalog.canFlipNext(3, 3))
        assertTrue(SpaceCatalog.canFlipNext(0, 2))
        assertFalse(SpaceCatalog.canFlipNext(1, 2))
    }

    @Test
    fun buildItemsIsDeterministicAcrossRepeatedAndReorderedInputs() {
        val a1 = media(id = "a1", fileType = "image", createdAt = "2026-01-01T00:00:00.000Z", contentSha256 = "sha-a1")
        val a2 = media(id = "a2", fileType = "video", createdAt = "2026-01-01T00:00:00.000Z")
        val a3 = media(id = "a3", fileType = "audio", createdAt = "2026-01-01T00:00:00.000Z")
        val b1 = media(id = "b1", fileType = "image", createdAt = "2026-01-02T00:00:00.000Z")
        val sources = listOf(
            project(id = "p-a", media = listOf(a2, a3, a1)),
            project(id = "p-b", media = listOf(b1)),
        )

        val expected = SpaceCatalog.buildItems(sources)
        assertEquals(listOf("a1", "a2", "b1"), expected.map { it.mediaId })
        assertEquals(expected, SpaceCatalog.buildItems(sources))

        val reorderedMedia = listOf(
            project(id = "p-a", media = listOf(a1, a3, a2)),
            project(id = "p-b", media = listOf(b1)),
        )
        assertEquals(expected, SpaceCatalog.buildItems(reorderedMedia))

        val reversedProjects = SpaceCatalog.buildItems(listOf(sources[1], sources[0]))
        assertEquals(listOf("b1", "a1", "a2"), reversedProjects.map { it.mediaId })
    }
}
