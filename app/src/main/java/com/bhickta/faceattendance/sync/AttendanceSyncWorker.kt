package com.bhickta.faceattendance.sync

import android.content.Context
import android.os.SystemClock
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.bhickta.faceattendance.device.DeviceConfigurationStore
import com.bhickta.faceattendance.device.DeviceKeyManager
import com.bhickta.faceattendance.storage.AttendanceDatabase
import com.bhickta.faceattendance.storage.SyncState
import com.bhickta.faceattendance.vision.BiometricRoster
import com.bhickta.faceattendance.vision.BiometricRosterStore
import com.bhickta.faceattendance.vision.FaceTemplate
import com.bhickta.faceattendance.vision.OfflineBiometricEngine
import com.bhickta.faceattendance.vision.RecognitionConfig
import com.bhickta.faceattendance.vision.RecognitionConfigStore
import com.bhickta.faceattendance.vision.RosterApply
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.util.concurrent.TimeUnit

class AttendanceSyncWorker(
    context: Context,
    parameters: WorkerParameters,
) : CoroutineWorker(context, parameters) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val configuration = DeviceConfigurationStore(applicationContext).get()
            ?: return@withContext Result.success()
        val dao = AttendanceDatabase.get(applicationContext).attendanceEventDao()
        val events = dao.pending(AttendanceApiClient.MAX_BATCH_SIZE)
        try {
            val client = AttendanceApiClient(configuration, DeviceKeyManager())
            val rosterStore = BiometricRosterStore(applicationContext)
            syncRosterSafely(client, rosterStore)
            var lastServerState: ServerState? = null
            var batches = 0
            do {
                val events = dao.pending(AttendanceApiClient.MAX_BATCH_SIZE)
                if (events.isEmpty()) break
                batches += 1
                dao.recordAttempt(events.map { it.eventId }, System.currentTimeMillis())
                val submission = client.submit(events)
                lastServerState = submission.serverState
                val now = System.currentTimeMillis()
                submission.acknowledgements.forEach { acknowledgement ->
                    val state = when (acknowledgement.status) {
                        "accepted", "duplicate" -> SyncState.ACKNOWLEDGED
                        "quarantined" -> SyncState.QUARANTINED
                        "rejected" -> SyncState.REJECTED
                        else -> return@forEach
                    }
                    dao.resolve(acknowledgement.eventId, state.name, now, acknowledgement.reason)
                }
            } while (batches < MAXIMUM_BATCHES_PER_RUN && dao.pendingCount() > 0)

            val serverState = lastServerState ?: client.syncState()
            val updatedConfiguration = configuration.copy(
                branchId = serverState.branchId ?: configuration.branchId,
                gateId = serverState.gateId ?: configuration.gateId,
                directionMode = serverState.directionMode ?: configuration.directionMode,
                assignmentVersion = serverState.assignmentVersion ?: configuration.assignmentVersion,
                serverTimeEpochMillis = serverState.serverTimeEpochMillis,
                elapsedAtServerTimeMillis = SystemClock.elapsedRealtime(),
                authorizationExpiresAtEpochMillis = serverState.authorizationExpiresAtEpochMillis,
                recognitionThreshold = serverState.recognitionThreshold
                    ?: configuration.recognitionThreshold,
                recognitionMargin = serverState.recognitionMargin
                    ?: configuration.recognitionMargin,
                recognitionLivenessThreshold = serverState.recognitionLivenessThreshold
                    ?: configuration.recognitionLivenessThreshold,
                flashModeEnabled = serverState.flashModeEnabled ?: configuration.flashModeEnabled,
                flashMode = serverState.flashMode ?: configuration.flashMode,
                flashConfigJson = serverState.flashConfigJson ?: configuration.flashConfigJson,
            )
            DeviceConfigurationStore(applicationContext).save(updatedConfiguration)
            RecognitionConfigStore.current = RecognitionConfig.fromServer(
                updatedConfiguration.recognitionThreshold,
                updatedConfiguration.recognitionMargin,
                updatedConfiguration.recognitionLivenessThreshold,
                RecognitionConfigStore.current,
            )
            val now = System.currentTimeMillis()
            dao.deleteAcknowledgedBefore(now - TimeUnit.DAYS.toMillis(30))
            if (dao.pendingCount() > 0) Result.retry() else Result.success()
        } catch (error: ApiException) {
            if (error.statusCode in 400..499 && error.statusCode != 408 && error.statusCode != 429) {
                Result.failure()
            } else {
                val retryAfter = error.retryAfterSeconds
                if ((error.statusCode == 429 || error.statusCode == 503) && retryAfter != null) {
                    SyncScheduler.scheduleRetry(applicationContext, retryAfter)
                    Result.success()
                } else {
                    Result.retry()
                }
            }
        } catch (_: Exception) {
            Result.retry()
        }
    }

    companion object {
        const val MAXIMUM_BATCHES_PER_RUN = 5
    }

    private fun syncRosterSafely(client: AttendanceApiClient, store: BiometricRosterStore) {
        try {
            val current = store.get()
            val page = client.syncRoster(current?.version)
            when (page.mode) {
                "unchanged" -> return
                "delta" -> {
                    val updated = RosterApply.applyDelta(
                        current = current,
                        version = page.rosterVersion,
                        modelVersion = page.modelVersion ?: current?.modelVersion
                            ?: OfflineBiometricEngine.MODEL_VERSION,
                        added = page.templates,
                        removed = page.removed,
                    )
                    store.save(updated)
                }
                "full" -> syncFullPages(client, store, current, page)
            }
        } catch (_: Exception) {
            // A failed or invalid roster download never crashes the sync and keeps the old roster.
        }
    }

    private fun syncFullPages(
        client: AttendanceApiClient,
        store: BiometricRosterStore,
        current: BiometricRoster?,
        firstPage: RosterSyncResponse,
    ) {
        val collected = ArrayList<FaceTemplate>(firstPage.templates.size)
        collected.addAll(firstPage.templates)
        var page = firstPage
        var modelVersion = firstPage.modelVersion ?: current?.modelVersion ?: OfflineBiometricEngine.MODEL_VERSION
        while (true) {
            val cursor = page.nextCursor ?: break
            page = client.syncRoster(current?.version, cursor = cursor)
            if (page.mode != "full") return
            collected.addAll(page.templates)
            modelVersion = page.modelVersion ?: modelVersion
        }
        val roster = RosterApply.buildFull(firstPage.rosterVersion, modelVersion, collected)
        store.save(roster)
    }
}
