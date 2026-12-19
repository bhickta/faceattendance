package com.bhickta.faceattendance.flash

import org.junit.Assert.assertEquals
import org.junit.Test

class FlashSwitchTest {
    @Test
    fun parsesModeValuesCaseInsensitively() {
        assertEquals(FlashMode.ON, FlashSwitch.parse("On"))
        assertEquals(FlashMode.ON, FlashSwitch.parse(" on "))
        assertEquals(FlashMode.SHADOW, FlashSwitch.parse("Shadow"))
        assertEquals(FlashMode.OFF, FlashSwitch.parse("Off"))
        assertEquals(FlashMode.OFF, FlashSwitch.parse(null))
        assertEquals(FlashMode.OFF, FlashSwitch.parse("surprise"))
    }

    @Test
    fun staleConfigurationFallsBackToOffAfterTwentyFourHours() {
        assertEquals(
            FlashMode.ON,
            FlashSwitch.effective(FlashMode.ON, FlashSwitch.MAXIMUM_CONFIG_AGE_MS),
        )
        assertEquals(
            FlashMode.SHADOW,
            FlashSwitch.effective(FlashMode.SHADOW, 1_000L),
        )
        assertEquals(
            FlashMode.OFF,
            FlashSwitch.effective(FlashMode.ON, FlashSwitch.MAXIMUM_CONFIG_AGE_MS + 1L),
        )
        assertEquals(FlashMode.OFF, FlashSwitch.effective(FlashMode.ON, null))
        assertEquals(FlashMode.OFF, FlashSwitch.effective(FlashMode.ON, -1L))
    }

    @Test
    fun deviceFlippedToOffReturnsLegacyOnNextSyncWithFakeClock() {
        var nowMs = 0L
        var storedMode = "On"
        var lastSyncMs = 0L
        fun currentMode() = FlashSwitch.effectiveMode(storedMode, nowMs - lastSyncMs)

        nowMs = 1_000L
        assertEquals(FlashMode.ON, currentMode())
        storedMode = "Off"
        lastSyncMs = nowMs
        assertEquals(FlashMode.OFF, currentMode())
        // Missing syncs also age out within 24 hours.
        storedMode = "On"
        lastSyncMs = 0L
        nowMs = FlashSwitch.MAXIMUM_CONFIG_AGE_MS + 1L
        assertEquals(FlashMode.OFF, currentMode())
    }
}
