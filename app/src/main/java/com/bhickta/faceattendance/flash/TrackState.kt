package com.bhickta.faceattendance.flash

import java.util.ArrayDeque

/** Per-track ring buffer and lifecycle state for one person's face. */
class TrackState(
    val trackId: Int,
    val windowSize: Int = FlashConfig.DEFAULT.windowSize,
) {
    private val buffer = ArrayDeque<FrameObservation>()
    var firstSeenMs: Long? = null
        private set
    var lastSeenMs: Long = 0L
        private set
    var lastProcessedMs: Long = Long.MIN_VALUE / 4
        private set
    var lastBoxArea: Float = 0f
        private set
    var confirmed: Boolean = false
    var duplicateHoldNotified: Boolean = false

    val observations: List<FrameObservation>
        get() = buffer.toList()

    fun add(observation: FrameObservation) {
        if (firstSeenMs == null) firstSeenMs = observation.timestampMs
        lastSeenMs = maxOf(lastSeenMs, observation.timestampMs)
        lastBoxArea = observation.faceBox.area
        buffer.addLast(observation)
        while (buffer.size > windowSize) {
            buffer.removeFirst()
        }
    }

    fun isExpired(nowMs: Long, expiryMs: Long = FlashConfig.DEFAULT.trackExpiryMs): Boolean =
        nowMs - lastSeenMs > expiryMs

    fun ageMs(nowMs: Long): Long = (firstSeenMs?.let { nowMs - it } ?: 0L).coerceAtLeast(0L)

    fun spanMs(): Long {
        val first = buffer.peekFirst()?.timestampMs ?: return 0L
        val last = buffer.peekLast()?.timestampMs ?: return 0L
        return (last - first).coerceAtLeast(0L)
    }

    fun markProcessed(nowMs: Long) {
        lastProcessedMs = nowMs
    }
}
