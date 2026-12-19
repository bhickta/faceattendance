package com.bhickta.faceattendance.flash

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class FlashConfigTest {
    @Test
    fun defaultsAreStricterThanLegacy() {
        val config = FlashConfig.DEFAULT
        assertTrue(config.isSaferThanLegacy())
        assertEquals(0.76f, config.matchThreshold, 0.0001f)
        assertEquals(0.10f, config.minimumMargin, 0.0001f)
        assertEquals(0.90f, config.livenessThreshold, 0.0001f)
        assertEquals(0.92f, config.meanLivenessThreshold, 0.0001f)
        assertEquals(3, config.minimumQualifyingFrames)
        assertEquals(5, config.windowSize)
        assertEquals(400L, config.minimumSpanMs)
        assertEquals(0.85f, config.pairwiseSimilarityThreshold, 0.0001f)
        assertEquals(3f, config.minimumMotionDegrees, 0.0001f)
        assertEquals(2_000L, config.duplicateIdentityWindowMs)
        assertEquals(3_000L, config.promptTimeoutMs)
        assertEquals(6_000L, config.buttonsTimeoutMs)
    }

    @Test
    fun constructorRejectsWeakerThanLegacyThresholds() {
        assertThrows(IllegalArgumentException::class.java) {
            FlashConfig(matchThreshold = 0.71f)
        }
        assertThrows(IllegalArgumentException::class.java) {
            FlashConfig(minimumMargin = 0.07f)
        }
        assertThrows(IllegalArgumentException::class.java) {
            FlashConfig(livenessThreshold = 0.84f)
        }
    }

    @Test
    fun extremesAreClampedToSafeRanges() {
        val config = FlashConfig.fromServer(
            mapOf(
                "matchThreshold" to 2.0,
                "minimumMargin" to -1.0,
                "livenessThreshold" to 3.0,
                "meanLivenessThreshold" to 0.1,
                "minimumQualifyingFrames" to 99,
                "windowSize" to 99,
                "minimumSpanMs" to -50,
                "pairwiseSimilarityThreshold" to 0.01,
                "minimumMotionDegrees" to 99,
            ),
        )
        assertEquals(0.95f, config.matchThreshold, 0.0001f)
        assertEquals(0.08f, config.minimumMargin, 0.0001f)
        assertEquals(0.99f, config.livenessThreshold, 0.0001f)
        assertEquals(0.85f, config.meanLivenessThreshold, 0.0001f)
        assertEquals(8, config.windowSize)
        assertEquals(8, config.minimumQualifyingFrames)
        assertEquals(0L, config.minimumSpanMs)
        assertEquals(0.5f, config.pairwiseSimilarityThreshold, 0.0001f)
        assertEquals(20f, config.minimumMotionDegrees, 0.0001f)
    }

    @Test
    fun wrongTypesAndNonNumbersAreIgnoredPerField() {
        val previous = FlashConfig(matchThreshold = 0.80f, minimumMargin = 0.12f)
        val config = FlashConfig.fromServer(
            mapOf(
                "matchThreshold" to "not-a-number",
                "minimumMargin" to null,
                "livenessThreshold" to Double.NaN,
                "windowSize" to 4,
            ),
            previous,
        )
        assertEquals(0.80f, config.matchThreshold, 0.0001f)
        assertEquals(0.12f, config.minimumMargin, 0.0001f)
        assertEquals(previous.livenessThreshold, config.livenessThreshold, 0.0001f)
        assertEquals(4, config.windowSize)
    }

    @Test
    fun numberTypesIntAndDoubleAreAccepted() {
        val config = FlashConfig.fromServer(
            mapOf("matchThreshold" to 0.8, "minimumMargin" to 0.12f, "windowSize" to 4),
        )
        assertEquals(0.8f, config.matchThreshold, 0.0001f)
        assertEquals(0.12f, config.minimumMargin, 0.0001f)
        assertEquals(4, config.windowSize)
    }
}
