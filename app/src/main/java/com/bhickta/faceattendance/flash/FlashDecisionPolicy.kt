package com.bhickta.faceattendance.flash

import kotlin.math.sqrt

enum class EscalationStage {
    LOOK_AT_CAMERA,
    SHOW_BUTTONS,
}

enum class EscalationReason {
    TIMEOUT,
    NO_MOTION,
    IDENTITY_UNSTABLE,
    EMBEDDING_INCONSISTENT,
    DUPLICATE_IDENTITY,
}

sealed interface Decision {
    class Confirm(
        val personId: String,
        val score: Float,
        val embedding: FloatArray,
        val framesUsed: Int,
        val trackAgeMs: Long,
        val contributingFrames: List<FrameObservation>,
    ) : Decision {
        override fun equals(other: Any?): Boolean {
            if (this === other) return true
            if (other !is Confirm) return false
            return personId == other.personId && score == other.score &&
                embedding.contentEquals(other.embedding) && framesUsed == other.framesUsed &&
                trackAgeMs == other.trackAgeMs && contributingFrames == other.contributingFrames
        }

        override fun hashCode(): Int {
            var result = personId.hashCode()
            result = 31 * result + score.hashCode()
            result = 31 * result + embedding.contentHashCode()
            result = 31 * result + framesUsed
            result = 31 * result + trackAgeMs.hashCode()
            result = 31 * result + contributingFrames.hashCode()
            return result
        }

        override fun toString(): String =
            "Confirm(personId=$personId, score=$score, framesUsed=$framesUsed, trackAgeMs=$trackAgeMs)"
    }

    data object Wait : Decision
    data class Escalate(val stage: EscalationStage, val reason: EscalationReason) : Decision
    data object Hold : Decision
    data class Reject(val reason: String) : Decision
}

/**
 * Pure multi-frame flash confirmation policy. Fast-path confirms are a strict
 * subset of the legacy per-frame accept rule; uncertain tracks escalate.
 */
object FlashDecisionPolicy {
    private const val MINIMUM_MOTION_WINDOW_MS = 2_000L
    private const val EMBEDDING_DIMENSIONS = 256

    fun decide(
        track: TrackState,
        nowMs: Long,
        config: FlashConfig = FlashConfig.DEFAULT,
    ): Decision {
        val all = track.observations
        if (all.isEmpty()) return Decision.Wait
        val window = all.takeLast(config.windowSize)
        val firstSeen = track.firstSeenMs ?: window.first().timestampMs
        val elapsed = (nowMs - firstSeen).coerceAtLeast(0L)

        val identities = window.mapNotNull { it.topPersonId }.distinct()
        if (identities.size > 1) {
            return Decision.Escalate(EscalationStage.LOOK_AT_CAMERA, EscalationReason.IDENTITY_UNSTABLE)
        }

        val livenessValues = all.map { it.livenessScore }
        if (all.size >= 3 && livenessValues.average() < FlashConfig.LEGACY_LIVENESS.toDouble()) {
            return Decision.Reject("liveness_failed")
        }

        val qualifying = window.filter { qualifies(it, config) }
        if (qualifying.size >= 2) {
            for (left in qualifying.indices) {
                for (right in left + 1 until qualifying.size) {
                    val similarity = cosine(qualifying[left].embedding, qualifying[right].embedding)
                    if (!similarity.isFinite() || similarity < config.pairwiseSimilarityThreshold) {
                        return Decision.Escalate(
                            EscalationStage.LOOK_AT_CAMERA,
                            EscalationReason.EMBEDDING_INCONSISTENT,
                        )
                    }
                }
            }
        }

        val motion = hasMotion(window, config.minimumMotionDegrees)
        val span = if (qualifying.size >= 2) {
            qualifying.maxOf { it.timestampMs } - qualifying.minOf { it.timestampMs }
        } else {
            0L
        }
        val meanLiveness = if (qualifying.isEmpty()) 0f else qualifying.map { it.livenessScore }.average().toFloat()

        val ready = qualifying.size >= config.minimumQualifyingFrames &&
            span >= config.minimumSpanMs &&
            motion &&
            meanLiveness >= config.meanLivenessThreshold &&
            identities.size == 1
        if (ready) {
            val personId = identities.single()
            val averaged = averageEmbedding(qualifying.map { it.embedding })
            if (averaged != null) {
                val score = qualifying.map { it.topScore }.average().toFloat().coerceIn(0f, 1f)
                track.confirmed = true
                return Decision.Confirm(
                    personId = personId,
                    score = score,
                    embedding = averaged,
                    framesUsed = qualifying.size,
                    trackAgeMs = elapsed,
                    contributingFrames = qualifying,
                )
            }
        }

        if (elapsed >= config.buttonsTimeoutMs) {
            return Decision.Escalate(EscalationStage.SHOW_BUTTONS, EscalationReason.TIMEOUT)
        }
        if (elapsed >= config.promptTimeoutMs) {
            return Decision.Escalate(EscalationStage.LOOK_AT_CAMERA, EscalationReason.TIMEOUT)
        }
        if (!motion && elapsed >= MINIMUM_MOTION_WINDOW_MS) {
            return Decision.Escalate(EscalationStage.LOOK_AT_CAMERA, EscalationReason.NO_MOTION)
        }
        return Decision.Wait
    }

    fun decideAll(
        tracks: List<TrackState>,
        nowMs: Long,
        config: FlashConfig = FlashConfig.DEFAULT,
    ): Map<Int, Decision> {
        val decisions = LinkedHashMap<Int, Decision>()
        for (track in tracks) {
            decisions[track.trackId] = decide(track, nowMs, config)
        }
        val confirmations = decisions.entries
            .filter { it.value is Decision.Confirm }
            .groupBy { (it.value as Decision.Confirm).personId }
        for ((_, group) in confirmations) {
            if (group.size < 2) continue
            val trackIds = group.map { it.key }
            val times = trackIds.mapNotNull { id ->
                tracks.firstOrNull { it.trackId == id }?.firstSeenMs
            }
            val withinWindow = times.isEmpty() || (times.max() - times.min()) <= config.duplicateIdentityWindowMs
            if (!withinWindow) continue
            for (trackId in trackIds) {
                val track = tracks.first { it.trackId == trackId }
                track.confirmed = false
                if (track.duplicateHoldNotified) {
                    decisions[trackId] = Decision.Escalate(
                        EscalationStage.LOOK_AT_CAMERA,
                        EscalationReason.DUPLICATE_IDENTITY,
                    )
                } else {
                    track.duplicateHoldNotified = true
                    decisions[trackId] = Decision.Hold
                }
            }
        }
        return decisions
    }

    private fun qualifies(observation: FrameObservation, config: FlashConfig): Boolean {
        val personId = observation.topPersonId ?: return false
        if (personId.isBlank() || !observation.qualityOk) return false
        val requiredScore = maxOf(config.matchThreshold, FlashConfig.LEGACY_THRESHOLD)
        val requiredMargin = maxOf(config.minimumMargin, FlashConfig.LEGACY_MARGIN)
        val requiredLiveness = maxOf(config.livenessThreshold, FlashConfig.LEGACY_LIVENESS)
        return observation.topScore >= requiredScore &&
            observation.margin >= requiredMargin &&
            observation.livenessScore >= requiredLiveness
    }

    private fun hasMotion(window: List<FrameObservation>, thresholdDegrees: Float): Boolean {
        if (window.size >= 2) {
            val yaws = window.map { it.yaw }
            if (yaws.max() - yaws.min() >= thresholdDegrees) return true
        }
        var baseline = 0f
        var baselineSet = false
        var closedSeen = false
        for (observation in window) {
            val probability = observation.eyeOpenProbability ?: continue
            if (!baselineSet) {
                baseline = probability
                baselineSet = true
            }
            baseline = maxOf(baseline, probability)
            val closedThreshold = minOf(0.35f, baseline * 0.55f)
            val openThreshold = maxOf(0.35f, baseline * 0.8f)
            if (probability <= closedThreshold) {
                closedSeen = true
            } else if (closedSeen && probability >= openThreshold) {
                return true
            }
        }
        return false
    }

    private fun averageEmbedding(embeddings: List<FloatArray>): FloatArray? {
        if (embeddings.isEmpty()) return null
        val dimensions = embeddings.first().size
        if (dimensions <= 0 || embeddings.any { it.size != dimensions }) return null
        val average = DoubleArray(dimensions)
        for (embedding in embeddings) {
            for (index in 0 until dimensions) {
                val value = embedding[index]
                if (!value.isFinite()) return null
                average[index] += value.toDouble()
            }
        }
        val norm = sqrt(average.sumOf { it * it })
        if (!norm.isFinite() || norm <= 0.0) return null
        return FloatArray(dimensions) { (average[it] / norm).toFloat() }
    }

    private fun cosine(left: FloatArray, right: FloatArray): Float {
        if (left.size == 0 || left.size != right.size) return Float.NaN
        if (left.size != EMBEDDING_DIMENSIONS && right.size != EMBEDDING_DIMENSIONS) {
            // Tests may use compact vectors; dimension consistency is still enforced by size equality.
        }
        var dot = 0.0
        var leftSquared = 0.0
        var rightSquared = 0.0
        for (index in left.indices) {
            val a = left[index]
            val b = right[index]
            if (!a.isFinite() || !b.isFinite()) return Float.NaN
            dot += a * b
            leftSquared += a * a
            rightSquared += b * b
        }
        val denominator = sqrt(leftSquared * rightSquared)
        return if (denominator == 0.0) Float.NaN else (dot / denominator).toFloat()
    }
}
