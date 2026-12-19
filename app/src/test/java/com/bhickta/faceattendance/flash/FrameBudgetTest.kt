package com.bhickta.faceattendance.flash

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class FrameBudgetTest {
    private fun track(id: Int, area: Float = 100f) = TrackState(id).apply {
        add(
            FrameObservation(
                trackId = id,
                timestampMs = 0L,
                faceBox = FaceBox(0f, 0f, area, 1f),
                yaw = 0f,
                roll = 0f,
                livenessScore = 0.95f,
            ),
        )
    }

    @Test
    fun neverSelectsMoreThanFourTracks() {
        val tracks = (1..8).map { track(it, 10f + it) }
        val selected = FrameBudget.select(tracks, nowMs = 100L, maxFaces = 4)
        assertEquals(4, selected.size)
    }

    @Test
    fun eightTracksNeverStarveForMoreThanThreeFrames() {
        val tracks = (1..8).map { track(it, 100f) }
        val lastSelectedFrame = IntArray(9) { -10 }
        val skipped = IntArray(9) { 0 }
        var maxSkipped = 0
        for (frame in 1..20) {
            val now = frame * 250L
            val selected = FrameBudget.select(tracks, nowMs = now, maxFaces = 4)
            assertEquals(4, selected.size)
            val selectedIds = selected.map { it.trackId }.toSet()
            for (track in tracks) {
                if (track.trackId in selectedIds) {
                    lastSelectedFrame[track.trackId] = frame
                    skipped[track.trackId] = 0
                } else {
                    skipped[track.trackId] += 1
                    maxSkipped = maxOf(maxSkipped, skipped[track.trackId])
                }
            }
        }
        assertTrue("max skipped $maxSkipped", maxSkipped <= 3)
        for (id in 1..8) {
            assertTrue(lastSelectedFrame[id] > 15)
        }
    }

    @Test
    fun unconfirmedBeforeConfirmedAndLargerFaceFirst() {
        val small = track(1, 100f)
        val large = track(2, 500f)
        val confirmed = track(3, 900f).apply { confirmed = true }
        val selected = FrameBudget.select(listOf(confirmed, small, large), nowMs = 50L, maxFaces = 2)
        assertEquals(listOf(2, 1), selected.map { it.trackId })
    }

    @Test
    fun expiredTracksCanStillBeSelectedForScheduling() {
        val expired = track(1)
        assertEquals(1, FrameBudget.select(listOf(expired), nowMs = 2_000L, maxFaces = 4).size)
    }
}
