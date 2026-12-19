package com.bhickta.faceattendance.storage

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase

@Database(
    entities = [AttendanceEventEntity::class, DeviceStateEntity::class],
    version = 2,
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

        fun get(context: Context): AttendanceDatabase = instance ?: synchronized(this) {
            instance ?: Room.databaseBuilder(
                context.applicationContext,
                AttendanceDatabase::class.java,
                "face-attendance.db",
            )
                .addMigrations(MIGRATION_1_2)
                .build()
                .also { instance = it }
        }
    }
}
