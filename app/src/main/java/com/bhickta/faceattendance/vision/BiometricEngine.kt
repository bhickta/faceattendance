package com.bhickta.faceattendance.vision

import android.graphics.Bitmap
import android.content.Context
import com.bhickta.faceattendance.BuildConfig
import com.bhickta.faceattendance.attendance.RecognitionEvidence
import com.bhickta.faceattendance.flash.FaceBox
import com.bhickta.faceattendance.flash.FlashConfig

data class FaceResult(
    val trackId: Int,
    val faceBox: FaceBox,
    val qualityOk: Boolean,
    val qualityRejectedReason: String? = null,
    val livenessScore: Float? = null,
    val topPersonId: String? = null,
    val topScore: Float = 0f,
    val runnerUpScore: Float = 0f,
    val embedding: FloatArray? = null,
    val yaw: Float = 0f,
    val roll: Float = 0f,
    val eyeOpenProbability: Float? = null,
    val displayName: String? = null,
    val error: String? = null,
)

interface BiometricEngine : AutoCloseable {
    val isReady: Boolean
    val isEnrollmentReady: Boolean
        get() = isReady

    /** Number of templates in the local roster, or -1 when not applicable. */
    val rosterSize: Int
        get() = -1

    suspend fun identify(bitmap: Bitmap): BiometricResult

    suspend fun analyzeFrame(
        frame: Bitmap,
        budget: Int = FlashConfig.DEFAULT.maximumFacesPerFrame,
    ): List<FaceResult> = emptyList()

    suspend fun enroll(bitmap: Bitmap): EnrollmentResult =
        EnrollmentResult.Unavailable("Enrollment is not supported")

    override fun close() = Unit
}

sealed interface EnrollmentResult {
    data class Sample(val embedding: FloatArray, val livenessScore: Double) : EnrollmentResult
    data class QualityRejected(val reason: String) : EnrollmentResult
    data object LivenessFailed : EnrollmentResult
    data class Unavailable(val reason: String) : EnrollmentResult
}

sealed interface BiometricResult {
    data class Match(
        val evidence: RecognitionEvidence,
        val displayName: String,
    ) : BiometricResult

    data object NoMatch : BiometricResult
    data object LivenessFailed : BiometricResult
    data class Unavailable(val reason: String) : BiometricResult
}

object BiometricEngineFactory {
    fun create(context: Context): BiometricEngine {
        val className = BuildConfig.BIOMETRIC_ENGINE_CLASS
        if (className.isBlank()) return UnavailableBiometricEngine
        return runCatching {
            val type = Class.forName(className)
            runCatching {
                type.getDeclaredConstructor(Context::class.java)
                    .newInstance(context.applicationContext) as BiometricEngine
            }.getOrElse {
                type.getDeclaredConstructor().newInstance() as BiometricEngine
            }
        }.getOrElse { UnavailableBiometricEngine }
    }
}

private object UnavailableBiometricEngine : BiometricEngine {
    override val isReady = false

    override suspend fun identify(bitmap: Bitmap) =
        BiometricResult.Unavailable("Offline biometric engine is not available")
}
