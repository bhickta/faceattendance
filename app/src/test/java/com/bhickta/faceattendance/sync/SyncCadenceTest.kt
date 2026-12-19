package com.bhickta.faceattendance.sync

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SyncCadenceTest {
    @Test
    fun parsesRetryAfterSecondsAndDate() {
        assertEquals(30L, AttendanceApiClient.parseRetryAfter("30", 1000))
        assertEquals(1L, AttendanceApiClient.parseRetryAfter(" 1 ", 1000))
        assertNull(AttendanceApiClient.parseRetryAfter("0", 1000))
        assertNull(AttendanceApiClient.parseRetryAfter("-5", 1000))
        assertNull(AttendanceApiClient.parseRetryAfter(null, 1000))
        assertNull(AttendanceApiClient.parseRetryAfter("not a value", 1000))
        val date = "Sat, 19 Dec 2026 12:00:45 GMT"
        val now = java.time.ZonedDateTime.parse(date, java.time.format.DateTimeFormatter.RFC_1123_DATE_TIME)
            .toEpochSecond() - 15
        assertEquals(15L, AttendanceApiClient.parseRetryAfter(date, now))
    }

    @Test
    fun backlogBatchPlanDrains250InThreeBatches() {
        assertEquals(3, SyncCadence.planBatchCount(250))
        assertEquals(1, SyncCadence.planBatchCount(1))
        assertEquals(5, SyncCadence.planBatchCount(900))
        assertEquals(0, SyncCadence.planBatchCount(0))
    }

    @Test
    fun initialDelayIsWithinTwoMinutes() {
        repeat(100) {
            val delay = SyncCadence.randomInitialDelaySeconds(kotlin.random.Random(it))
            assertEquals(true, delay in 0..120)
        }
    }
}
