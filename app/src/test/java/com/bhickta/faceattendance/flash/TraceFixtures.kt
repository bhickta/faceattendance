package com.bhickta.faceattendance.flash

import kotlin.math.sqrt

object TraceFixtures {
    fun unitVector(seed: Int, dimensions: Int = 256): FloatArray {
        val random = java.util.Random(seed.toLong())
        val values = FloatArray(dimensions) { random.nextGaussian().toFloat() }
        val norm = sqrt(values.sumOf { (it * it).toDouble() }).toFloat()
        return FloatArray(dimensions) { values[it] / norm }
    }

    fun observation(
        trackId: Int = 1,
        timestampMs: Long,
        topPersonId: String? = "P1",
        topScore: Float = 0.86f,
        runnerUpScore: Float = 0.30f,
        livenessScore: Float = 0.95f,
        yaw: Float = 0f,
        roll: Float = 0f,
        eyeOpenProbability: Float? = 0.80f,
        qualityOk: Boolean = true,
        embedding: FloatArray = unitVector(1),
        box: FaceBox = FaceBox(0f, 0f, 200f, 200f),
    ) = FrameObservation(
        trackId = trackId,
        timestampMs = timestampMs,
        faceBox = box,
        yaw = yaw,
        roll = roll,
        eyeOpenProbability = eyeOpenProbability,
        qualityOk = qualityOk,
        livenessScore = livenessScore,
        topPersonId = topPersonId,
        topScore = topScore,
        runnerUpScore = runnerUpScore,
        embedding = embedding,
    )

    fun genuineTrack(
        trackId: Int = 1,
        startMs: Long = 0L,
        personId: String = "P1",
        embedding: FloatArray = unitVector(1),
    ): TrackState = TrackState(trackId).apply {
        add(observation(trackId, startMs, personId, yaw = 0f, eyeOpenProbability = 0.85f, embedding = embedding))
        add(observation(trackId, startMs + 200L, personId, yaw = 3f, eyeOpenProbability = 0.20f, embedding = embedding))
        add(observation(trackId, startMs + 400L, personId, yaw = 6f, eyeOpenProbability = 0.85f, embedding = embedding))
    }

    fun staticPhotoTrack(trackId: Int = 1): TrackState = TrackState(trackId).apply {
        for (index in 0..4) {
            add(
                observation(
                    trackId,
                    timestampMs = index * 500L,
                    livenessScore = 0.93f,
                    yaw = 0f,
                    eyeOpenProbability = 0.80f,
                ),
            )
        }
    }
}
