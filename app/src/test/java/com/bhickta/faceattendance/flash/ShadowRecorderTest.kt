package com.bhickta.faceattendance.flash

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ShadowRecorderTest {
    private fun genuineObservations(trackId: Int, personId: String, startMs: Long = 0L): List<FrameObservation> =
        listOf(
            TraceFixtures.observation(trackId, startMs, personId, yaw = 0f, eyeOpenProbability = 0.85f),
            TraceFixtures.observation(trackId, startMs + 200L, personId, yaw = 3f, eyeOpenProbability = 0.2f),
            TraceFixtures.observation(trackId, startMs + 400L, personId, yaw = 6f, eyeOpenProbability = 0.85f),
        )

    @Test
    fun mapsSameDifferentUndecidedAndEscalated() {
        val recorder = ShadowRecorder()
        genuineObservations(1, "P1").forEach { recorder.onObservations(listOf(it), it.timestampMs) }
        assertEquals(ShadowDecision.SAME, recorder.completeLegacyPunch("P1", 400L))

        recorder.reset()
        genuineObservations(1, "P2").forEach { recorder.onObservations(listOf(it), it.timestampMs) }
        assertEquals(ShadowDecision.DIFFERENT, recorder.completeLegacyPunch("P1", 400L))

        recorder.reset()
        val static = TraceFixtures.staticPhotoTrack(1)
        static.observations.forEach { recorder.onObservations(listOf(it), it.timestampMs) }
        assertEquals(ShadowDecision.ESCALATED, recorder.completeLegacyPunch("P1", 2_000L))

        recorder.reset()
        assertEquals(ShadowDecision.UNDECIDED, recorder.completeLegacyPunch("P1", 100L))
    }

    @Test
    fun capsShadowWorkToTwoFacesPerFrame() {
        val recorder = ShadowRecorder(maximumFacesPerFrame = 2)
        val observations = (1..5).map { id ->
            TraceFixtures.observation(id, 0L, "P$id", embedding = TraceFixtures.unitVector(id))
        }
        assertEquals(2, recorder.onObservations(observations, 0L))
        assertEquals(1, recorder.processedFrames)
        assertEquals(2, recorder.processedFaces)
    }

    @Test
    fun faultInsideShadowNeverThrowsAndPunchStillCompletes() {
        var errors = 0
        val recorder = ShadowRecorder(
            policy = { _, _, _ -> throw IllegalStateException("shadow boom") },
            onError = { errors += 1 },
        )
        val observation = TraceFixtures.observation(1, 0L, "P1")
        assertEquals(0, recorder.onObservations(listOf(observation), 0L))
        val decision = recorder.completeLegacyPunch("P1", 400L)
        assertEquals(ShadowDecision.UNDECIDED, decision)
        assertTrue(errors >= 1)
    }

    @Test
    fun capIgnoredLowQualityObservations() {
        val recorder = ShadowRecorder()
        val bad = TraceFixtures.observation(1, 0L, "P1", qualityOk = false)
        assertEquals(0, recorder.onObservations(listOf(bad), 0L))
        assertEquals(ShadowDecision.UNDECIDED, recorder.completeLegacyPunch("P1", 400L))
    }
}
