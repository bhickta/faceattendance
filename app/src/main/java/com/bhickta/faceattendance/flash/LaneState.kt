package com.bhickta.faceattendance.flash

import com.bhickta.faceattendance.attendance.AttendanceDirection

enum class LaneState {
    IDLE,
    TRACKING,
    CONFIRMED,
    REPEAT,
    ESCALATED,
    DISABLED,
}

data class LaneResultRow(
    val personId: String,
    val displayName: String,
    val direction: AttendanceDirection,
    val timeLabel: String,
    val repeat: Boolean = false,
)

data class LaneViewState(
    val state: LaneState,
    val direction: AttendanceDirection,
    val results: List<LaneResultRow>,
    val escalationStage: EscalationStage? = null,
    val message: String? = null,
    val directionToggleVisible: Boolean = false,
    val showFullName: Boolean = false,
)

sealed interface LaneRecordResult {
    data class Recorded(val displayName: String, val timeLabel: String) : LaneRecordResult
    data class Duplicate(val timeLabel: String, val displayName: String = "") : LaneRecordResult
    data class Failed(val message: String = "Could not save, please press the button") : LaneRecordResult
}

fun interface LaneRecorder {
    suspend fun record(
        trackId: Int,
        confirmation: Decision.Confirm,
        direction: AttendanceDirection,
    ): LaneRecordResult
}

fun interface LaneClock {
    fun nowMs(): Long
}

fun interface LaneView {
    fun render(view: LaneViewState)
}

/** First name plus last initial unless the setting shows full names. */
fun maskName(fullName: String, showFullName: Boolean): String {
    val trimmed = fullName.trim()
    if (trimmed.isEmpty()) return ""
    if (showFullName) return trimmed
    val parts = trimmed.split(Regex("\\s+"))
    if (parts.size == 1) return parts[0]
    return "${parts.first()} ${parts.last().first().uppercaseChar()}."
}

/** Server kill switch plus per-device flash mode gate. */
fun shouldEnableLane(flashModeEnabled: Boolean?, flashMode: String?): Boolean =
    flashModeEnabled == true && !flashMode.equals("Off", ignoreCase = true)
