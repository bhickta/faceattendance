package com.bhickta.faceattendance.sync

import com.bhickta.faceattendance.vision.BiometricRoster
import com.bhickta.faceattendance.vision.FaceTemplate
import com.bhickta.faceattendance.vision.RosterApply
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class RosterApplyTest {
    private val model = "intel-face-reidentification-retail-0095-onnx-v1"

    @Test
    fun deltaAddsUpdatesAndRemoves() {
        val current = BiometricRoster(
            version = "1:0",
            modelVersion = model,
            templates = listOf(template("P1", "One"), template("P2", "Two")),
        )
        val updated = RosterApply.applyDelta(
            current = current,
            version = "2:0",
            modelVersion = model,
            added = listOf(template("P1", "One updated"), template("P3", "Three")),
            removed = listOf("P2"),
        )
        assertEquals("2:0", updated.version)
        assertEquals(listOf("P1", "P3"), updated.templates.map { it.personId })
        assertEquals("One updated", updated.templates.first().displayName)
    }

    @Test
    fun duplicateIdInDeltaIsRejected() {
        assertThrows(IllegalArgumentException::class.java) {
            RosterApply.applyDelta(
                current = null,
                version = "1:0",
                modelVersion = model,
                added = listOf(template("P1", "One"), template("P1", "Duplicate")),
                removed = emptyList(),
            )
        }
    }

    @Test
    fun corruptEmbeddingIsRejected() {
        val bad = template("P1", "One").copy(embedding = FloatArray(256) { index ->
            if (index == 0) Float.NaN else 0f
        })
        assertThrows(IllegalArgumentException::class.java) {
            RosterApply.buildFull("1:0", model, listOf(bad))
        }
        val wrongLength = template("P1", "One").copy(embedding = FloatArray(8) { 1f })
        assertThrows(IllegalArgumentException::class.java) {
            RosterApply.buildFull("1:0", model, listOf(wrongLength))
        }
    }

    @Test
    fun fullBuildRejectsDuplicateIdsAndKeepsValidRoster() {
        val valid = RosterApply.buildFull("1:0", model, listOf(template("P1", "One")))
        assertEquals(1, valid.templates.size)
        assertThrows(IllegalArgumentException::class.java) {
            RosterApply.buildFull("1:0", model, listOf(template("P1", "One"), template("P1", "Two")))
        }
    }

    @Test
    fun modelVersionChangeRequiresFullSync() {
        val current = BiometricRoster("1:0", model, listOf(template("P1", "One")))
        assertThrows(IllegalArgumentException::class.java) {
            RosterApply.applyDelta(current, "2:0", "different-model", emptyList(), emptyList())
        }
    }

    private fun template(id: String, name: String) = FaceTemplate(
        personId = id,
        displayName = name,
        templateVersion = "tv-$id",
        embedding = FloatArray(256) { index -> if (index == 0) 1f else 0f },
    )
}
