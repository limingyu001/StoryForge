package com.storyforge.lite.data

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.util.Log

/**
 * SQLite schema comes verbatim from android/contracts/sqlite-schema.sql (exported from PC init_db).
 * No Room metadata is added, so a PC-created DB and Android DB share the same tables and user_version.
 */
class AppDatabase(
    private val context: Context,
    paths: StoryForgePaths,
) : SQLiteOpenHelper(context, paths.dbFile.absolutePath, null, SCHEMA_VERSION) {
    init {
        setWriteAheadLoggingEnabled(true)
    }

    override fun onConfigure(db: SQLiteDatabase) {
        super.onConfigure(db)
        db.setForeignKeyConstraintsEnabled(true)
        applyPragma(db, "PRAGMA busy_timeout = 5000")
    }

    override fun onCreate(db: SQLiteDatabase) {
        val sql = context.assets.open("contracts/sqlite-schema.sql")
            .bufferedReader(Charsets.UTF_8)
            .use { it.readText() }
        val statements = sql.lineSequence()
            .filterNot { it.trimStart().startsWith("--") }
            .joinToString("\n")
            .split(';')
            .map { it.trim() }
            .filter { it.isNotEmpty() && !it.uppercase().startsWith("PRAGMA ") }
        for (statement in statements) {
            db.execSQL(statement)
        }
    }

    override fun onOpen(db: SQLiteDatabase) {
        super.onOpen(db)
        runCatching { applyPragma(db, "PRAGMA synchronous = NORMAL") }
            .onFailure { Log.w(TAG, "Unable to set synchronous=NORMAL", it) }
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        throw IllegalStateException("Unsupported Android Lite schema upgrade: $oldVersion -> $newVersion")
    }

    /**
     * PRAGMA statements can return rows; Android's execSQL rejects them as queries.
     * rawQuery executes them correctly (the cursor is simply consumed).
     */
    private fun applyPragma(db: SQLiteDatabase, sql: String) {
        db.rawQuery(sql, null).use { it.moveToFirst() }
    }

    companion object {
        const val SCHEMA_VERSION = 1
        private const val TAG = "StoryForgeDb"
    }
}
