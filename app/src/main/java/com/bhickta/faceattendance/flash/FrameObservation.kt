package com.bhickta.faceattendance.flash

data class FaceBox(
    val left: Float,
    val top: Float,
    val right: Float,
    val bottom: Float,
) {
    val width: Float get() = (right - left).coerceAtLeast(0f)
    val height: Float get() = (bottom - top).coerceAtLeast(0f)
    val area: Float get() = width * height
    val centerX: Float get() = (left + right) / 2f
    val centerY: Float get() = (top + bottom) / 2f

    fun overlapFraction(other: FaceBox): Float {
        val overlapWidth = (minOf(right, other.right) - maxOf(left, other.left)).coerceAtLeast(0f)
        val overlapHeight = (minOf(bottom, other.bottom) - maxOf(top, other.top)).coerceAtLeast(0f)
        val overlap = overlapWidth * overlapHeight
        val smaller = minOf(area, other.area)
        return if (smaller <= 0f) 0f else overlap / smaller
    }
}

data class FrameObservation(
    val trackId: Int,
    val timestampMs: Long,
    val faceBox: FaceBox,
    val yaw: Float,
    val roll: Float,
    val eyeOpenProbability: Float? = null,
    val qualityOk: Boolean = true,
    val livenessScore: Float,
    val topPersonId: String? = null,
    val topScore: Float = 0f,
    val runnerUpScore: Float = 0f,
    val embedding: FloatArray = FloatArray(0),
) {
    val margin: Float get() = topScore - runnerUpScore

    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is FrameObservation) return false
        return trackId == other.trackId && timestampMs == other.timestampMs &&
            faceBox == other.faceBox && yaw == other.yaw && roll == other.roll &&
            eyeOpenProbability == other.eyeOpenProbability && qualityOk == other.qualityOk &&
            livenessScore == other.livenessScore && topPersonId == other.topPersonId &&
            topScore == other.topScore && runnerUpScore == other.runnerUpScore &&
            embedding.contentEquals(other.embedding)
    }

    override fun hashCode(): Int {
        var result = trackId
        result = 31 * result + timestampMs.hashCode()
        result = 31 * result + faceBox.hashCode()
        result = 31 * result + yaw.hashCode()
        result = 31 * result + roll.hashCode()
        result = 31 * result + (eyeOpenProbability?.hashCode() ?: 0)
        result = 31 * result + qualityOk.hashCode()
        result = 31 * result + livenessScore.hashCode()
        result = 31 * result + (topPersonId?.hashCode() ?: 0)
        result = 31 * result + topScore.hashCode()
        result = 31 * result + runnerUpScore.hashCode()
        result = 31 * result + embedding.contentHashCode()
        return result
    }
}
