package com.bhickta.faceattendance.vision

/** Recognition thresholds delivered by sync_state, with safe clamping and compiled defaults. */
data class RecognitionConfig(
    val threshold: Float,
    val margin: Float,
    val livenessThreshold: Float,
) {
    fun clamped(): RecognitionConfig = RecognitionConfig(
        threshold = clamp(threshold, MINIMUM_THRESHOLD, MAXIMUM_THRESHOLD, DEFAULT.threshold),
        margin = clamp(margin, MINIMUM_MARGIN, MAXIMUM_MARGIN, DEFAULT.margin),
        livenessThreshold = clamp(
            livenessThreshold,
            MINIMUM_LIVENESS,
            MAXIMUM_LIVENESS,
            DEFAULT.livenessThreshold,
        ),
    )

    companion object {
        const val MINIMUM_THRESHOLD = 0.55f
        const val MAXIMUM_THRESHOLD = 0.90f
        const val MINIMUM_MARGIN = 0.02f
        const val MAXIMUM_MARGIN = 0.20f
        const val MINIMUM_LIVENESS = 0.85f
        const val MAXIMUM_LIVENESS = 0.99f

        val DEFAULT = RecognitionConfig(0.72f, 0.08f, 0.85f)

        fun clamp(value: Float, minimum: Float, maximum: Float, fallback: Float): Float {
            if (value.isNaN() || value.isInfinite()) return fallback
            return value.coerceIn(minimum, maximum)
        }

        fun fromServer(
            threshold: Double?,
            margin: Double?,
            livenessThreshold: Double?,
            previous: RecognitionConfig = DEFAULT,
        ): RecognitionConfig {
            val validThreshold = threshold?.takeIf { it.isFinite() }?.toFloat()
            val validMargin = margin?.takeIf { it.isFinite() }?.toFloat()
            val validLiveness = livenessThreshold?.takeIf { it.isFinite() }?.toFloat()
            return RecognitionConfig(
                threshold = validThreshold?.coerceIn(MINIMUM_THRESHOLD, MAXIMUM_THRESHOLD)
                    ?: previous.threshold,
                margin = validMargin?.coerceIn(MINIMUM_MARGIN, MAXIMUM_MARGIN)
                    ?: previous.margin,
                livenessThreshold = validLiveness?.coerceIn(MINIMUM_LIVENESS, MAXIMUM_LIVENESS)
                    ?: previous.livenessThreshold,
            )
        }
    }
}

/** Process-wide current config updated after each successful sync. */
object RecognitionConfigStore {
    @Volatile
    var current: RecognitionConfig = RecognitionConfig.DEFAULT
}
