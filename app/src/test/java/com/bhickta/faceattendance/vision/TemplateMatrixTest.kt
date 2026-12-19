package com.bhickta.faceattendance.vision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Random
import kotlin.math.abs

class TemplateMatrixTest {
    @Test
    fun parityWithLegacyMatcherAcrossRandomRosters() {
        val rng = Random(42)
        var compared = 0
        repeat(200) { rosterIndex ->
            val count = when (rosterIndex % 5) {
                0 -> 0
                1 -> 1
                else -> 2 + rng.nextInt(10)
            }
            val templates = List(count) { index ->
                template("P$rosterIndex-$index", randomUnit(rng))
            }
            val probe = if (rng.nextInt(8) == 0 && templates.isNotEmpty()) {
                templates.first().embedding.copyOf()
            } else {
                randomUnit(rng)
            }
            val threshold = 0.6f + rng.nextFloat() * 0.25f
            val margin = 0.02f + rng.nextFloat() * 0.15f
            val legacy = LegacyCosineMatcher.best(probe, templates, threshold, margin)
            val matrix = TemplateMatrix.build(templates)
            val actual = CosineMatcher.best(probe, matrix, threshold, margin)
            assertEquals(legacy?.template?.personId, actual?.template?.personId)
            if (legacy != null && actual != null) {
                assertTrue(abs(legacy.similarity - actual.similarity) <= 1e-5f)
                assertEquals(legacy.template?.displayName, actual.template?.displayName)
                assertEquals(legacy.template?.templateVersion, actual.template?.templateVersion)
            }
            compared += 1
        }
        assertEquals(200, compared)
    }

    @Test
    fun emptySingleAndTiesBehaveLikeLegacy() {
        val empty = TemplateMatrix.empty()
        assertNull(CosineMatcher.best(randomUnit(Random(1)), empty, 0.7f, 0.08f))

        val vector = randomUnit(Random(2))
        val single = listOf(template("only", vector))
        assertEquals(
            "only",
            CosineMatcher.best(vector, single, 0.7f, 0.08f)?.template?.personId,
        )
        val tied = listOf(template("a", vector), template("b", vector))
        assertNull(CosineMatcher.best(vector, tied, 0.7f, 0.08f))
    }

    @Test
    fun invalidRosterVectorsAreRefused() {
        val good = randomUnit(Random(3))
        assertThrows(IllegalArgumentException::class.java) {
            TemplateMatrix.build(listOf(template("short", FloatArray(8) { 1f })))
        }
        assertThrows(IllegalArgumentException::class.java) {
            TemplateMatrix.build(
                listOf(template("nan", FloatArray(256) { index -> if (index == 0) Float.NaN else 0f })),
            )
        }
        assertThrows(IllegalArgumentException::class.java) {
            TemplateMatrix.build(listOf(template("zero", FloatArray(256))))
        }
        assertThrows(IllegalArgumentException::class.java) {
            TemplateMatrix.build(listOf(template("far", FloatArray(256) { index -> if (index == 0) 1.2f else 0f })))
        }
        assertTrue(TemplateMatrix.build(listOf(template("good", good))).size == 1)
    }

    @Test
    fun wrongLengthProbeThrowsClearException() {
        val matrix = TemplateMatrix.build(listOf(template("a", randomUnit(Random(4)))))
        val error = assertThrows(IllegalArgumentException::class.java) {
            CosineMatcher.best(FloatArray(3), matrix, 0.7f, 0.08f)
        }
        assertTrue(error.message!!.contains("256"))
    }

    @Test
    fun scanAllocatesLessThan1KbPerMatch() {
        val rng = Random(5)
        val templates = List(50) { template("P$it", randomUnit(rng)) }
        val matrix = TemplateMatrix.build(templates)
        val probe = randomUnit(rng)
        // Warm up JIT and class loading before measuring.
        repeat(2000) { CosineMatcher.best(probe, matrix, 0.01f, 0.0f) }
        // Android unit tests compile against android.jar, so reach the JVM allocation
        // counter by reflection at runtime instead of importing com.sun.management.
        val factory = Class.forName("java.lang.management.ManagementFactory")
        val bean = factory.getMethod("getThreadMXBean").invoke(null)
        val allocatedBytes = Class.forName("com.sun.management.ThreadMXBean")
            .getMethod("getCurrentThreadAllocatedBytes")
        val before = allocatedBytes.invoke(bean) as Long
        var sink: TemplateMatch? = null
        repeat(1000) {
            sink = CosineMatcher.best(probe, matrix, 0.01f, 0.0f)
        }
        val allocated = (allocatedBytes.invoke(bean) as Long) - before
        assertTrue(sink != null)
        assertTrue("allocated $allocated bytes", allocated < 1000L * 1024L)
    }

    @Test
    fun fiveThousandRowMatrixStaysUnderEightMegabytes() {
        val rng = Random(6)
        val vector = randomUnit(rng)
        val templates = List(5000) {
            template("PERSON-$it", vector.copyOf())
        }
        val matrix = TemplateMatrix.build(templates)
        assertEquals(5000, matrix.size)
        assertTrue(matrix.estimatedBytes() < 8L * 1024 * 1024)
    }

    @Test
    fun timingSanityForFiveThousandRows() {
        val rng = Random(7)
        val templates = List(5000) { template("P$it", randomUnit(rng)) }
        val matrix = TemplateMatrix.build(templates)
        val probe = randomUnit(rng)
        repeat(20) { CosineMatcher.best(probe, matrix, 0.7f, 0.08f) }
        val started = System.nanoTime()
        repeat(20) { CosineMatcher.best(probe, matrix, 0.7f, 0.08f) }
        val medianNanos = (System.nanoTime() - started) / 20
        assertTrue("median ${medianNanos / 1_000_000} ms", medianNanos < 20_000_000L)
    }

    private fun randomUnit(rng: Random): FloatArray {
        val values = FloatArray(256) { rng.nextGaussian().toFloat() }
        val norm = CosineMatcher.norm(values)
        return FloatArray(256) { values[it] / norm }
    }

    private fun template(id: String, embedding: FloatArray) = FaceTemplate(
        personId = id,
        displayName = "Name $id",
        templateVersion = "tv-$id",
        embedding = embedding,
    )
}
