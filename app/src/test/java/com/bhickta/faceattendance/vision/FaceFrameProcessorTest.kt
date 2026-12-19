package com.bhickta.faceattendance.vision

import com.bhickta.faceattendance.flash.FaceBox
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class FaceFrameProcessorTest {
    @Test
    fun stableIdIsKeptWhenIdChangesWithSeventyPercentOverlap() {
        val processor = FaceFrameProcessor()
        val first = processor.resolveTrackId(10, FaceBox(0f, 0f, 100f, 100f))
        val same = processor.resolveTrackId(11, FaceBox(20f, 0f, 120f, 100f))
        assertEquals(first, same)
    }

    @Test
    fun lowOverlapCreatesNewTrack() {
        val processor = FaceFrameProcessor()
        val first = processor.resolveTrackId(10, FaceBox(0f, 0f, 100f, 100f))
        val moved = processor.resolveTrackId(12, FaceBox(60f, 0f, 160f, 100f))
        assertNotEquals(first, moved)
        val far = processor.resolveTrackId(13, FaceBox(500f, 500f, 600f, 600f))
        assertNotEquals(first, far)
        assertNotEquals(moved, far)
    }

    @Test
    fun budgetSelectsAtMostFourAndNoTrackStarvesOverThreeFrames() {
        val processor = FaceFrameProcessor()
        val faces = (1..8).map { id ->
            id to FaceBox(0f, 0f, 50f + id, 50f + id)
        }
        var maxSkipped = 0
        val skipped = IntArray(9)
        for (frame in 1..20) {
            val now = frame * 250L
            val selected = processor.selectIds(faces, nowMs = now, budget = 4)
            assertEquals(4, selected.size)
            for (id in 1..8) {
                if (id in selected) {
                    skipped[id] = 0
                } else {
                    skipped[id] += 1
                    maxSkipped = maxOf(maxSkipped, skipped[id])
                }
            }
        }
        assertTrue("max skipped $maxSkipped", maxSkipped <= 3)
    }

    @Test
    fun duplicateTrackIdsInOneFrameCountOnce() {
        val processor = FaceFrameProcessor()
        val selected = processor.selectIds(
            listOf(1 to FaceBox(0f, 0f, 100f, 100f), 1 to FaceBox(0f, 0f, 100f, 100f)),
            nowMs = 100L,
            budget = 4,
        )
        assertEquals(setOf(1), selected)
    }
}
