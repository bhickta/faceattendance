package com.bhickta.faceattendance.vision

import android.graphics.PointF
import android.graphics.Rect
import com.google.mlkit.vision.face.Face
import com.google.mlkit.vision.face.FaceLandmark
import org.opencv.core.Core
import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.MatOfDouble
import org.opencv.core.MatOfPoint2f
import org.opencv.core.Point
import org.opencv.core.Rect as CvRect
import org.opencv.core.Scalar
import org.opencv.core.Size
import org.opencv.dnn.Dnn
import org.opencv.dnn.Net
import org.opencv.imgproc.Imgproc
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min

/** Shared per-face quality, liveness, alignment and embedding stages. */
internal class FaceStages(
    private val recognition: Net,
    private val passiveLivenessModels: List<Net>,
) {
    fun passesPoseAndSize(face: Face, frame: Mat): Boolean {
        val box = face.boundingBox
        val coverage = box.width().toDouble() * box.height() / (frame.width() * frame.height())
        return box.width() >= MINIMUM_FACE_PIXELS &&
            box.height() >= MINIMUM_FACE_PIXELS &&
            coverage >= MINIMUM_FACE_COVERAGE &&
            abs(face.headEulerAngleY) <= MAXIMUM_YAW_DEGREES &&
            abs(face.headEulerAngleZ) <= MAXIMUM_ROLL_DEGREES
    }

    fun imageQuality(frame: Mat, box: Rect): ImageQuality {
        val bounded = boundedRect(box, frame.width(), frame.height()) ?: return ImageQuality(false)
        val face = frame.submat(bounded)
        val gray = Mat()
        val laplacian = Mat()
        val mean = MatOfDouble()
        val deviation = MatOfDouble()
        return try {
            Imgproc.cvtColor(face, gray, Imgproc.COLOR_RGBA2GRAY)
            Imgproc.Laplacian(gray, laplacian, CvType.CV_64F)
            Core.meanStdDev(laplacian, mean, deviation)
            val brightness = Core.mean(gray).`val`[0]
            val sharpness = deviation.get(0, 0)[0] * deviation.get(0, 0)[0]
            ImageQuality(
                brightness in MINIMUM_BRIGHTNESS..MAXIMUM_BRIGHTNESS &&
                    sharpness >= MINIMUM_LAPLACIAN_VARIANCE,
            )
        } finally {
            face.release()
            gray.release()
            laplacian.release()
            mean.release()
            deviation.release()
        }
    }

    fun passiveLiveness(frame: Mat, box: Rect): Float {
        val scales = floatArrayOf(2.7f, 4f)
        return passiveLivenessModels.indices.map { index ->
            val crop = scaledCrop(frame, box, scales[index])
            val bgr = Mat()
            val blob: Mat
            try {
                Imgproc.cvtColor(crop, bgr, Imgproc.COLOR_RGBA2BGR)
                // The pinned MiniFASNet checkpoints expect raw 0-255 BGR input:
                // upstream's ToTensor returns img.float() without dividing by 255.
                blob = Dnn.blobFromImage(
                    bgr,
                    1.0,
                    Size(80.0, 80.0),
                    Scalar(0.0),
                    false,
                    false,
                )
            } finally {
                crop.release()
            }
            try {
                passiveLivenessModels[index].setInput(blob)
                val output = passiveLivenessModels[index].forward()
                try {
                    softmax(output)[LIVE_CLASS_INDEX]
                } finally {
                    output.release()
                }
            } finally {
                blob.release()
                bgr.release()
            }
        }.average().toFloat()
    }

    fun align(frame: Mat, face: Face): Mat? {
        val leftEye = face.landmark(FaceLandmark.LEFT_EYE) ?: return null
        val rightEye = face.landmark(FaceLandmark.RIGHT_EYE) ?: return null
        val leftMouth = face.landmark(FaceLandmark.MOUTH_LEFT) ?: return null
        val rightMouth = face.landmark(FaceLandmark.MOUTH_RIGHT) ?: return null
        val mouth = PointF(
            (leftMouth.x + rightMouth.x) / 2f,
            (leftMouth.y + rightMouth.y) / 2f,
        )
        val source = MatOfPoint2f(
            Point(leftEye.x.toDouble(), leftEye.y.toDouble()),
            Point(rightEye.x.toDouble(), rightEye.y.toDouble()),
            Point(mouth.x.toDouble(), mouth.y.toDouble()),
        )
        val destination = MatOfPoint2f(
            Point(40.3928, 59.0815),
            Point(87.3757, 59.0815),
            Point(64.1881, 105.5481),
        )
        val transform = Imgproc.getAffineTransform(source, destination)
        val aligned = Mat()
        try {
            Imgproc.warpAffine(
                frame,
                aligned,
                transform,
                Size(RECOGNITION_SIZE.toDouble(), RECOGNITION_SIZE.toDouble()),
                Imgproc.INTER_LINEAR,
                Core.BORDER_REPLICATE,
            )
            return aligned
        } catch (error: Throwable) {
            aligned.release()
            throw error
        } finally {
            source.release()
            destination.release()
            transform.release()
        }
    }

    fun embedding(alignedRgba: Mat): FloatArray {
        val bgr = Mat()
        Imgproc.cvtColor(alignedRgba, bgr, Imgproc.COLOR_RGBA2BGR)
        val blob = Dnn.blobFromImage(bgr, 1.0, Size(128.0, 128.0), Scalar(0.0), false, false)
        return try {
            recognition.setInput(blob)
            val output = recognition.forward()
            try {
                val values = FloatArray(BiometricRosterStore.EMBEDDING_SIZE)
                output.get(intArrayOf(0, 0, 0, 0), values)
                CosineMatcher.normalize(values)
            } finally {
                output.release()
            }
        } finally {
            blob.release()
            bgr.release()
        }
    }

    private fun scaledCrop(frame: Mat, box: Rect, scale: Float): Mat {
        val centerX = box.exactCenterX()
        val centerY = box.exactCenterY()
        val width = min(frame.width().toFloat(), box.width() * scale)
        val height = min(frame.height().toFloat(), box.height() * scale)
        var left = centerX - width / 2f
        var top = centerY - height / 2f
        left = left.coerceIn(0f, frame.width() - width)
        top = top.coerceIn(0f, frame.height() - height)
        val region = CvRect(left.toInt(), top.toInt(), max(1, width.toInt()), max(1, height.toInt()))
        val crop = frame.submat(region)
        val resized = Mat()
        try {
            Imgproc.resize(crop, resized, Size(80.0, 80.0))
            return resized
        } finally {
            crop.release()
        }
    }

    private fun boundedRect(box: Rect, width: Int, height: Int): CvRect? {
        val left = box.left.coerceIn(0, width - 1)
        val top = box.top.coerceIn(0, height - 1)
        val right = box.right.coerceIn(left + 1, width)
        val bottom = box.bottom.coerceIn(top + 1, height)
        if (right <= left || bottom <= top) return null
        return CvRect(left, top, right - left, bottom - top)
    }

    private fun softmax(output: Mat): FloatArray {
        val logits = FloatArray(output.total().toInt())
        output.get(0, 0, logits)
        val maximum = logits.max()
        val exponentials = logits.map { exp((it - maximum).toDouble()) }
        val total = exponentials.sum()
        return FloatArray(logits.size) { (exponentials[it] / total).toFloat() }
    }

    private fun Face.landmark(type: Int): PointF? = getLandmark(type)?.position

    data class ImageQuality(val acceptable: Boolean)

    companion object {
        private const val RECOGNITION_SIZE = 128
        private const val LIVE_CLASS_INDEX = 1
        private const val MINIMUM_FACE_PIXELS = 140
        private const val MINIMUM_FACE_COVERAGE = 0.02
        private const val MAXIMUM_YAW_DEGREES = 25f
        private const val MAXIMUM_ROLL_DEGREES = 20f
        private const val MINIMUM_BRIGHTNESS = 35.0
        private const val MAXIMUM_BRIGHTNESS = 230.0
        private const val MINIMUM_LAPLACIAN_VARIANCE = 45.0
    }
}
