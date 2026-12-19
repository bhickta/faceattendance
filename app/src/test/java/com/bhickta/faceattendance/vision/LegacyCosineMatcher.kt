package com.bhickta.faceattendance.vision

import kotlin.math.sqrt

/** Copy of the original matcher kept only in tests for parity checks. */
object LegacyCosineMatcher {
    fun best(
        probe: FloatArray,
        templates: List<FaceTemplate>,
        threshold: Float,
        minimumMargin: Float,
    ): TemplateMatch? {
        if (templates.isEmpty()) return null
        val ranked = templates.map { TemplateMatch(it, cosine(probe, it.embedding)) }
            .sortedByDescending(TemplateMatch::similarity)
        val best = ranked.first()
        val runnerUp = ranked.getOrNull(1)?.similarity ?: -1f
        return best.takeIf { it.similarity >= threshold && it.similarity - runnerUp >= minimumMargin }
    }

    private fun cosine(left: FloatArray, right: FloatArray): Float {
        require(left.size == right.size)
        var dot = 0.0
        var leftSquared = 0.0
        var rightSquared = 0.0
        for (index in left.indices) {
            dot += left[index] * right[index]
            leftSquared += left[index] * left[index]
            rightSquared += right[index] * right[index]
        }
        val denominator = sqrt(leftSquared * rightSquared)
        return if (denominator == 0.0) -1f else (dot / denominator).toFloat()
    }
}
