package com.bhickta.faceattendance.sync

import com.bhickta.faceattendance.BuildConfig
import com.bhickta.faceattendance.attendance.BiometricTimingStats
import com.bhickta.faceattendance.attendance.FlashEvidence
import com.bhickta.faceattendance.attendance.flashFieldMap
import com.bhickta.faceattendance.device.DeviceConfiguration
import com.bhickta.faceattendance.device.DeviceKeyManager
import com.bhickta.faceattendance.storage.AttendanceEventEntity
import com.bhickta.faceattendance.vision.BiometricRoster
import com.bhickta.faceattendance.vision.BiometricRosterStore
import com.bhickta.faceattendance.vision.FaceTemplate
import com.bhickta.faceattendance.vision.OfflineBiometricEngine
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant

data class EventAcknowledgement(
    val eventId: String,
    val status: String,
    val reason: String?,
)

data class ServerState(
    val serverTimeEpochMillis: Long,
    val authorizationExpiresAtEpochMillis: Long,
    val branchId: String?,
    val gateId: String?,
    val directionMode: String?,
    val assignmentVersion: String?,
    val recognitionThreshold: Double? = null,
    val recognitionMargin: Double? = null,
    val recognitionLivenessThreshold: Double? = null,
    val flashModeEnabled: Boolean? = null,
    val flashMode: String? = null,
    val flashConfigJson: String? = null,
)

data class SubmissionResult(
    val acknowledgements: List<EventAcknowledgement>,
    val serverState: ServerState,
)

data class RosterSyncResponse(
    val mode: String,
    val rosterVersion: String,
    val modelVersion: String?,
    val templates: List<FaceTemplate>,
    val removed: List<String>,
    val nextCursor: String?,
    val warning: String?,
)

data class SelfRegistrationResult(
    val status: String,
    val employeeName: String?,
    val registration: String?,
)

class AttendanceApiClient(
    private val configuration: DeviceConfiguration,
    private val keyManager: DeviceKeyManager,
) {
    fun submit(events: List<AttendanceEventEntity>): SubmissionResult {
        require(events.isNotEmpty())
        require(events.size <= MAX_BATCH_SIZE)

        val body = JSONObject().apply {
            put("schema_version", 1)
            put("device_id", configuration.deviceId)
            put("app_version", BuildConfig.VERSION_NAME)
            put("events", JSONArray(events.map(::eventJson)))
        }.toString().toByteArray(Charsets.UTF_8)

        val response = post("submit_events", body)
        return SubmissionResult(parseAcknowledgements(response), parseServerState(response))
    }

    fun syncState(): ServerState {
        val timing = BiometricTimingStats.snapshot()
        val body = JSONObject().apply {
            put("schema_version", 1)
            put("device_id", configuration.deviceId)
            put("app_version", BuildConfig.VERSION_NAME)
            put("match_ms_p50", timing.matchMsP50)
            put("match_ms_p95", timing.matchMsP95)
            put("identify_ms_p95", timing.identifyMsP95)
        }.toString().toByteArray(Charsets.UTF_8)
        return parseServerState(post("sync_state", body))
    }

    fun syncRoster(
        currentVersion: String?,
        cursor: String? = null,
        pageSize: Int = 500,
    ): RosterSyncResponse {
        val body = JSONObject().apply {
            put("schema_version", 1)
            put("device_id", configuration.deviceId)
            put("app_version", BuildConfig.VERSION_NAME)
            put("roster_version", currentVersion)
            put("roster_mode", "v2")
            put("supports_delta", true)
            put("page_size", pageSize)
            if (cursor != null) put("cursor", cursor)
        }.toString().toByteArray(Charsets.UTF_8)
        val root = post("sync_roster", body)
        val payload = root.optJSONObject("message") ?: root
        val changed = payload.optBoolean("changed", false)
        val mode = payload.optString("mode").takeIf(String::isNotBlank)
            ?: if (changed) "full" else "unchanged"
        if (mode == "unchanged") {
            return RosterSyncResponse(
                mode = mode,
                rosterVersion = payload.getString("roster_version"),
                modelVersion = null,
                templates = emptyList(),
                removed = emptyList(),
                nextCursor = null,
                warning = null,
            )
        }
        val added = if (mode == "delta") payload.optJSONArray("added_or_changed") else payload.optJSONArray("templates")
        val templates = if (added == null) emptyList() else List(added.length()) { index ->
            parseTemplate(added.getJSONObject(index))
        }
        val removedJson = payload.optJSONArray("removed")
        val removed = if (removedJson == null) emptyList() else List(removedJson.length()) { index ->
            removedJson.getString(index)
        }
        return RosterSyncResponse(
            mode = mode,
            rosterVersion = payload.getString("roster_version"),
            modelVersion = payload.optString("model_version").takeIf(String::isNotBlank),
            templates = templates,
            removed = removed,
            nextCursor = payload.optString("next_cursor").takeIf(String::isNotBlank),
            warning = payload.optString("warning").takeIf(String::isNotBlank),
        )
    }

    private fun parseTemplate(item: JSONObject) = FaceTemplate(
        personId = item.getString("person_id"),
        displayName = item.getString("display_name"),
        templateVersion = item.getString("template_version"),
        embedding = BiometricRosterStore.decodeEmbedding(item.getString("embedding")),
    )

    fun submitSelfRegistration(
        fullName: String,
        phone: String?,
        direction: String,
        capturedAtEpochMillis: Long,
        sampleCount: Int,
        embedding: FloatArray,
    ): SelfRegistrationResult {
        val body = JSONObject().apply {
            put("schema_version", 1)
            put("device_id", configuration.deviceId)
            put("app_version", BuildConfig.VERSION_NAME)
            put("full_name", fullName)
            if (!phone.isNullOrBlank()) put("phone", phone.trim())
            put("direction", direction)
            put("captured_at", Instant.ofEpochMilli(capturedAtEpochMillis).toString())
            put("sample_count", sampleCount)
            put("embedding", BiometricRosterStore.encodeEmbedding(embedding))
            put("model_version", OfflineBiometricEngine.MODEL_VERSION)
            put("consent_confirmed", true)
        }.toString().toByteArray(Charsets.UTF_8)
        val response = post("submit_self_registration", body)
        val payload = response.optJSONObject("message") ?: response
        return SelfRegistrationResult(
            status = payload.optString("status"),
            employeeName = payload.optString("employee_name").takeIf(String::isNotBlank),
            registration = payload.optString("registration").takeIf(String::isNotBlank),
        )
    }

    private fun post(method: String, body: ByteArray): JSONObject {
        val connection = URL(
            "${configuration.baseUrl}/api/method/face_attendance.api.v1.$method",
        ).openConnection() as HttpURLConnection
        return try {
            connection.requestMethod = "POST"
            connection.connectTimeout = CONNECT_TIMEOUT_MS
            connection.readTimeout = READ_TIMEOUT_MS
            connection.doOutput = true
            connection.setRequestProperty("Accept", "application/json")
            connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            connection.setRequestProperty(
                "Authorization",
                "token ${configuration.apiKey}:${configuration.apiSecret}",
            )
            connection.setRequestProperty("X-Device-Signature", keyManager.sign(body))
            connection.outputStream.use { it.write(body) }

            if (connection.responseCode !in 200..299) {
                throw ApiException(
                    connection.responseCode,
                    connection.errorStream?.bufferedReader()?.readText(),
                    parseRetryAfter(connection.getHeaderField("Retry-After")),
                )
            }
            JSONObject(connection.inputStream.bufferedReader().readText())
        } finally {
            connection.disconnect()
        }
    }

    private fun eventJson(event: AttendanceEventEntity) = JSONObject().apply {
        put("event_id", event.eventId)
        put("device_sequence", event.deviceSequence)
        put("person_id", event.personId)
        put("device_id", event.deviceId)
        put("branch_id", event.branchId)
        put("gate_id", event.gateId)
        put("assignment_version", event.assignmentVersion)
        put("event_type", event.direction)
        put("captured_at", Instant.ofEpochMilli(event.capturedAtEpochMillis).toString())
        put("captured_at_elapsed_ms", event.capturedAtElapsedMillis)
        put("boot_id", event.bootId)
        put("timezone_offset_minutes", event.timezoneOffsetMinutes)
        put("timestamp_confidence", event.timestampConfidence)
        put("match_score", event.matchScore)
        put("liveness_score", event.livenessScore)
        put("model_version", event.modelVersion)
        put("template_version", event.templateVersion)
        put("roster_version", event.rosterVersion)
        event.runnerUpScore?.let { put("runner_up_score", it) }
        event.margin?.let { put("margin", it) }
        val flash = FlashEvidence(
            captureMode = event.captureMode,
            captureGroupId = event.captureGroupId,
            groupSize = event.groupSize,
            trackAgeMs = event.trackAgeMs,
            framesUsed = event.framesUsed,
            escalated = event.escalated,
            directionSource = event.directionSource,
            shadowDecision = event.shadowDecision,
        )
        flashFieldMap(flash).forEach { (key, value) -> put(key, value) }
    }

    private fun parseAcknowledgements(root: JSONObject): List<EventAcknowledgement> {
        val payload = root.optJSONObject("message") ?: root
        val results = payload.getJSONArray("results")
        return List(results.length()) { index ->
            val item = results.getJSONObject(index)
            EventAcknowledgement(
                eventId = item.getString("event_id"),
                status = item.getString("status"),
                reason = item.optString("reason").takeIf(String::isNotBlank),
            )
        }
    }

    private fun parseServerState(root: JSONObject): ServerState {
        val payload = root.optJSONObject("message") ?: root
        val recognition = payload.optJSONObject("recognition_config")
        return ServerState(
            serverTimeEpochMillis = payload.getLong("server_time_epoch_millis"),
            authorizationExpiresAtEpochMillis = payload.getLong("authorization_expires_at_epoch_millis"),
            branchId = payload.optString("branch_id").takeIf(String::isNotBlank),
            gateId = payload.optString("gate_id").takeIf(String::isNotBlank),
            directionMode = payload.optString("direction_mode").takeIf(String::isNotBlank),
            assignmentVersion = payload.optString("assignment_version").takeIf(String::isNotBlank),
            recognitionThreshold = recognition?.optDoubleOrNull("threshold"),
            recognitionMargin = recognition?.optDoubleOrNull("margin"),
            recognitionLivenessThreshold = recognition?.optDoubleOrNull("liveness_threshold"),
            flashModeEnabled = if (payload.has("flash_mode_enabled")) payload.optBoolean("flash_mode_enabled") else null,
            flashMode = payload.optString("flash_mode").takeIf(String::isNotBlank),
            flashConfigJson = payload.optJSONObject("flash_config")?.toString(),
        )
    }

    private fun JSONObject.optDoubleOrNull(key: String): Double? {
        if (!has(key) || isNull(key)) return null
        return runCatching { getDouble(key) }.getOrNull()
    }

    companion object {
        const val MAX_BATCH_SIZE = 100
        private const val CONNECT_TIMEOUT_MS = 15_000
        private const val READ_TIMEOUT_MS = 30_000

        /** Parse Retry-After as delta-seconds; HTTP dates are converted to a positive delay. */
        fun parseRetryAfter(
            value: String?,
            nowEpochSeconds: Long = System.currentTimeMillis() / 1000,
        ): Long? {
            val trimmed = value?.trim().orEmpty()
            if (trimmed.isEmpty()) return null
            trimmed.toLongOrNull()?.let { seconds ->
                return if (seconds > 0) minOf(seconds, MAXIMUM_RETRY_AFTER_SECONDS) else null
            }
            return runCatching {
                val date = java.time.format.DateTimeFormatter.RFC_1123_DATE_TIME.parse(trimmed)
                val epoch = java.time.ZonedDateTime.from(date).toEpochSecond()
                val delay = epoch - nowEpochSeconds
                if (delay > 0) minOf(delay, MAXIMUM_RETRY_AFTER_SECONDS) else null
            }.getOrNull()
        }

        private const val MAXIMUM_RETRY_AFTER_SECONDS = 24L * 60 * 60
    }
}

class ApiException(
    val statusCode: Int,
    responseBody: String?,
    val retryAfterSeconds: Long? = null,
) : RuntimeException(
    "Attendance API returned HTTP $statusCode: ${responseBody.orEmpty().take(300)}",
)
