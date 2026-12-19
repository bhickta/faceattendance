package com.bhickta.faceattendance.flash

/** Fair per-frame scheduling: unconfirmed first, then oldest processed, then largest face. */
object FrameBudget {
    fun select(
        tracks: List<TrackState>,
        nowMs: Long,
        maxFaces: Int = FlashConfig.DEFAULT.maximumFacesPerFrame,
    ): List<TrackState> {
        if (tracks.isEmpty() || maxFaces <= 0) return emptyList()
        val selected = tracks
            .asSequence()
            .sortedWith(
                compareBy<TrackState> { if (it.confirmed) 1 else 0 }
                    .thenByDescending { nowMs - it.lastProcessedMs }
                    .thenByDescending { it.lastBoxArea },
            )
            .take(maxFaces)
            .toList()
        selected.forEach { it.markProcessed(nowMs) }
        return selected
    }
}
