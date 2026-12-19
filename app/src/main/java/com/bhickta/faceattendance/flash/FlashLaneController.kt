package com.bhickta.faceattendance.flash

import com.bhickta.faceattendance.attendance.AttendanceDirection
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** Hand-free lane state machine; legacy buttons remain the escalation path. */
class FlashLaneController(
    private val recorder: LaneRecorder,
    private val clock: LaneClock = LaneClock { System.nanoTime() / 1_000_000L },
    private val config: FlashConfig = FlashConfig.DEFAULT,
    private val rosterSize: () -> Int,
    private val authorizationValid: () -> Boolean,
    private val thermalSevere: () -> Boolean = { false },
    private val killSwitch: () -> Boolean = { false },
    private val directionMode: String = "IN",
    private val view: LaneView = LaneView {},
) {
    private val tracks = LinkedHashMap<Int, TrackState>()
    private val recordedTrackIds = HashSet<Int>()
    private val duplicateRowsShown = HashSet<Int>()
    private val resultRows = ArrayDeque<LaneResultRow>()
    private val recordMutex = Mutex()
    private var consecutiveEngineFailures = 0

    var state: LaneState = LaneState.IDLE
        private set
    var direction: AttendanceDirection = when (directionMode.uppercase()) {
        "OUT" -> AttendanceDirection.OUT
        else -> AttendanceDirection.IN
    }
        private set
    var escalationStage: EscalationStage? = null
        private set
    var message: String? = null
        private set
    var showFullName: Boolean = false
        private set

    val results: List<LaneResultRow> get() = resultRows.toList()
    val directionToggleVisible: Boolean get() = directionMode.equals("SELECT", ignoreCase = true)
    val legacyButtonsVisible: Boolean
        get() = state == LaneState.ESCALATED && escalationStage == EscalationStage.SHOW_BUTTONS

    fun setDirection(newDirection: AttendanceDirection) {
        if (directionToggleVisible) {
            direction = newDirection
            publish()
        }
    }

    fun setShowFullName(enabled: Boolean) {
        showFullName = enabled
    }

    fun legacyButtonPressed(pressed: AttendanceDirection): AttendanceDirection {
        direction = pressed
        publish()
        return pressed
    }

    suspend fun onFrameObservations(
        observations: List<FrameObservation>,
        nowMs: Long,
        engineFailure: Boolean = false,
    ) {
        if (engineFailure) {
            consecutiveEngineFailures += 1
        } else if (observations.isNotEmpty()) {
            consecutiveEngineFailures = 0
        }
        if (fallbackActive()) {
            enterDisabled()
            return
        }

        val seen = observations.map { it.trackId }.toSet()
        for (observation in observations) {
            tracks.getOrPut(observation.trackId) { TrackState(observation.trackId, config.windowSize) }
                .add(observation)
        }
        tracks.values.removeIf {
            it.trackId !in seen && it.isExpired(nowMs, config.trackExpiryMs)
        }
        if (tracks.isEmpty()) {
            state = LaneState.IDLE
            escalationStage = null
            publish()
            return
        }

        val decisions = FlashDecisionPolicy.decideAll(tracks.values.toList(), nowMs, config)
        var nextState = LaneState.TRACKING
        var nextEscalation: EscalationStage? = null
        var nextMessage: String? = null
        for ((trackId, decision) in decisions) {
            when (decision) {
                is Decision.Confirm -> {
                    if (trackId in recordedTrackIds) continue
                    when (val outcome = recordMutex.withLock { recorder.record(trackId, decision, direction) }) {
                        is LaneRecordResult.Recorded -> {
                            recordedTrackIds.add(trackId)
                            addRow(
                                LaneResultRow(
                                    personId = decision.personId,
                                    displayName = maskName(outcome.displayName, showFullName),
                                    direction = direction,
                                    timeLabel = outcome.timeLabel,
                                ),
                            )
                            nextState = LaneState.CONFIRMED
                        }
                        is LaneRecordResult.Duplicate -> {
                            if (duplicateRowsShown.add(trackId)) {
                                addRow(
                                    LaneResultRow(
                                        personId = decision.personId,
                                        displayName = maskName(
                                            outcome.displayName.ifBlank { decision.personId },
                                            showFullName,
                                        ),
                                        direction = direction,
                                        timeLabel = outcome.timeLabel,
                                        repeat = true,
                                    ),
                                )
                            }
                            nextState = LaneState.REPEAT
                        }
                        is LaneRecordResult.Failed -> {
                            tracks[trackId]?.confirmed = false
                            nextMessage = outcome.message.ifBlank { "Could not save, please press the button" }
                            nextState = LaneState.TRACKING
                        }
                    }
                }
                is Decision.Escalate -> {
                    if (nextEscalation == null || decision.stage == EscalationStage.SHOW_BUTTONS) {
                        nextEscalation = decision.stage
                    }
                    nextState = LaneState.ESCALATED
                }
                is Decision.Reject -> {
                    tracks[trackId]?.confirmed = false
                }
                Decision.Wait, Decision.Hold -> Unit
            }
        }
        escalationStage = nextEscalation
        message = nextMessage
        if (nextEscalation == null && nextState == LaneState.TRACKING) {
            // Keep tracking state unless a confirm/repeat happened this frame.
            state = LaneState.TRACKING
        } else {
            state = nextState
        }
        publish()
    }

    suspend fun refresh(nowMs: Long = clock.nowMs()) {
        onFrameObservations(emptyList(), nowMs)
    }

    private fun fallbackActive(): Boolean =
        rosterSize() <= 0 ||
            !authorizationValid() ||
            thermalSevere() ||
            killSwitch() ||
            consecutiveEngineFailures >= MAXIMUM_ENGINE_FAILURES

    private fun enterDisabled() {
        state = LaneState.DISABLED
        escalationStage = null
        message = null
        publish()
    }

    private fun addRow(row: LaneResultRow) {
        resultRows.addFirst(row)
        while (resultRows.size > MAXIMUM_RESULT_ROWS) {
            resultRows.removeLast()
        }
    }

    private fun publish() {
        view.render(
            LaneViewState(
                state = state,
                direction = direction,
                results = results,
                escalationStage = escalationStage,
                message = message,
                directionToggleVisible = directionToggleVisible,
                showFullName = showFullName,
            ),
        )
    }

    companion object {
        const val MAXIMUM_RESULT_ROWS = 6
        const val MAXIMUM_ENGINE_FAILURES = 3
    }
}
