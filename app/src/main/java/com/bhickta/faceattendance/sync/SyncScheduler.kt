package com.bhickta.faceattendance.sync

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import java.util.concurrent.TimeUnit
import kotlin.random.Random

object SyncScheduler {
    private val networkConstraint = Constraints.Builder()
        .setRequiredNetworkType(NetworkType.CONNECTED)
        .build()

    fun install(context: Context) {
        val preferences = context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE)
        val delaySeconds = if (preferences.contains(KEY_INITIAL_DELAY)) {
            preferences.getLong(KEY_INITIAL_DELAY, 0L)
        } else {
            Random.nextLong(0L, 121L).also {
                preferences.edit().putLong(KEY_INITIAL_DELAY, it).apply()
            }
        }
        val request = PeriodicWorkRequestBuilder<AttendanceSyncWorker>(15, TimeUnit.MINUTES)
            .setConstraints(networkConstraint)
            .setInitialDelay(delaySeconds, TimeUnit.SECONDS)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(
            PERIODIC_WORK,
            ExistingPeriodicWorkPolicy.KEEP,
            request,
        )
    }

    fun requestNow(context: Context, delaySeconds: Long = DEFAULT_PUNCH_DELAY_SECONDS) {
        val request = OneTimeWorkRequestBuilder<AttendanceSyncWorker>()
            .setConstraints(networkConstraint)
            .setInitialDelay(delaySeconds.coerceAtLeast(0L), TimeUnit.SECONDS)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(
            IMMEDIATE_WORK,
            ExistingWorkPolicy.KEEP,
            request,
        )
    }

    fun scheduleRetry(context: Context, delaySeconds: Long) {
        val request = OneTimeWorkRequestBuilder<AttendanceSyncWorker>()
            .setConstraints(networkConstraint)
            .setInitialDelay(delaySeconds.coerceAtLeast(1L), TimeUnit.SECONDS)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(
            DELAYED_WORK,
            ExistingWorkPolicy.KEEP,
            request,
        )
    }

    private const val PREFERENCES = "sync_schedule"
    private const val KEY_INITIAL_DELAY = "initial_delay_seconds"
    private const val DEFAULT_PUNCH_DELAY_SECONDS = 10L
    private const val PERIODIC_WORK = "attendance-periodic-sync"
    private const val IMMEDIATE_WORK = "attendance-immediate-sync"
    private const val DELAYED_WORK = "attendance-delayed-sync"
}
