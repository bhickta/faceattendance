package com.bhickta.faceattendance.storage

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class SchemaV2Test {
    @Test
    fun exportedVersionTwoSchemaHasNullableMarginColumns() {
        val schemaFile = listOf(
            File("schemas/com.bhickta.faceattendance.storage.AttendanceDatabase/2.json"),
            File("app/schemas/com.bhickta.faceattendance.storage.AttendanceDatabase/2.json"),
        ).firstOrNull { it.exists() }
        assertTrue("2.json schema export missing", schemaFile != null)
        val text = schemaFile!!.readText()
        assertTrue(text.contains("\"version\": 2"))
        assertTrue(text.contains("\"columnName\": \"runnerUpScore\""))
        assertTrue(text.contains("\"columnName\": \"margin\""))
        assertTrue(text.contains("`runnerUpScore` REAL"))
        assertTrue(text.contains("`margin` REAL"))
    }

    @Test
    fun migrationAddsExactColumns() {
        val source = File(
            "src/main/java/com/bhickta/faceattendance/storage/AttendanceDatabase.kt",
        ).readText()
        assertTrue(source.contains("ALTER TABLE attendance_events ADD COLUMN runnerUpScore REAL"))
        assertTrue(source.contains("ALTER TABLE attendance_events ADD COLUMN margin REAL"))
        assertTrue(source.contains("addMigrations(MIGRATION_1_2, MIGRATION_2_3, MIGRATION_3_4)"))
    }
}
