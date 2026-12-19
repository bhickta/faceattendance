package com.bhickta.faceattendance.flash

/** Shadow-mode flash evaluator; never throws into the legacy punch path. */
class ShadowRecorder(
    private val config: FlashConfig = FlashConfig.DEFAULT,
    private val maximumFacesPerFrame: Int = 2,
    private val policy: (List<TrackState>, Long, FlashConfig) -> Map<Int, Decision> =
        { tracks, nowMs, cfg -> FlashDecisionPolicy.decideAll(tracks, nowMs, cfg) },
    private val onError: (Throwable) -> Unit = {},
) {
    private val tracks = LinkedHashMap<Int, TrackState>()
    private var framesProcessed = 0
    private var facesProcessed = 0
    private var latestDecision: ShadowDecision = ShadowDecision.UNDECIDED
    private var lastEscalated = false

    val processedFrames: Int get() = framesProcessed
    val processedFaces: Int get() = facesProcessed
    val decision: ShadowDecision get() = latestDecision

    /** Feed frame observations; returns how many faces were processed (never throws). */
    fun onObservations(observations: List<FrameObservation>, nowMs: Long): Int {
        return try {
            val limited = observations
                .filter {
                    it.qualityOk &&
                        it.topPersonId != null &&
                        it.topScore >= config.matchThreshold &&
                        it.margin >= config.minimumMargin
                }
                .sortedByDescending { it.faceBox.area }
                .take(maximumFacesPerFrame.coerceAtLeast(0))
            for (observation in limited) {
                tracks.getOrPut(observation.trackId) { TrackState(observation.trackId, config.windowSize) }
                    .add(observation)
            }
            framesProcessed += 1
            facesProcessed += limited.size
            if (limited.isNotEmpty()) {
                val decisions = policy(tracks.values.toList(), nowMs, config)
                lastEscalated = decisions.values.any { it is Decision.Escalate }
            }
            limited.size
        } catch (error: Throwable) {
            runCatching { onError(error) }
            0
        }
    }

    /** Finish shadow evaluation for a legacy punch; maps to SAME/DIFFERENT/ESCALATED/UNDECIDED. */
    fun completeLegacyPunch(legacyPersonId: String, nowMs: Long): ShadowDecision {
        val result = try {
            val decisions = policy(tracks.values.toList(), nowMs, config)
            val confirmed = decisions.values.filterIsInstance<Decision.Confirm>()
            when {
                confirmed.any { it.personId == legacyPersonId } -> ShadowDecision.SAME
                confirmed.any { it.personId != legacyPersonId } -> ShadowDecision.DIFFERENT
                decisions.values.any { it is Decision.Escalate } || lastEscalated ->
                    ShadowDecision.ESCALATED
                else -> ShadowDecision.UNDECIDED
            }
        } catch (error: Throwable) {
            runCatching { onError(error) }
            ShadowDecision.UNDECIDED
        }
        latestDecision = result
        return result
    }

    fun reset() {
        tracks.clear()
        framesProcessed = 0
        facesProcessed = 0
        latestDecision = ShadowDecision.UNDECIDED
        lastEscalated = false
    }
}

enum class ShadowDecision {
    SAME,
    DIFFERENT,
    UNDECIDED,
    ESCALATED,
}
