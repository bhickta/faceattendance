package com.bhickta.faceattendance.vision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class CosineMatcherTest {
    @Test
    fun returnsDistinctBestMatch() {
        val probe = vector(1f, 0f)
        val match = CosineMatcher.best(
            probe = probe,
            templates = listOf(
                template("expected", vector(0.99f, 0.01f)),
                template("other", vector(0.5f, 0.5f)),
            ),
            threshold = 0.7f,
            minimumMargin = 0.1f,
        )

        assertEquals("expected", match?.template?.personId)
    }

    @Test
    fun rejectsAmbiguousMatch() {
        val match = CosineMatcher.best(
            probe = vector(1f, 0f),
            templates = listOf(
                template("first", vector(1f, 0f)),
                template("second", vector(0.999f, 0.001f)),
            ),
            threshold = 0.7f,
            minimumMargin = 0.08f,
        )

        assertNull(match)
    }

    private fun vector(first: Float, second: Float): FloatArray =
        FloatArray(256) { index ->
            when (index) {
                0 -> first
                1 -> second
                else -> 0f
            }
        }.let { CosineMatcher.normalize(it) }

    private fun template(id: String, embedding: FloatArray) = FaceTemplate(
        personId = id,
        displayName = id,
        templateVersion = "1",
        embedding = embedding,
    )
}
