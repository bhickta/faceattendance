package com.bhickta.faceattendance.flash

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TrackStateTest {
    private fun observation(trackId: Int = 1, timestampMs: Long) = FrameObservation(
        trackId = trackId,
        timestampMs = timestampMs,
        faceBox = FaceBox(0f, 0f, 10f, 10f),
        yaw = 0f,
        roll = 0f,
        livenessScore = 0.95f,
        topPersonId = "P1",
        topScore = 0.85f,
        runnerUpScore = 0.2f,
        embedding = FloatArray(0),
    )

    @Test
    fun ringBufferKeepsOnlyWindow() {
        val track = TrackState(1, windowSize = 5)
        (0 until 7).forEach { track.add(observation(timestampMs = it * 100L)) }
        assertEquals(5, track.observations.size)
        assertEquals(200L, track.observations.first().timestampMs)
        assertEquals(600L, track.observations.last().timestampMs)
        assertEquals(0L, track.firstSeenMs)
        assertEquals(600L, track.lastSeenMs)
        assertEquals(400L, track.spanMs())
    }

    @Test
    fun expiryIsStrictlyAfterWindow() {
        val track = TrackState(1)
        track.add(observation(timestampMs = 1_000L))
        assertFalse(track.isExpired(2_500L, 1_500L))
        assertTrue(track.isExpired(2_501L, 1_500L))
        assertEquals(2_000L, track.ageMs(3_000L))
    }
}
