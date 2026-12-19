package com.bhickta.faceattendance.vision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class RosterFormatTest {
    @Test
    fun roundTripPreservesRoster() {
        val roster = roster(3)
        val decoded = RosterFormat.decode(RosterFormat.encode(roster))
        assertNotNull(decoded)
        assertEquals(roster.version, decoded!!.version)
        assertEquals(roster.modelVersion, decoded.modelVersion)
        assertEquals(3, decoded.templates.size)
        assertEquals("P1", decoded.templates[1].personId)
        assertEquals("Name 1", decoded.templates[1].displayName)
        assertEquals("tv1", decoded.templates[1].templateVersion)
        assertEquals(roster.templates[1].embedding.toList(), decoded.templates[1].embedding.toList())
    }

    @Test
    fun chunkedRoundTripWithMoreThan256Records() {
        val roster = roster(300)
        val chunks = RosterFormat.encodeChunks(roster)
        assertEquals(2, chunks.size)
        val decoded = RosterFormat.decodeChunks(chunks)
        assertNotNull(decoded)
        assertEquals(300, decoded!!.templates.size)
        assertEquals("P299", decoded.templates[299].personId)
    }

    @Test
    fun truncatedFileReturnsNullInsteadOfCrashing() {
        val encoded = RosterFormat.encode(roster(3))
        assertNull(RosterFormat.decode(encoded.copyOf(encoded.size - 5)))
        assertNull(RosterFormat.decode(byteArrayOf(1, 2, 3)))
        assertNull(RosterFormat.decode(ByteArray(0)))
    }

    @Test
    fun emptyRosterRoundTrips() {
        val empty = BiometricRoster("v1", "model", emptyList())
        val decoded = RosterFormat.decode(RosterFormat.encode(empty))
        assertNotNull(decoded)
        assertEquals(0, decoded!!.templates.size)
    }

    @Test
    fun duplicatePersonIdIsRejected() {
        val duplicate = roster(2).copy(
            templates = listOf(
                template("P1", "A", "1"),
                template("P1", "B", "2"),
            ),
        )
        assertNull(RosterFormat.decode(RosterFormat.encode(duplicate)))
    }

    private fun roster(count: Int) = BiometricRoster(
        version = "v-test",
        modelVersion = "intel-face-reidentification-retail-0095-onnx-v1",
        templates = List(count) { index -> template("P$index", "Name $index", "tv$index") },
    )

    private fun template(id: String, name: String, version: String) = FaceTemplate(
        personId = id,
        displayName = name,
        templateVersion = version,
        embedding = FloatArray(256) { index -> if (index == 0) 1f else 0f },
    )
}
