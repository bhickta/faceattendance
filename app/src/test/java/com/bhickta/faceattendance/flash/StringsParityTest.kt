package com.bhickta.faceattendance.flash

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class StringsParityTest {
    @Test
    fun englishAndHindiStringKeySetsMatch() {
        val english = keys(File("src/main/res/values/strings.xml"))
        val hindi = keys(File("src/main/res/values-hi/strings.xml"))
        assertTrue("missing in Hindi: ${english - hindi}", (english - hindi).isEmpty())
        assertTrue("extra in Hindi: ${hindi - english}", (hindi - english).isEmpty())
        assertTrue(english.contains("lane_step_up"))
        assertTrue(english.contains("lane_look_at_camera"))
        assertTrue(english.contains("lane_already_recorded"))
    }

    private fun keys(file: File): Set<String> {
        assertTrue("missing ${file.path}", file.exists())
        val regex = Regex("<string\\s+name=\"([^\"]+)\"")
        return regex.findAll(file.readText()).map { it.groupValues[1] }.toSet()
    }
}
