package com.bhickta.faceattendance.vision

import android.graphics.Bitmap
import android.graphics.Matrix
import androidx.camera.core.ImageProxy

/** Converts CameraX YUV_420_888 analysis frames to rotated ARGB bitmaps. */
object YuvFrames {
    fun toBitmap(image: ImageProxy, rotationDegrees: Int): Bitmap {
        val width = image.width
        val height = image.height
        val yPlane = image.planes[0]
        val uPlane = image.planes[1]
        val vPlane = image.planes[2]
        val yBuffer = yPlane.buffer
        val uBuffer = uPlane.buffer
        val vBuffer = vPlane.buffer
        val yRowStride = yPlane.rowStride
        val yPixelStride = yPlane.pixelStride
        val uRowStride = uPlane.rowStride
        val uPixelStride = uPlane.pixelStride
        val vRowStride = vPlane.rowStride
        val vPixelStride = vPlane.pixelStride
        val pixels = IntArray(width * height)
        for (row in 0 until height) {
            val uvRow = row / 2
            for (column in 0 until width) {
                val yIndex = (row * yRowStride + column * yPixelStride).coerceIn(0, yBuffer.limit() - 1)
                val uvColumn = column / 2
                val uIndex = (uvRow * uRowStride + uvColumn * uPixelStride).coerceIn(0, uBuffer.limit() - 1)
                val vIndex = (uvRow * vRowStride + uvColumn * vPixelStride).coerceIn(0, vBuffer.limit() - 1)
                val y = ((yBuffer.get(yIndex).toInt() and 0xFF) - 16).coerceAtLeast(0)
                val u = (uBuffer.get(uIndex).toInt() and 0xFF) - 128
                val v = (vBuffer.get(vIndex).toInt() and 0xFF) - 128
                val r = ((1.164f * y + 1.596f * v).toInt()).coerceIn(0, 255)
                val g = ((1.164f * y - 0.392f * u - 0.813f * v).toInt()).coerceIn(0, 255)
                val b = ((1.164f * y + 2.017f * u).toInt()).coerceIn(0, 255)
                pixels[row * width + column] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
            }
        }
        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        bitmap.setPixels(pixels, 0, width, 0, 0, width, height)
        if (rotationDegrees == 0) return bitmap
        val rotated = Bitmap.createBitmap(
            bitmap,
            0,
            0,
            width,
            height,
            Matrix().apply { postRotate(rotationDegrees.toFloat()) },
            true,
        )
        if (rotated !== bitmap) bitmap.recycle()
        return rotated
    }
}
