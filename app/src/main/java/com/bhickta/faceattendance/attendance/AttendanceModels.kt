package com.bhickta.faceattendance.attendance

enum class AttendanceDirection {
    IN,
    OUT,
}

enum class TimestampConfidence {
    TRUSTED,
    UNVERIFIED,
    CLOCK_CHANGED,
}

data class FlashEvidence(
    val captureMode: String? = null,
    val captureGroupId: String? = null,
    val groupSize: Int? = null,
    val trackAgeMs: Int? = null,
    val framesUsed: Int? = null,
    val escalated: Boolean? = null,
    val directionSource: String? = null,
    val shadowDecision: String? = null,
)

fun flashFieldMap(evidence: FlashEvidence?): Map<String, Any> {
    if (evidence == null) return emptyMap()
    val result = LinkedHashMap<String, Any>()
    evidence.captureMode?.let { result["capture_mode"] = it }
    evidence.captureGroupId?.let { result["capture_group_id"] = it }
    evidence.groupSize?.let { result["group_size"] = it }
    evidence.trackAgeMs?.let { result["track_age_ms"] = it }
    evidence.framesUsed?.let { result["frames_used"] = it }
    evidence.escalated?.let { result["escalated"] = it }
    evidence.directionSource?.let { result["direction_source"] = it }
    evidence.shadowDecision?.let { result["shadow_decision"] = it }
    return result
}

data class RecognitionEvidence(
    val personId: String,
    val matchScore: Double,
    val livenessScore: Double,
    val modelVersion: String,
    val templateVersion: String,
    val rosterVersion: String,
    val runnerUpScore: Double? = null,
    val margin: Double? = null,
    val flashEvidence: FlashEvidence? = null,
)

data class DeviceAssignment(
    val deviceId: String,
    val branchId: String,
    val gateId: String,
    val assignmentVersion: String,
)

data class TimingSnapshot(
    val matchMsP50: Double,
    val matchMsP95: Double,
    val identifyMsP95: Double,
)

/** Bounded ring buffer of identify and match timings in nanoseconds. */
object BiometricTimingStats {
    private const val CAPACITY = 200
    private val identifySamples = LongArray(CAPACITY)
    private val matchSamples = LongArray(CAPACITY)
    private var identifyCount = 0
    private var identifyNext = 0
    private var matchCount = 0
    private var matchNext = 0

    @Synchronized
    fun recordIdentify(nanos: Long) {
        if (nanos < 0) return
        identifySamples[identifyNext] = nanos
        identifyNext = (identifyNext + 1) % CAPACITY
        identifyCount = minOf(identifyCount + 1, CAPACITY)
    }

    @Synchronized
    fun recordMatch(nanos: Long) {
        if (nanos < 0) return
        matchSamples[matchNext] = nanos
        matchNext = (matchNext + 1) % CAPACITY
        matchCount = minOf(matchCount + 1, CAPACITY)
    }

    @Synchronized
    fun snapshot(): TimingSnapshot = TimingSnapshot(
        matchMsP50 = roundMillis(percentileNanos(matchSamples, matchCount, 50.0)),
        matchMsP95 = roundMillis(percentileNanos(matchSamples, matchCount, 95.0)),
        identifyMsP95 = roundMillis(percentileNanos(identifySamples, identifyCount, 95.0)),
    )

    @Synchronized
    fun reset() {
        identifyCount = 0
        identifyNext = 0
        matchCount = 0
        matchNext = 0
    }

    fun percentileNanos(samples: LongArray, count: Int, percentile: Double): Double {
        if (count <= 0) return 0.0
        val sorted = samples.copyOf(count).also { it.sort() }
        return percentileSorted(sorted.map(Long::toDouble), percentile)
    }

    fun percentileSorted(sorted: List<Double>, percentile: Double): Double {
        if (sorted.isEmpty()) return 0.0
        if (sorted.size == 1) return sorted[0]
        val rank = (percentile / 100.0) * (sorted.size - 1)
        val lower = kotlin.math.floor(rank).toInt()
        val upper = kotlin.math.ceil(rank).toInt()
        if (lower == upper) return sorted[lower]
        val weight = rank - lower
        return sorted[lower] * (1 - weight) + sorted[upper] * weight
    }

    private fun roundMillis(nanos: Double): Double =
        kotlin.math.round((nanos / 1_000_000.0) * 100.0) / 100.0
}
