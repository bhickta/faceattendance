package com.bhickta.faceattendance.flash

enum class FlashMode {
    OFF,
    SHADOW,
    ON,
}

/** Server-delivered flash mode with a 24-hour stale-config fallback to Off. */
object FlashSwitch {
    const val MAXIMUM_CONFIG_AGE_MS = 24L * 60L * 60L * 1_000L

    fun parse(value: String?): FlashMode = when (value?.trim()?.lowercase()) {
        "on" -> FlashMode.ON
        "shadow" -> FlashMode.SHADOW
        else -> FlashMode.OFF
    }

    fun effective(stored: FlashMode, lastSyncAgeMs: Long?): FlashMode {
        if (lastSyncAgeMs == null || lastSyncAgeMs < 0L) return FlashMode.OFF
        if (lastSyncAgeMs > MAXIMUM_CONFIG_AGE_MS) return FlashMode.OFF
        return stored
    }

    fun effectiveMode(storedValue: String?, lastSyncAgeMs: Long?): FlashMode =
        effective(parse(storedValue), lastSyncAgeMs)
}
