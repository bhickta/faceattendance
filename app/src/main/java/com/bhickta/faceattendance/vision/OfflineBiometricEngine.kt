package com.bhickta.faceattendance.vision

import android.content.Context
import android.graphics.Bitmap
import android.graphics.PointF
import android.graphics.Rect
import com.bhickta.faceattendance.attendance.BiometricTimingStats
import com.bhickta.faceattendance.attendance.RecognitionEvidence
import com.bhickta.faceattendance.device.DeviceConfigurationStore
import com.bhickta.faceattendance.flash.FaceBox
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.face.Face
import com.google.mlkit.vision.face.FaceDetection
import com.google.mlkit.vision.face.FaceDetector
import com.google.mlkit.vision.face.FaceDetectorOptions
import com.google.mlkit.vision.face.FaceLandmark
import kotlinx.coroutines.suspendCancellableCoroutine
import org.opencv.android.OpenCVLoader
import org.opencv.android.Utils
import org.opencv.core.Core
import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.MatOfPoint2f
import org.opencv.core.MatOfDouble
import org.opencv.core.Point
import org.opencv.core.Rect as CvRect
import org.opencv.core.Scalar
import org.opencv.core.Size
import org.opencv.dnn.Dnn
import org.opencv.dnn.Net
import org.opencv.imgproc.Imgproc
import java.io.File
import kotlin.coroutines.resume
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min

/** Fully offline recognition and passive presentation-attack pipeline. */
class OfflineBiometricEngine(context: Context) : BiometricEngine {
    private val appContext = context.applicationContext
    private val rosterStore = BiometricRosterStore(appContext)

    init {
        DeviceConfigurationStore(appContext).get()?.let { configuration ->
            RecognitionConfigStore.current = RecognitionConfig.fromServer(
                configuration.recognitionThreshold,
                configuration.recognitionMargin,
                configuration.recognitionLivenessThreshold,
                RecognitionConfigStore.current,
            )
        }
    }
    private val detector: FaceDetector = FaceDetection.getClient(
        FaceDetectorOptions.Builder()
            .setPerformanceMode(FaceDetectorOptions.PERFORMANCE_MODE_ACCURATE)
            .setLandmarkMode(FaceDetectorOptions.LANDMARK_MODE_ALL)
            .setClassificationMode(FaceDetectorOptions.CLASSIFICATION_MODE_ALL)
            .setMinFaceSize(0.1f)
            .build(),
    )
    private val trackingDetector: FaceDetector by lazy {
        runCatching {
            FaceDetection.getClient(
                FaceDetectorOptions.Builder()
                    .setPerformanceMode(FaceDetectorOptions.PERFORMANCE_MODE_ACCURATE)
                    .setLandmarkMode(FaceDetectorOptions.LANDMARK_MODE_ALL)
                    .setClassificationMode(FaceDetectorOptions.CLASSIFICATION_MODE_ALL)
                    .setMinFaceSize(0.1f)
                    .enableTracking()
                    .build(),
            )
        }.getOrElse { detector }
    }
    private val frameProcessor = FaceFrameProcessor()
    @Volatile private var consecutiveFlashFailures = 0
    @Volatile var isFlashDisabled: Boolean = false
        private set
    private val initialization = runCatching {
        check(OpenCVLoader.initLocal()) { "OpenCV native runtime failed to initialize" }
        Models(
            recognition = loadModel(RECOGNITION_ASSET),
            passiveLiveness = LIVENESS_ASSETS.map(::loadModel),
        )
    }
    private val stages = initialization.map { FaceStages(it.recognition, it.passiveLiveness) }

    override val isReady: Boolean
        get() = initialization.isSuccess && (rosterStore.get()?.matrix?.size ?: 0) > 0

    override val isEnrollmentReady: Boolean
        get() = initialization.isSuccess

    override val rosterSize: Int
        get() = rosterStore.get()?.matrix?.size ?: 0

    override suspend fun identify(bitmap: Bitmap): BiometricResult {
        val started = System.nanoTime()
        try {
            return identifyInternal(bitmap)
        } finally {
            BiometricTimingStats.recordIdentify(System.nanoTime() - started)
        }
    }

    private suspend fun identifyInternal(bitmap: Bitmap): BiometricResult {
        val roster = rosterStore.get()
            ?: return BiometricResult.Unavailable("Biometric roster has not synchronized")
        if (roster.matrix.size == 0) {
            return BiometricResult.Unavailable("Biometric roster is empty")
        }
        return when (val capture = capture(bitmap)) {
            is CaptureResult.QualityRejected -> BiometricResult.NoMatch
            CaptureResult.LivenessFailed -> BiometricResult.LivenessFailed
            is CaptureResult.Unavailable -> BiometricResult.Unavailable(capture.reason)
            is CaptureResult.Success -> {
                val matchStarted = System.nanoTime()
                val match = try {
                    CosineMatcher.best(
                        probe = capture.embedding,
                        matrix = roster.matrix,
                        threshold = recognitionThreshold(),
                        minimumMargin = recognitionMargin(),
                    )
                } catch (_: IllegalArgumentException) {
                    return BiometricResult.Unavailable("Biometric probe is invalid")
                } finally {
                    BiometricTimingStats.recordMatch(System.nanoTime() - matchStarted)
                } ?: return BiometricResult.NoMatch
                BiometricResult.Match(
                    evidence = RecognitionEvidence(
                        personId = match.template.personId,
                        matchScore = match.similarity.coerceIn(0f, 1f).toDouble(),
                        livenessScore = capture.livenessScore.toDouble(),
                        modelVersion = MODEL_VERSION,
                        templateVersion = match.template.templateVersion,
                        rosterVersion = roster.version,
                        runnerUpScore = match.runnerUp.toDouble(),
                        margin = match.margin.toDouble(),
                    ),
                    displayName = match.template.displayName,
                )
            }
        }
    }

    private fun recognitionThreshold(): Float = RecognitionConfigStore.current.threshold

    private fun recognitionMargin(): Float = RecognitionConfigStore.current.margin

    override suspend fun enroll(bitmap: Bitmap): EnrollmentResult = when (val capture = capture(bitmap)) {
        is CaptureResult.QualityRejected -> EnrollmentResult.QualityRejected(capture.reason)
        CaptureResult.LivenessFailed -> EnrollmentResult.LivenessFailed
        is CaptureResult.Unavailable -> EnrollmentResult.Unavailable(capture.reason)
        is CaptureResult.Success -> EnrollmentResult.Sample(
            embedding = capture.embedding,
            livenessScore = capture.livenessScore.toDouble(),
        )
    }

    override suspend fun analyzeFrame(frame: Bitmap, budget: Int): List<FaceResult> {
        if (isFlashDisabled) return emptyList()
        val stages = stages.getOrElse { return emptyList() }
        val roster = rosterStore.get() ?: return emptyList()
        if (roster.matrix.size == 0) return emptyList()
        val working = downscale(frame)
        val mat = Mat()
        return try {
            Utils.bitmapToMat(working, mat)
            val faces = detectTracked(working)
                .filter {
                    val box = it.boundingBox
                    box.width() >= MINIMUM_FLASH_FACE_PIXELS &&
                        box.height() >= MINIMUM_FLASH_FACE_PIXELS &&
                        it.trackingId != null
                }
                .take(MAXIMUM_TRACKED_FACES)
            val nowMs = System.nanoTime() / 1_000_000L
            val candidates = faces.map { face ->
                val box = face.boundingBox
                val faceBox = FaceBox(box.left.toFloat(), box.top.toFloat(), box.right.toFloat(), box.bottom.toFloat())
                val rawId = face.trackingId ?: -1
                val stableId = frameProcessor.resolveTrackId(rawId, faceBox)
                Triple(stableId, face, faceBox)
            }
            val selectedIds = frameProcessor.selectIds(
                candidates.map { it.first to it.third },
                nowMs = nowMs,
                budget = budget,
            )
            val config = RecognitionConfigStore.current
            val results = candidates
                .filter { it.first in selectedIds }
                .distinctBy { it.first }
                .map { (trackId, face, faceBox) ->
                    val leftEye = face.leftEyeOpenProbability
                    val rightEye = face.rightEyeOpenProbability
                    val eyeOpen = if (leftEye != null && rightEye != null) minOf(leftEye, rightEye) else null
                    try {
                        if (!stages.passesPoseAndSize(face, mat)) {
                            return@map FaceResult(
                                trackId = trackId,
                                faceBox = faceBox,
                                qualityOk = false,
                                qualityRejectedReason = "pose_or_size",
                                yaw = face.headEulerAngleY,
                                roll = face.headEulerAngleZ,
                                eyeOpenProbability = eyeOpen,
                            )
                        }
                        val quality = stages.imageQuality(mat, face.boundingBox)
                        if (!quality.acceptable) {
                            return@map FaceResult(
                                trackId = trackId,
                                faceBox = faceBox,
                                qualityOk = false,
                                qualityRejectedReason = "image_quality",
                                yaw = face.headEulerAngleY,
                                roll = face.headEulerAngleZ,
                                eyeOpenProbability = eyeOpen,
                            )
                        }
                        val liveness = stages.passiveLiveness(mat, face.boundingBox)
                        val aligned = stages.align(mat, face)
                            ?: return@map FaceResult(
                                trackId = trackId,
                                faceBox = faceBox,
                                qualityOk = false,
                                qualityRejectedReason = "landmarks",
                                livenessScore = liveness,
                                yaw = face.headEulerAngleY,
                                roll = face.headEulerAngleZ,
                                eyeOpenProbability = eyeOpen,
                            )
                        val vector = try {
                            stages.embedding(aligned)
                        } finally {
                            aligned.release()
                        }
                        val match = if (liveness >= config.livenessThreshold) {
                            CosineMatcher.best(
                                probe = vector,
                                matrix = roster.matrix,
                                threshold = config.threshold,
                                minimumMargin = config.margin,
                            )
                        } else {
                            null
                        }
                        FaceResult(
                            trackId = trackId,
                            faceBox = faceBox,
                            qualityOk = true,
                            livenessScore = liveness,
                            topPersonId = match?.template?.personId,
                            topScore = match?.similarity ?: 0f,
                            runnerUpScore = match?.runnerUp ?: 0f,
                            embedding = vector,
                            yaw = face.headEulerAngleY,
                            roll = face.headEulerAngleZ,
                            eyeOpenProbability = eyeOpen,
                            displayName = match?.template?.displayName,
                        )
                    } catch (error: Throwable) {
                        FaceResult(
                            trackId = trackId,
                            faceBox = faceBox,
                            qualityOk = false,
                            error = error.message ?: "unavailable",
                        )
                    }
                }
            if (results.any { it.error != null }) {
                consecutiveFlashFailures += 1
                if (consecutiveFlashFailures >= MAXIMUM_FLASH_FAILURES) isFlashDisabled = true
            } else if (results.isNotEmpty()) {
                consecutiveFlashFailures = 0
            }
            results
        } catch (_: Throwable) {
            consecutiveFlashFailures += 1
            if (consecutiveFlashFailures >= MAXIMUM_FLASH_FAILURES) isFlashDisabled = true
            emptyList()
        } finally {
            mat.release()
            if (working !== frame) working.recycle()
        }
    }

    private suspend fun detectTracked(bitmap: Bitmap): List<Face> = suspendCancellableCoroutine { continuation ->
        trackingDetector.process(InputImage.fromBitmap(bitmap, 0))
            .addOnSuccessListener { if (continuation.isActive) continuation.resume(it) }
            .addOnFailureListener { if (continuation.isActive) continuation.resume(emptyList()) }
    }

    private suspend fun capture(bitmap: Bitmap): CaptureResult {
        val stages = stages.getOrElse {
            return CaptureResult.Unavailable("Model initialization failed")
        }
        val working = downscale(bitmap)
        val frame = Mat()
        return try {
            val faces = detect(working)
            if (faces.isEmpty()) return CaptureResult.QualityRejected("no_face")
            if (faces.size > 1) return CaptureResult.QualityRejected("multiple_faces")
            val face = faces.single()
            Utils.bitmapToMat(working, frame)
            if (!stages.passesPoseAndSize(face, frame)) return CaptureResult.QualityRejected("pose_or_size")
            val quality = stages.imageQuality(frame, face.boundingBox)
            if (!quality.acceptable) return CaptureResult.QualityRejected("image_quality")
            val liveness = stages.passiveLiveness(frame, face.boundingBox)
            if (liveness < RecognitionConfigStore.current.livenessThreshold) {
                return CaptureResult.LivenessFailed
            }
            val aligned = stages.align(frame, face) ?: return CaptureResult.QualityRejected("landmarks")
            val vector = try {
                stages.embedding(aligned)
            } finally {
                aligned.release()
            }
            CaptureResult.Success(vector, liveness)
        } catch (_: Throwable) {
            CaptureResult.Unavailable("Offline biometric processing failed")
        } finally {
            frame.release()
            if (working !== bitmap) working.recycle()
        }
    }

    private fun downscale(bitmap: Bitmap): Bitmap {
        val longest = max(bitmap.width, bitmap.height)
        if (longest <= MAXIMUM_WORKING_DIMENSION) return bitmap
        val ratio = MAXIMUM_WORKING_DIMENSION.toDouble() / longest
        return Bitmap.createScaledBitmap(
            bitmap,
            max(1, (bitmap.width * ratio).toInt()),
            max(1, (bitmap.height * ratio).toInt()),
            true,
        )
    }

    private suspend fun detect(bitmap: Bitmap): List<Face> = suspendCancellableCoroutine { continuation ->
        detector.process(InputImage.fromBitmap(bitmap, 0))
            .addOnSuccessListener { if (continuation.isActive) continuation.resume(it) }
            .addOnFailureListener { if (continuation.isActive) continuation.resume(emptyList()) }
    }

    private fun loadModel(assetName: String): Net {
        val target = File(appContext.codeCacheDir, assetName.substringAfterLast('/'))
        if (!target.exists() || target.length() != appContext.assets.open(assetName).use { it.available().toLong() }) {
            appContext.assets.open(assetName).use { input ->
                target.outputStream().use(input::copyTo)
            }
        }
        return Dnn.readNetFromONNX(target.absolutePath).also {
            it.setPreferableBackend(Dnn.DNN_BACKEND_OPENCV)
            it.setPreferableTarget(Dnn.DNN_TARGET_CPU)
        }
    }

    override fun close() {
        detector.close()
        if (trackingDetector !== detector) trackingDetector.close()
        initialization.getOrNull()?.close()
    }

    private sealed interface CaptureResult {
        data class Success(val embedding: FloatArray, val livenessScore: Float) : CaptureResult
        data class QualityRejected(val reason: String) : CaptureResult
        data object LivenessFailed : CaptureResult
        data class Unavailable(val reason: String) : CaptureResult
    }

    private data class Models(val recognition: Net, val passiveLiveness: List<Net>) : AutoCloseable {
        override fun close() = Unit
    }

    companion object {
        const val MODEL_VERSION = "intel-face-reidentification-retail-0095-onnx-v1"
        private const val RECOGNITION_ASSET = "models/face-reidentification-retail-0095.onnx"
        private val LIVENESS_ASSETS = listOf(
            "models/2.7_80x80_MiniFASNetV2.onnx",
            "models/4_0_0_80x80_MiniFASNetV1SE.onnx",
        )
        private const val MATCH_THRESHOLD = 0.72f
        private const val MINIMUM_MATCH_MARGIN = 0.08f
        private const val LIVENESS_THRESHOLD = 0.85f
        private const val MAXIMUM_WORKING_DIMENSION = 1280
        private const val MINIMUM_FLASH_FACE_PIXELS = 140
        private const val MAXIMUM_TRACKED_FACES = 8
        private const val MAXIMUM_FLASH_FAILURES = 3
    }
}
