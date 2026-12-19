package com.bhickta.faceattendance.vision

/** Pure thermal/frame-rate governor for continuous analysis frames. */
class ThermalGovernor(
    private val thermalStatusProvider: () -> Int,
    private val clockMs: () -> Long = { System.nanoTime() / 1_000_000L },
    private val reductionDelayMs: Long = 2_000L,
) {
    private var moderateSinceMs: Long? = null

    var lastThermalStatus: Int = THERMAL_STATUS_NONE
        private set

    fun reset() {
        moderateSinceMs = null
        lastThermalStatus = THERMAL_STATUS_NONE
    }

    fun targetFps(facePresent: Boolean, nowMs: Long = clockMs()): Int {
        val status = thermalStatusProvider()
        lastThermalStatus = status
        if (status >= THERMAL_STATUS_MODERATE) {
            val since = moderateSinceMs ?: nowMs.also { moderateSinceMs = it }
            if (nowMs - since >= reductionDelayMs) return REDUCED_FPS
        } else {
            moderateSinceMs = null
            return if (facePresent) ACTIVE_FPS else IDLE_FPS
        }
        return if (facePresent) ACTIVE_FPS else IDLE_FPS
    }

    fun shouldProcess(lastProcessedMs: Long, nowMs: Long, facePresent: Boolean): Boolean {
        if (lastProcessedMs < 0L) return true
        val fps = targetFps(facePresent, nowMs)
        val interval = 1_000L / fps
        return nowMs - lastProcessedMs >= interval
    }

    companion object {
        const val THERMAL_STATUS_NONE = 0
        const val THERMAL_STATUS_LIGHT = 1
        const val THERMAL_STATUS_MODERATE = 2
        const val THERMAL_STATUS_SEVERE = 3
        const val THERMAL_STATUS_CRITICAL = 4
        const val THERMAL_STATUS_EMERGENCY = 5
        const val THERMAL_STATUS_SHUTDOWN = 6
        const val IDLE_FPS = 2
        const val ACTIVE_FPS = 5
        const val REDUCED_FPS = 2
    }
}
