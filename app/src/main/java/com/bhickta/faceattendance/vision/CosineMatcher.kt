package com.bhickta.faceattendance.vision

import kotlin.math.sqrt

data class TemplateMatch(
    val template: FaceTemplate,
    val similarity: Float,
    val runnerUp: Float = 0f,
) {
    val margin: Float get() = similarity - runnerUp
}

object CosineMatcher {
    fun best(
        probe: FloatArray,
        templates: List<FaceTemplate>,
        threshold: Float,
        minimumMargin: Float,
    ): TemplateMatch? = best(probe, TemplateMatrix.build(templates), threshold, minimumMargin)

    fun best(
        probe: FloatArray,
        matrix: TemplateMatrix,
        threshold: Float,
        minimumMargin: Float,
    ): TemplateMatch? {
        if (matrix.size == 0) return null
        require(probe.size == matrix.dimensions) {
            "probe must have ${matrix.dimensions} dimensions, got ${probe.size}"
        }
        var probeSquared = 0.0
        for (index in probe.indices) {
            val value = probe[index]
            require(value.isFinite()) { "probe contains non-finite value" }
            probeSquared += value * value
        }
        if (probeSquared == 0.0) return null
        val denominator = sqrt(probeSquared)
        var bestIndex = -1
        var bestScore = Float.NEGATIVE_INFINITY
        var secondScore = -1f
        val values = matrix.values
        val dimensions = matrix.dimensions
        for (row in 0 until matrix.size) {
            val offset = row * dimensions
            var dot = 0.0
            for (column in 0 until dimensions) {
                dot += probe[column] * values[offset + column]
            }
            val score = (dot / denominator).toFloat()
            if (score > bestScore) {
                if (bestIndex >= 0) secondScore = bestScore
                bestScore = score
                bestIndex = row
            } else if (score > secondScore) {
                secondScore = score
            }
        }
        if (bestIndex < 0) return null
        val runnerUp = secondScore.coerceAtLeast(0f)
        if (bestScore < threshold || bestScore - secondScore < minimumMargin) return null
        return TemplateMatch(TemplateMatrix.matchedTemplate(matrix, bestIndex), bestScore, runnerUp)
    }

    fun normalize(values: FloatArray): FloatArray {
        val length = norm(values)
        require(length > 0f && length.isFinite())
        return FloatArray(values.size) { values[it] / length }
    }

    fun norm(values: FloatArray): Float = sqrt(values.sumOf { (it * it).toDouble() }).toFloat()
}
