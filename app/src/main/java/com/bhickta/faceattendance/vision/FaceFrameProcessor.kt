package com.bhickta.faceattendance.vision

import com.bhickta.faceattendance.flash.FaceBox
import com.bhickta.faceattendance.flash.FrameBudget
import com.bhickta.faceattendance.flash.FrameObservation
import com.bhickta.faceattendance.flash.TrackState

/** Stabilises ML Kit tracking ids across id resets and schedules faces per frame budget. */
class FaceFrameProcessor(
    private val overlapThreshold: Float = 0.70f,
    private val expiryMs: Long = 1_500L,
) {
    private val stableByRawId = mutableMapOf<Int, Int>()
    private val lastBoxByStableId = mutableMapOf<Int, FaceBox>()
    private val tracks = LinkedHashMap<Int, TrackState>()

    fun resolveTrackId(rawTrackId: Int, box: FaceBox): Int {
        stableByRawId[rawTrackId]?.let { stableId ->
            lastBoxByStableId[stableId] = box
            return stableId
        }
        val overlap = lastBoxByStableId.entries
            .maxByOrNull { box.overlapFraction(it.value) }
            ?.takeIf { box.overlapFraction(it.value) >= overlapThreshold }
        if (overlap != null) {
            stableByRawId[rawTrackId] = overlap.key
            lastBoxByStableId[overlap.key] = box
            return overlap.key
        }
        stableByRawId[rawTrackId] = rawTrackId
        lastBoxByStableId[rawTrackId] = box
        return rawTrackId
    }

    fun selectIds(
        faces: List<Pair<Int, FaceBox>>,
        nowMs: Long,
        budget: Int,
    ): Set<Int> {
        prune(nowMs)
        for ((trackId, box) in faces) {
            val track = tracks.getOrPut(trackId) { TrackState(trackId) }
            track.add(
                FrameObservation(
                    trackId = trackId,
                    timestampMs = nowMs,
                    faceBox = box,
                    yaw = 0f,
                    roll = 0f,
                    livenessScore = 0f,
                ),
            )
        }
        // One face per stable track id per frame.
        val uniqueTracks = faces.distinctBy { it.first }.mapNotNull { tracks[it.first] }
        return FrameBudget.select(uniqueTracks, nowMs, maxFaces = budget).map { it.trackId }.toSet()
    }

    fun prune(nowMs: Long) {
        val expired = tracks.values.filter { it.isExpired(nowMs, expiryMs) }.map { it.trackId }
        expired.forEach { trackId ->
            tracks.remove(trackId)
            lastBoxByStableId.remove(trackId)
            stableByRawId.entries.removeIf { it.value == trackId }
        }
    }

    fun reset() {
        stableByRawId.clear()
        lastBoxByStableId.clear()
        tracks.clear()
    }
}
