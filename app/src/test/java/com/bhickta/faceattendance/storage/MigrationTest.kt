package com.bhickta.faceattendance.storage

import com.bhickta.faceattendance.attendance.FlashEvidence
import com.bhickta.faceattendance.attendance.flashFieldMap
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class MigrationTest {
    @Test
    fun exportedVersionThreeSchemaHasFlashColumns() {
        val schemaFile = listOf(
            File("schemas/com.bhickta.faceattendance.storage.AttendanceDatabase/3.json"),
            File("app/schemas/com.bhickta.faceattendance.storage.AttendanceDatabase/3.json"),
        ).firstOrNull { it.exists() }
        assertTrue("3.json schema export missing", schemaFile != null)
        val text = schemaFile!!.readText()
        assertTrue(text.contains("\"version\": 3"))
        for (column in listOf(
            "captureMode",
            "captureGroupId",
            "groupSize",
            "trackAgeMs",
            "framesUsed",
            "escalated",
            "directionSource",
        )) {
            assertTrue("missing $column", text.contains("\"columnName\": \"$column\""))
        }
    }

    @Test
    fun migrationsAreExplicitAdditiveAlters() {
        val source = File(
            "src/main/java/com/bhickta/faceattendance/storage/AttendanceDatabase.kt",
        ).readText()
        assertTrue(source.contains("Migration(2, 3)"))
        assertTrue(source.contains("addMigrations(MIGRATION_1_2, MIGRATION_2_3, MIGRATION_3_4)"))
        assertTrue(source.contains("ADD COLUMN captureMode TEXT"))
        assertTrue(!source.contains("fallbackToDestructiveMigration"))
    }

    @Test
    fun legacyEventHasNoFlashKeysAndFlashEventCarriesAllSeven() {
        assertEquals(emptyMap<String, Any>(), flashFieldMap(null))
        val groupId = "c3707a83-1901-4a67-bf89-cc335dd79f9b"
        val fields = flashFieldMap(
            FlashEvidence(
                captureMode = "FLASH",
                captureGroupId = groupId,
                groupSize = 3,
                trackAgeMs = 1200,
                framesUsed = 4,
                escalated = false,
                directionSource = "TOGGLE",
            ),
        )
        assertEquals(
            setOf(
                "capture_mode",
                "capture_group_id",
                "group_size",
                "track_age_ms",
                "frames_used",
                "escalated",
                "direction_source",
            ),
            fields.keys,
        )
        assertEquals("FLASH", fields["capture_mode"])
        assertEquals(groupId, fields["capture_group_id"])
        assertEquals(3, fields["group_size"])
        assertEquals(1200, fields["track_age_ms"])
        assertEquals(4, fields["frames_used"])
        assertEquals(false, fields["escalated"])
        assertEquals("TOGGLE", fields["direction_source"])
    }
}
