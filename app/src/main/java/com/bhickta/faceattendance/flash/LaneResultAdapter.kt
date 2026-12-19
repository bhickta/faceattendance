package com.bhickta.faceattendance.flash

import android.view.LayoutInflater
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import com.bhickta.faceattendance.R
import com.bhickta.faceattendance.attendance.AttendanceDirection

/** Binds the last six lane outcomes newest-first into the lane result container. */
class LaneResultAdapter(
    private val container: LinearLayout,
    private val formatDirection: (AttendanceDirection) -> String,
    private val formatRepeat: (String) -> String,
) {
    fun submit(rows: List<LaneResultRow>) {
        container.removeAllViews()
        val inflater = LayoutInflater.from(container.context)
        rows.take(FlashLaneController.MAXIMUM_RESULT_ROWS).forEach { row ->
            val view = inflater.inflate(R.layout.item_lane_result, container, false)
            view.findViewById<TextView>(R.id.laneResultName).text = row.displayName
            val meta = if (row.repeat) {
                formatRepeat(row.timeLabel)
            } else {
                "${formatDirection(row.direction)} · ${row.timeLabel}"
            }
            view.findViewById<TextView>(R.id.laneResultMeta).text = meta
            container.addView(view)
        }
    }

    fun clear() {
        container.removeAllViews()
    }

    @Suppress("unused")
    private fun LayoutParamsMatch() = ViewGroup.LayoutParams.MATCH_PARENT
}
