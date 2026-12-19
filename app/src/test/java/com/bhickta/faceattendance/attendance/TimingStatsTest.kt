package com.bhickta.faceattendance.attendance

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class TimingStatsTest {
    @Before
    fun resetStats() {
        BiometricTimingStats.reset()
    }

    @Test
    fun emptySnapshotIsZero() {
        val snapshot = BiometricTimingStats.snapshot()
        assertEquals(0.0, snapshot.matchMsP50, 0.0)
        assertEquals(0.0, snapshot.matchMsP95, 0.0)
        assertEquals(0.0, snapshot.identifyMsP95, 0.0)
    }

    @Test
    fun percentileInterpolatesSortedValues() {
        assertEquals(0.0, BiometricTimingStats.percentileSorted(emptyList(), 50.0), 0.0)
        assertEquals(5.0, BiometricTimingStats.percentileSorted(listOf(5.0), 95.0), 0.0)
        assertEquals(15.0, BiometricTimingStats.percentileSorted(listOf(10.0, 20.0), 50.0), 0.0)
        assertEquals(19.0, BiometricTimingStats.percentileSorted(listOf(10.0, 20.0), 90.0), 1e-9)
        assertEquals(100.0, BiometricTimingStats.percentileSorted((1..100).map { it.toDouble() }, 100.0), 0.0)
    }

    @Test
    fun snapshotReportsRoundedMilliseconds() {
        repeat(100) { index ->
            BiometricTimingStats.recordMatch((index + 1) * 1_000_000L)
            BiometricTimingStats.recordIdentify((index + 1) * 2_000_000L)
        }
        val snapshot = BiometricTimingStats.snapshot()
        assertTrue(snapshot.matchMsP50 in 50.0..51.0)
        assertTrue(snapshot.matchMsP95 in 95.0..96.0)
        assertTrue(snapshot.identifyMsP95 in 190.0..191.0)
    }

    @Test
    fun ringBufferDiscardsOldestSamples() {
        repeat(250) { BiometricTimingStats.recordMatch(1_000_000L) }
        repeat(50) { BiometricTimingStats.recordMatch(10_000_000L) }
        val snapshot = BiometricTimingStats.snapshot()
        // 200 samples kept: 150 at 1 ms and 50 at 10 ms; p50 is 1 ms.
        assertEquals(1.0, snapshot.matchMsP50, 0.001)
        assertEquals(10.0, snapshot.matchMsP95, 0.001)
    }
}
