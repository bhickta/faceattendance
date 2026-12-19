package com.bhickta.faceattendance.vision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ThermalGovernorTest {
    @Test
    fun idleAndActiveFrameRates() {
        var status = ThermalGovernor.THERMAL_STATUS_NONE
        val governor = ThermalGovernor({ status }, { 0L })
        assertEquals(2, governor.targetFps(facePresent = false, nowMs = 0L))
        assertEquals(5, governor.targetFps(facePresent = true, nowMs = 0L))
    }

    @Test
    fun moderateOrWorseReducesToTwoFpsWithinTwoSeconds() {
        var status = ThermalGovernor.THERMAL_STATUS_NONE
        val governor = ThermalGovernor({ status }, { 0L })
        assertEquals(5, governor.targetFps(facePresent = true, nowMs = 0L))
        status = ThermalGovernor.THERMAL_STATUS_MODERATE
        assertEquals(5, governor.targetFps(facePresent = true, nowMs = 100L))
        assertEquals(2, governor.targetFps(facePresent = true, nowMs = 2_100L))
        status = ThermalGovernor.THERMAL_STATUS_SEVERE
        assertEquals(2, governor.targetFps(facePresent = true, nowMs = 4_000L))
    }

    @Test
    fun recoveryRestoresActiveFrameRate() {
        var status = ThermalGovernor.THERMAL_STATUS_MODERATE
        val governor = ThermalGovernor({ status }, { 0L })
        governor.targetFps(facePresent = true, nowMs = 0L)
        assertEquals(2, governor.targetFps(facePresent = true, nowMs = 2_000L))
        status = ThermalGovernor.THERMAL_STATUS_NONE
        assertEquals(5, governor.targetFps(facePresent = true, nowMs = 2_100L))
    }

    @Test
    fun shouldProcessHonoursFrameInterval() {
        val governor = ThermalGovernor({ ThermalGovernor.THERMAL_STATUS_NONE }, { 0L })
        assertTrue(governor.shouldProcess(lastProcessedMs = -1L, nowMs = 0L, facePresent = true))
        // Active 5 fps -> 200 ms interval.
        assertFalse(governor.shouldProcess(lastProcessedMs = 1_000L, nowMs = 1_150L, facePresent = true))
        assertTrue(governor.shouldProcess(lastProcessedMs = 1_000L, nowMs = 1_200L, facePresent = true))
    }
}
