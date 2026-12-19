package com.bhickta.faceattendance.storage

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase

@Database(
    entities = [AttendanceEventEntity::class, DeviceStateEntity::class],
    version = 4,
    exportSchema = true,
)
abstract class AttendanceDatabase : RoomDatabase() {
    abstract fun attendanceEventDao(): AttendanceEventDao

    companion object {
        @Volatile
        private var instance: AttendanceDatabase? = null

        val MIGRATION_1_2 = object : Migration(1, 2) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE attendance_events ADD COLUMN runnerUpScore REAL")
                db.execSQL("ALTER TABLE attendance_events ADD COLUMN margin REAL")
            }
        }

        val MIGRATION_2_3 = object : Migration(2, 3) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE attendance_events ADD COLUMN captureMode TEXT")
                db.execSQL("ALTER TABLE attendance_events ADD COLUMN captureGroupId TEXT")
                db.execSQL("ALTER TABLE attendance_events ADD COLUMN groupSize INTEGER")
                db.execSQL("ALTER TABLE attendance_events ADD COLUMN trackAgeMs INTEGER")
                db.execSQL("ALTER TABLE attendance_events ADD COLUMN framesUsed INTEGER")
                db.execSQL("ALTER TABLE attendance_events ADD COLUMN escalated INTEGER")
                db.execSQL("ALTER TABLE attendance_events ADD COLUMN directionSource TEXT")
            }
        }

        val MIGRATION_3_4 = object : Migration(3, 4) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE attendance_events ADD COLUMN shadowDecision TEXT")
            }
        }

        fun get(context: Context): AttendanceDatabase = instance ?: synchronized(this) {
            instance ?: Room.databaseBuilder(
                context.applicationContext,
                AttendanceDatabase::class.java,
                "face-attendance.db",
            )
                .addMigrations(MIGRATION_1_2, MIGRATION_2_3, MIGRATION_3_4)
                .build()
                .also { instance = it }
        }
    }
}
