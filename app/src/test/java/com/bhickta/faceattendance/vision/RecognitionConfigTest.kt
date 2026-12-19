package com.bhickta.faceattendance.vision

import org.junit.Assert.assertEquals
import org.junit.Test

class RecognitionConfigTest {
    @Test
    fun defaultsMatchCompiledConstants() {
        assertEquals(0.72f, RecognitionConfig.DEFAULT.threshold, 0.0001f)
        assertEquals(0.08f, RecognitionConfig.DEFAULT.margin, 0.0001f)
        assertEquals(0.85f, RecognitionConfig.DEFAULT.livenessThreshold, 0.0001f)
    }

    @Test
    fun deliveredValuesAreUsedAfterClamping() {
        val config = RecognitionConfig.fromServer(0.78, 0.11, 0.90)
        assertEquals(0.78f, config.threshold, 0.0001f)
        assertEquals(0.11f, config.margin, 0.0001f)
        assertEquals(0.90f, config.livenessThreshold, 0.0001f)
    }

    @Test
    fun outOfRangeValuesAreClampedToSafeBounds() {
        val low = RecognitionConfig.fromServer(0.1, 0.001, 0.1)
        assertEquals(0.55f, low.threshold, 0.0001f)
        assertEquals(0.02f, low.margin, 0.0001f)
        assertEquals(0.85f, low.livenessThreshold, 0.0001f)
        val high = RecognitionConfig.fromServer(1.5, 0.9, 2.0)
        assertEquals(0.90f, high.threshold, 0.0001f)
        assertEquals(0.20f, high.margin, 0.0001f)
        assertEquals(0.99f, high.livenessThreshold, 0.0001f)
    }

    @Test
    fun malformedOrMissingValuesKeepPreviousValidConfig() {
        val previous = RecognitionConfig(0.76f, 0.10f, 0.88f)
        val config = RecognitionConfig.fromServer(null, Double.NaN, null, previous)
        assertEquals(0.76f, config.threshold, 0.0001f)
        assertEquals(0.10f, config.margin, 0.0001f)
        assertEquals(0.88f, config.livenessThreshold, 0.0001f)
        assertEquals(previous, config)
    }
}
