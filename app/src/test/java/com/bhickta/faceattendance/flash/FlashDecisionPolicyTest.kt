package com.bhickta.faceattendance.flash

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Random

class FlashDecisionPolicyTest {
    @Test
    fun genuineWalkUpConfirms() {
        val track = TraceFixtures.genuineTrack()
        val decision = FlashDecisionPolicy.decide(track, nowMs = 400L)
        assertTrue(decision is Decision.Confirm)
        val confirm = decision as Decision.Confirm
        assertEquals("P1", confirm.personId)
        assertEquals(3, confirm.framesUsed)
        assertEquals(400L, confirm.trackAgeMs)
    }

    @Test
    fun twoQualifyingFramesNeverConfirm() {
        val track = TrackState(1).apply {
            add(TraceFixtures.observation(timestampMs = 0L, yaw = 0f))
            add(TraceFixtures.observation(timestampMs = 200L, yaw = 10f))
        }
        val decision = FlashDecisionPolicy.decide(track, nowMs = 500L)
        assertTrue(decision is Decision.Wait)
    }

    @Test
    fun threeFramesUnderFourHundredMillisecondsNeverConfirm() {
        val track = TrackState(1).apply {
            add(TraceFixtures.observation(timestampMs = 0L, yaw = 0f))
            add(TraceFixtures.observation(timestampMs = 100L, yaw = 4f))
            add(TraceFixtures.observation(timestampMs = 300L, yaw = 8f))
        }
        assertTrue(FlashDecisionPolicy.decide(track, nowMs = 300L) is Decision.Wait)
    }

    @Test
    fun identityFlipNeverConfirmsAndEscalates() {
        val track = TrackState(1).apply {
            add(TraceFixtures.observation(timestampMs = 0L, topPersonId = "P1", yaw = 0f))
            add(TraceFixtures.observation(timestampMs = 200L, topPersonId = "P2", yaw = 4f))
            add(TraceFixtures.observation(timestampMs = 400L, topPersonId = "P1", yaw = 8f))
        }
        val decision = FlashDecisionPolicy.decide(track, nowMs = 400L)
        assertTrue(decision is Decision.Escalate)
        assertEquals(EscalationReason.IDENTITY_UNSTABLE, (decision as Decision.Escalate).reason)
    }

    @Test
    fun staticPhotoEscalatesByTwoSecondsAndNeverConfirms() {
        val track = TraceFixtures.staticPhotoTrack()
        for (now in listOf(400L, 1_000L, 1_999L)) {
            assertTrue(FlashDecisionPolicy.decide(track, nowMs = now) !is Decision.Confirm)
        }
        val decision = FlashDecisionPolicy.decide(track, nowMs = 2_000L)
        assertTrue(decision is Decision.Escalate)
        assertEquals(EscalationReason.NO_MOTION, (decision as Decision.Escalate).reason)
    }

    @Test
    fun timeoutsAreDeterministicWithInjectedClock() {
        val track = TrackState(1).apply {
            add(TraceFixtures.observation(timestampMs = 0L, topScore = 0.80f, runnerUpScore = 0.75f))
        }
        val prompt = FlashDecisionPolicy.decide(track, nowMs = 3_000L)
        assertTrue(prompt is Decision.Escalate)
        assertEquals(EscalationStage.LOOK_AT_CAMERA, (prompt as Decision.Escalate).stage)
        assertEquals(EscalationReason.TIMEOUT, prompt.reason)
        val buttons = FlashDecisionPolicy.decide(track, nowMs = 6_000L)
        assertTrue(buttons is Decision.Escalate)
        assertEquals(EscalationStage.SHOW_BUTTONS, (buttons as Decision.Escalate).stage)
        assertEquals(EscalationReason.TIMEOUT, (buttons as Decision.Escalate).reason)
    }

    @Test
    fun lowLivenessTrackIsRejected() {
        val track = TrackState(1).apply {
            repeat(3) { index ->
                add(
                    TraceFixtures.observation(
                        timestampMs = index * 200L,
                        livenessScore = 0.70f,
                        yaw = index * 4f,
                    ),
                )
            }
        }
        val decision = FlashDecisionPolicy.decide(track, nowMs = 400L)
        assertTrue(decision is Decision.Reject)
    }

    @Test
    fun trackSwapEmbeddingsEscalate() {
        val a = FloatArray(256) { if (it == 0) 1f else 0f }
        val b = FloatArray(256) { if (it == 1) 1f else 0f }
        val track = TrackState(1).apply {
            add(TraceFixtures.observation(timestampMs = 0L, yaw = 0f, embedding = a))
            add(TraceFixtures.observation(timestampMs = 200L, yaw = 4f, embedding = b))
            add(TraceFixtures.observation(timestampMs = 400L, yaw = 8f, embedding = a))
        }
        val decision = FlashDecisionPolicy.decide(track, nowMs = 400L)
        assertTrue(decision is Decision.Escalate)
        assertEquals(EscalationReason.EMBEDDING_INCONSISTENT, (decision as Decision.Escalate).reason)
    }

    @Test
    fun twoTracksSamePersonHoldThenEscalate() {
        val first = TraceFixtures.genuineTrack(trackId = 1, embedding = TraceFixtures.unitVector(1))
        val second = TraceFixtures.genuineTrack(trackId = 2, embedding = TraceFixtures.unitVector(1))
        val firstRound = FlashDecisionPolicy.decideAll(listOf(first, second), nowMs = 400L)
        assertEquals(Decision.Hold, firstRound[1])
        assertEquals(Decision.Hold, firstRound[2])
        assertTrue(!first.confirmed && !second.confirmed)
        val secondRound = FlashDecisionPolicy.decideAll(listOf(first, second), nowMs = 400L)
        for (trackId in listOf(1, 2)) {
            val decision = secondRound[trackId]
            assertTrue(decision is Decision.Escalate)
            assertEquals(EscalationReason.DUPLICATE_IDENTITY, (decision as Decision.Escalate).reason)
        }
    }

    @Test
    fun replayingSameSequenceGivesIdenticalDecision() {
        val track = TraceFixtures.genuineTrack()
        val first = FlashDecisionPolicy.decide(track, nowMs = 400L)
        val second = FlashDecisionPolicy.decide(track, nowMs = 400L)
        assertEquals(first, second)
    }

    @Test
    fun propertyConfirmNeverWeakerThanLegacyOrNewRule() {
        val random = Random(123)
        val config = FlashConfig.DEFAULT
        var confirms = 0
        repeat(10_000) { sequenceIndex ->
            val count = 1 + random.nextInt(5)
            val track = TrackState(1)
            val person = if (random.nextInt(10) == 0) "P2" else "P1"
            var timestamp = 0L
            repeat(count) { index ->
                timestamp += random.nextInt(4) * 100L
                val score = 0.60f + random.nextFloat() * 0.35f
                val runnerUp = score - (random.nextFloat() * 0.25f)
                val liveness = 0.80f + random.nextFloat() * 0.19f
                val embedding = if (random.nextInt(12) == 0) TraceFixtures.unitVector(999) else TraceFixtures.unitVector(7)
                val topId = if (random.nextInt(20) == 0) person + "x" else person
                track.add(
                    FrameObservation(
                        trackId = 1,
                        timestampMs = timestamp,
                        faceBox = FaceBox(0f, 0f, 100f, 100f),
                        yaw = index * (random.nextFloat() * 3f),
                        roll = 0f,
                        eyeOpenProbability = if (random.nextBoolean()) 0.2f else 0.85f,
                        qualityOk = random.nextInt(15) != 0,
                        livenessScore = liveness,
                        topPersonId = topId,
                        topScore = score,
                        runnerUpScore = runnerUp,
                        embedding = embedding,
                    ),
                )
            }
            val now = timestamp + random.nextInt(2) * 500L
            val decision = FlashDecisionPolicy.decide(track, nowMs = now, config = config)
            if (decision is Decision.Confirm) {
                confirms += 1
                assertTrue(decision.contributingFrames.isNotEmpty())
                for (frame in decision.contributingFrames) {
                    assertTrue(frame.topScore >= FlashConfig.LEGACY_THRESHOLD)
                    assertTrue(frame.margin >= FlashConfig.LEGACY_MARGIN)
                    assertTrue(frame.livenessScore >= FlashConfig.LEGACY_LIVENESS)
                    assertTrue(frame.topScore >= config.matchThreshold)
                    assertTrue(frame.margin >= config.minimumMargin)
                    assertTrue(frame.livenessScore >= config.livenessThreshold)
                }
                assertTrue(decision.framesUsed >= config.minimumQualifyingFrames)
                assertTrue(decision.trackAgeMs >= 0)
            }
        }
        assertTrue(confirms > 0)
    }
}
