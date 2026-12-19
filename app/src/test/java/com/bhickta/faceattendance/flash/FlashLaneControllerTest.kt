package com.bhickta.faceattendance.flash

import com.bhickta.faceattendance.attendance.AttendanceDirection
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FlashLaneControllerTest {
    private class FakeRecorder : LaneRecorder {
        val events = mutableListOf<Triple<Int, String, AttendanceDirection>>()
        var failNext = false
        var duplicateNext = false
        private var sequence = 0

        override suspend fun record(
            trackId: Int,
            confirmation: Decision.Confirm,
            direction: AttendanceDirection,
        ): LaneRecordResult {
            if (failNext) {
                failNext = false
                return LaneRecordResult.Failed()
            }
            if (duplicateNext) {
                duplicateNext = false
                return LaneRecordResult.Duplicate("08:57", "Asha Kumari")
            }
            sequence += 1
            events += Triple(trackId, confirmation.personId, direction)
            return LaneRecordResult.Recorded(displayName = "Person $trackId", timeLabel = "08:5$sequence")
        }
    }

    private fun frames(
        trackId: Int,
        personId: String,
        startMs: Long,
    ): List<FrameObservation> = listOf(
        TraceFixtures.observation(
            trackId = trackId,
            timestampMs = startMs,
            topPersonId = personId,
            yaw = 0f,
            eyeOpenProbability = 0.85f,
            embedding = TraceFixtures.unitVector(trackId),
        ),
        TraceFixtures.observation(
            trackId = trackId,
            timestampMs = startMs + 200L,
            topPersonId = personId,
            yaw = 3f,
            eyeOpenProbability = 0.2f,
            embedding = TraceFixtures.unitVector(trackId),
        ),
        TraceFixtures.observation(
            trackId = trackId,
            timestampMs = startMs + 400L,
            topPersonId = personId,
            yaw = 6f,
            eyeOpenProbability = 0.85f,
            embedding = TraceFixtures.unitVector(trackId),
        ),
    )

    private fun walkUp(
        recorder: LaneRecorder,
        rosterSize: () -> Int = { 25 },
        authorized: () -> Boolean = { true },
        thermalSevere: () -> Boolean = { false },
        killSwitch: () -> Boolean = { false },
        directionMode: String = "IN",
        view: LaneView = LaneView {},
    ) = FlashLaneController(
        recorder = recorder,
        rosterSize = rosterSize,
        authorizationValid = authorized,
        thermalSevere = thermalSevere,
        killSwitch = killSwitch,
        directionMode = directionMode,
        view = view,
    )

    @Test
    fun threePeopleWithinTwoSecondsProduceThreeInEvents() = runBlocking {
        val recorder = FakeRecorder()
        val controller = walkUp(recorder)
        val people = (1..3).flatMap { frames(it, "P$it", 0L) }
        controller.onFrameObservations(people.filter { it.timestampMs == 0L }, 0L)
        controller.onFrameObservations(people.filter { it.timestampMs == 200L }, 200L)
        controller.onFrameObservations(people.filter { it.timestampMs == 400L }, 400L)
        assertEquals(3, recorder.events.size)
        assertTrue(recorder.events.all { it.third == AttendanceDirection.IN })
        assertEquals(setOf("P1", "P2", "P3"), recorder.events.map { it.second }.toSet())
        assertEquals(3, controller.results.map { it.personId }.distinct().size)
    }

    @Test
    fun samePersonStandingForTwentySecondsProducesOneEventAndAtMostOneRepeatRow() = runBlocking {
        val recorder = FakeRecorder()
        val controller = walkUp(recorder)
        var now = 0L
        repeat(100) {
            controller.onFrameObservations(frames(1, "P1", now), now + 400L)
            now += 200L
        }
        assertEquals(1, recorder.events.size)
        assertTrue(controller.results.count { it.repeat } <= 1)
        // A second track resolving to the same person maps to a repeat row at most once.
        recorder.duplicateNext = true
        val second = frames(2, "P1", now)
        controller.onFrameObservations(second, now + 400L)
        assertTrue(controller.results.count { it.repeat } <= 1)
    }

    @Test
    fun rerunningConfirmForSameTrackRecordsOneEvent() = runBlocking {
        val recorder = FakeRecorder()
        val controller = walkUp(recorder)
        controller.onFrameObservations(frames(1, "P1", 0L), 400L)
        controller.onFrameObservations(frames(1, "P1", 0L), 400L)
        assertEquals(1, recorder.events.size)
    }

    @Test
    fun unconfirmedTrackShowsLegacyButtonsAtSixSeconds() = runBlocking {
        val recorder = FakeRecorder()
        var latest: LaneViewState? = null
        val controller = walkUp(recorder, view = { latest = it })
        val weak = TraceFixtures.observation(timestampMs = 0L, topScore = 0.80f, runnerUpScore = 0.75f)
        controller.onFrameObservations(listOf(weak), 3_000L)
        assertTrue(controller.state == LaneState.ESCALATED)
        assertEquals(EscalationStage.LOOK_AT_CAMERA, controller.escalationStage)
        assertFalse(controller.legacyButtonsVisible)
        controller.onFrameObservations(listOf(weak), 6_000L)
        assertTrue(controller.legacyButtonsVisible)
        assertEquals(EscalationStage.SHOW_BUTTONS, latest?.escalationStage)
        assertEquals(AttendanceDirection.IN, controller.legacyButtonPressed(AttendanceDirection.IN))
    }

    @Test
    fun fallbacksDisableLaneImmediately() = runBlocking {
        val recorder = FakeRecorder()
        val emptyRoster = walkUp(recorder, rosterSize = { 0 })
        emptyRoster.refresh(0L)
        assertEquals(LaneState.DISABLED, emptyRoster.state)

        val expired = walkUp(recorder, authorized = { false })
        expired.refresh(1_000L)
        assertEquals(LaneState.DISABLED, expired.state)

        val thermal = walkUp(recorder, thermalSevere = { true })
        thermal.refresh(1_000L)
        assertEquals(LaneState.DISABLED, thermal.state)

        val killed = walkUp(recorder, killSwitch = { true })
        killed.refresh(1_000L)
        assertEquals(LaneState.DISABLED, killed.state)
    }

    @Test
    fun selectDeviceToggleOnlyAffectsLaterPunches() = runBlocking {
        val recorder = FakeRecorder()
        val controller = walkUp(recorder, directionMode = "SELECT")
        assertTrue(controller.directionToggleVisible)
        controller.onFrameObservations(frames(1, "P1", 0L), 400L)
        controller.setDirection(AttendanceDirection.OUT)
        controller.onFrameObservations(frames(2, "P2", 500L), 900L)
        assertEquals(
            listOf(AttendanceDirection.IN, AttendanceDirection.OUT),
            recorder.events.map { it.third },
        )
    }

    @Test
    fun namesAreMaskedUnlessFullNameEnabled() {
        assertEquals("Asha K.", maskName("Asha Kumari", false))
        assertEquals("Asha Kumari", maskName("Asha Kumari", true))
        assertEquals("Chitra", maskName("Chitra", false))
    }

    @Test
    fun recordFailureKeepsTrackUnconfirmedAndShowsMessage() = runBlocking {
        val recorder = FakeRecorder().apply { failNext = true }
        var latest: LaneViewState? = null
        val controller = walkUp(recorder, view = { latest = it })
        controller.onFrameObservations(frames(1, "P1", 0L), 400L)
        assertTrue(recorder.events.isEmpty())
        assertEquals("Could not save, please press the button", controller.message)
        assertEquals("Could not save, please press the button", latest?.message)
        assertTrue(controller.results.isEmpty())
        // Retrying after the failure records once.
        controller.onFrameObservations(frames(1, "P1", 0L), 400L)
        assertEquals(1, recorder.events.size)
    }

    @Test
    fun featureFlagDefaultsOff() {
        assertFalse(shouldEnableLane(null, null))
        assertFalse(shouldEnableLane(false, "On"))
        assertFalse(shouldEnableLane(true, "Off"))
        assertTrue(shouldEnableLane(true, "On"))
        assertTrue(shouldEnableLane(true, "Shadow"))
    }
}
