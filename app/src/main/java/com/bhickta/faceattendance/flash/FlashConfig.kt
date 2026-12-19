package com.bhickta.faceattendance.flash

data class FlashConfig(
    val matchThreshold: Float = 0.76f,
    val minimumMargin: Float = 0.10f,
    val livenessThreshold: Float = 0.90f,
    val meanLivenessThreshold: Float = 0.92f,
    val minimumQualifyingFrames: Int = 3,
    val windowSize: Int = 5,
    val minimumSpanMs: Long = 400L,
    val pairwiseSimilarityThreshold: Float = 0.85f,
    val minimumMotionDegrees: Float = 3f,
    val duplicateIdentityWindowMs: Long = 2_000L,
    val promptTimeoutMs: Long = 3_000L,
    val buttonsTimeoutMs: Long = 6_000L,
    val trackExpiryMs: Long = 1_500L,
    val maximumTracks: Int = 8,
    val maximumFacesPerFrame: Int = 4,
    val frameBudgetMs: Long = 250L,
) {
    init {
        require(isSaferThanLegacy()) {
            "Flash thresholds must be at least as strict as the legacy 0.72 / 0.08 / 0.85 rule"
        }
    }

    fun isSaferThanLegacy(): Boolean =
        matchThreshold >= LEGACY_THRESHOLD &&
            minimumMargin >= LEGACY_MARGIN &&
            livenessThreshold >= LEGACY_LIVENESS

    companion object {
        const val LEGACY_THRESHOLD = 0.72f
        const val LEGACY_MARGIN = 0.08f
        const val LEGACY_LIVENESS = 0.85f

        const val MINIMUM_THRESHOLD = 0.72f
        const val MAXIMUM_THRESHOLD = 0.95f
        const val MINIMUM_MARGIN = 0.08f
        const val MAXIMUM_MARGIN = 0.25f
        const val MINIMUM_LIVENESS = 0.85f
        const val MAXIMUM_LIVENESS = 0.99f
        const val MINIMUM_WINDOW = 3
        const val MAXIMUM_WINDOW = 8
        const val DEFAULT_WINDOW = 5

        val DEFAULT = FlashConfig()

        fun fromServer(
            values: Map<String, Any?>,
            previous: FlashConfig = DEFAULT,
        ): FlashConfig {
            fun number(key: String): Double? = (values[key] as? Number)?.toDouble()
            fun floatValue(key: String, current: Float, minimum: Float, maximum: Float): Float {
                val raw = number(key) ?: return current
                if (!raw.isFinite()) return current
                return raw.toFloat().coerceIn(minimum, maximum)
            }

            fun intValue(key: String, current: Int, minimum: Int, maximum: Int): Int {
                val raw = number(key) ?: return current
                if (!raw.isFinite()) return current
                return raw.toInt().coerceIn(minimum, maximum)
            }

            fun longValue(key: String, current: Long, minimum: Long, maximum: Long): Long {
                val raw = number(key) ?: return current
                if (!raw.isFinite()) return current
                return raw.toLong().coerceIn(minimum, maximum)
            }

            val windowSize = intValue("windowSize", previous.windowSize, MINIMUM_WINDOW, MAXIMUM_WINDOW)
            return FlashConfig(
                matchThreshold = floatValue(
                    "matchThreshold",
                    previous.matchThreshold,
                    MINIMUM_THRESHOLD,
                    MAXIMUM_THRESHOLD,
                ),
                minimumMargin = floatValue(
                    "minimumMargin",
                    previous.minimumMargin,
                    MINIMUM_MARGIN,
                    MAXIMUM_MARGIN,
                ),
                livenessThreshold = floatValue(
                    "livenessThreshold",
                    previous.livenessThreshold,
                    MINIMUM_LIVENESS,
                    MAXIMUM_LIVENESS,
                ),
                meanLivenessThreshold = floatValue(
                    "meanLivenessThreshold",
                    previous.meanLivenessThreshold,
                    MINIMUM_LIVENESS,
                    MAXIMUM_LIVENESS,
                ),
                minimumQualifyingFrames = intValue(
                    "minimumQualifyingFrames",
                    previous.minimumQualifyingFrames,
                    1,
                    windowSize,
                ),
                windowSize = windowSize,
                minimumSpanMs = longValue("minimumSpanMs", previous.minimumSpanMs, 0L, 2_000L),
                pairwiseSimilarityThreshold = floatValue(
                    "pairwiseSimilarityThreshold",
                    previous.pairwiseSimilarityThreshold,
                    0.5f,
                    0.99f,
                ),
                minimumMotionDegrees = floatValue(
                    "minimumMotionDegrees",
                    previous.minimumMotionDegrees,
                    0f,
                    20f,
                ),
                duplicateIdentityWindowMs = longValue(
                    "duplicateIdentityWindowMs",
                    previous.duplicateIdentityWindowMs,
                    0L,
                    10_000L,
                ),
                promptTimeoutMs = longValue("promptTimeoutMs", previous.promptTimeoutMs, 500L, 10_000L),
                buttonsTimeoutMs = longValue("buttonsTimeoutMs", previous.buttonsTimeoutMs, 500L, 20_000L),
                trackExpiryMs = longValue("trackExpiryMs", previous.trackExpiryMs, 200L, 5_000L),
                maximumTracks = intValue("maximumTracks", previous.maximumTracks, 1, 16),
                maximumFacesPerFrame = intValue(
                    "maximumFacesPerFrame",
                    previous.maximumFacesPerFrame,
                    1,
                    4,
                ),
                frameBudgetMs = longValue("frameBudgetMs", previous.frameBudgetMs, 50L, 1_000L),
            )
        }
    }
}
