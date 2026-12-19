package com.bhickta.faceattendance.sync

import kotlin.random.Random

/** Pure batching/jitter helpers for sync cadence and tests. */
object SyncCadence {
    fun planBatchCount(
        pending: Int,
        batchSize: Int = AttendanceApiClient.MAX_BATCH_SIZE,
        maxBatches: Int = AttendanceSyncWorker.MAXIMUM_BATCHES_PER_RUN,
    ): Int {
        if (pending <= 0) return 0
        return minOf(maxBatches, (pending + batchSize - 1) / batchSize)
    }

    fun randomInitialDelaySeconds(random: Random = Random): Long = random.nextLong(0L, 121L)
}
