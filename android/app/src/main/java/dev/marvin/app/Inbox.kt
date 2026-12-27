package dev.marvin.app

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.database.sqlite.SQLiteDatabase
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

internal const val OPEN_REPLIES = "dev.marvin.app.REPLIES"
internal val periods = listOf(7, 14, 30, 90, 180, 365)
internal data class InboxState(val scope: String = "", val enabled: Boolean = false, val days: Int = 30,
                               val unread: Int = 0, val change: Long = 0)
internal data class Letter(val id: String, val title: String, val source: String, val at: Long, val read: Boolean)
internal class InboxError(val code: String) : Exception()

// All database access runs off the main thread. The active binding is authenticated by each poll.
internal object Inbox {
    val state = MutableStateFlow(InboxState())
    private var database: SQLiteDatabase? = null
    private var nextSweep = 0L
    private var bound = false
    private fun db(context: Context): SQLiteDatabase = database ?: SQLiteDatabase.openOrCreateDatabase(
        File(context.noBackupFilesDir, "replies.db"), null).also {
        it.rawQuery("PRAGMA secure_delete=ON", null).use { row -> check(row.moveToFirst() && row.getInt(0) == 1) }
        it.execSQL("CREATE TABLE IF NOT EXISTS owner (scope TEXT PRIMARY KEY, enabled INTEGER, days INTEGER)")
        it.execSQL("CREATE TABLE IF NOT EXISTS letters (id TEXT PRIMARY KEY, at INTEGER, title TEXT, source TEXT," +
            " seen INTEGER, body TEXT, hashes TEXT)")
        it.execSQL("CREATE INDEX IF NOT EXISTS received ON letters(at)")
        database = it
    }

    private fun SQLiteDatabase.update(block: () -> Unit) {
        beginTransaction()
        try {
            block()
            setTransactionSuccessful()
        } finally { endTransaction() }
    }

    private fun refresh(context: Context) {
        val db = db(context)
        val current = db.rawQuery("SELECT scope,enabled,days FROM owner", null).use {
            if (it.moveToFirst()) InboxState(it.getString(0), it.getInt(1) != 0, it.getInt(2)) else InboxState()
        }
        val now = System.currentTimeMillis()
        db.delete("letters", "at <= ?", arrayOf((now - current.days * 86400000L).toString()))
        val count = db.rawQuery("SELECT count(*) FROM letters WHERE seen=0", null).use {
            it.moveToFirst()
            it.getInt(0)
        }
        nextSweep = now + 60000
        state.value = current.copy(unread = count, change = state.value.change + 1)
        Widgets.changed(context)
        if (!current.enabled || count == 0) context.getSystemService(NotificationManager::class.java).cancel(3)
    }

    fun scope(device: String, owner: JSONObject) =
        device + "/" + owner.getString("profile_id") + "/" + owner.getString("assignment")

    @Synchronized fun bind(context: Context, key: String) {
        if (bound && key == state.value.scope) {
            val time = System.currentTimeMillis()
            if (time >= nextSweep || time + 60000 < nextSweep) refresh(context)
            return
        }
        val db = db(context)
        bound = false
        val old = db.rawQuery("SELECT scope FROM owner", null).use { if (it.moveToFirst()) it.getString(0) else "" }
        if (old != key) {
            state.value = InboxState()
            db.update {
                db.delete("letters", null, null)
                db.delete("owner", null, null)
                if (key.isNotEmpty()) db.execSQL("INSERT INTO owner VALUES (?,0,30)", arrayOf(key))
            }
        }
        refresh(context)
        bound = true
    }

    @Synchronized fun configure(context: Context, scope: String, enabled: Boolean? = null, days: Int? = null) {
        if (scope.isEmpty() || scope != state.value.scope) return
        val db = db(context)
        if (enabled != null) db.execSQL("UPDATE owner SET enabled=?", arrayOf(if (enabled) 1 else 0))
        if (days in periods) db.execSQL("UPDATE owner SET days=?", arrayOf(days))
        refresh(context)
    }

    @Synchronized fun list(context: Context, scope: String, limit: Int): List<Letter> {
        if (scope.isEmpty() || state.value.scope != scope) return emptyList()
        return db(context).rawQuery("SELECT id,title,source,at,seen FROM letters ORDER BY at DESC,rowid DESC LIMIT ?",
            arrayOf(limit.toString())).use { rows ->
            buildList {
                while (rows.moveToNext()) add(Letter(rows.getString(0), rows.getString(1), rows.getString(2),
                    rows.getLong(3), rows.getInt(4) != 0))
            }
        }
    }

    @Synchronized fun read(context: Context, scope: String, id: String): JSONObject? {
        if (scope.isEmpty() || state.value.scope != scope) return null
        return db(context).rawQuery("SELECT body FROM letters WHERE id=?", arrayOf(id)).use {
            if (it.moveToFirst()) JSONObject(it.getString(0)) else null
        }
    }

    @Synchronized fun displayed(context: Context, scope: String, id: String, body: JSONObject) {
        if (scope != state.value.scope || scope.isEmpty()) return
        val db = db(context)
        val changed = db.compileStatement("UPDATE letters SET seen=1 WHERE id=? AND body=? AND seen=0").use {
            it.bindString(1, id)
            it.bindString(2, body.toString())
            it.executeUpdateDelete()
        }
        if (changed > 0) refresh(context)
    }

    @SuppressLint("MissingPermission")
    private fun notifyNew(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel("replies", "Ответы", NotificationManager.IMPORTANCE_DEFAULT))
        val intent = Intent(context, Home::class.java).setAction(OPEN_REPLIES)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val open = PendingIntent.getActivity(context, 3, intent, PendingIntent.FLAG_IMMUTABLE)
        manager.notify(3, Notification.Builder(context, "replies").setSmallIcon(android.R.drawable.ic_dialog_email)
            .setContentTitle("Новый ответ").setContentIntent(open).setAutoCancel(true).build())
    }

    @Synchronized fun handle(context: Context, device: String, call: JSONObject): JSONObject {
        val owner = call.optJSONObject("inbox") ?: throw InboxError("permission_denied")
        val key = scope(device, owner)
        val args = call.getJSONObject("arguments")
        if (key != state.value.scope || !state.value.enabled || !context.prefs().getBoolean("enabled", false) ||
            device != context.prefs().getString("device", null) || owner.getString("profile_id") != args.getString("profile_id"))
            throw InboxError("permission_denied")
        val id = args.getString("message_id")
        val name = call.getString("name")
        val db = db(context)
        val now = System.currentTimeMillis()
        if (now >= nextSweep || now + 60000 < nextSweep) refresh(context)
        var seen = false
        var hashes = JSONArray()
        var body: JSONObject? = null
        db.rawQuery("SELECT seen,body,hashes FROM letters WHERE id=?", arrayOf(id)).use {
            if (it.moveToFirst()) {
                seen = it.getInt(0) != 0
                body = JSONObject(it.getString(1))
                hashes = JSONArray(it.getString(2))
            }
        }
        val stream = name == "marvin_update_message"
        if (stream || name == "marvin_show_message") {
            val digest = call.getString("payload_digest")
            val revision = if (stream) args.getInt("revision") else 1
            if (revision <= hashes.length()) {
                if (hashes.getString(revision - 1) != digest) throw InboxError("conflict")
            } else {
                if (revision != hashes.length() + 1) throw InboxError("conflict")
                val fresh = body == null
                val next = if (stream) advance(body, args.getJSONObject("update"), revision, now) else args
                if (next.optJSONObject("rich_response")?.let { it.toString().toByteArray().size > 16384 } == true)
                    throw InboxError("invalid_argument")
                hashes.put(digest)
                if (fresh) db.execSQL("INSERT INTO letters VALUES (?,?,?,?,0,?,?)", arrayOf(id, now,
                    next.getString("title"), next.getString("source"), next.toString(), hashes.toString()))
                else db.execSQL("UPDATE letters SET seen=0,body=?,hashes=? WHERE id=?",
                    arrayOf(next.toString(), hashes.toString(), id))
                body = next
                seen = false
                refresh(context)
                if (fresh) runCatching { notifyNew(context) }
            }
        }
        val stored = body ?: throw InboxError("source_unavailable")
        val receipt = obj("message_id" to id, "status" to "accepted",
            "delivery" to if (seen) "displayed" else "stored")
        if (stream || name == "marvin_get_stream_status") {
            if (!stored.has("stream")) throw InboxError("source_unavailable")
            receipt.put("revision", hashes.length()).put("stream_state", streamState(stored, now))
        }
        return receipt
    }
}

internal fun streamState(body: JSONObject, now: Long): String {
    val value = body.optString("stream")
    return if (value == "open" && body.optLong("deadline") <= now) "timeout" else value
}

internal fun advance(previous: JSONObject?, update: JSONObject, revision: Int, now: Long): JSONObject {
    val op = update.getString("op")
    if (op == "create") {
        if (previous != null || revision != 1) throw InboxError("conflict")
        return obj("title" to update.getString("title"), "source" to update.getString("source"),
            "rich_response" to update.getJSONObject("response"), "stream" to "open", "deadline" to now + 120000)
    }
    if (previous == null || streamState(previous, now) != "open") throw InboxError("conflict")
    val blocks = previous.getJSONObject("rich_response").getJSONArray("blocks")
    when (op) {
        "append" -> {
            val more = update.getJSONArray("blocks")
            if (blocks.length() + more.length() > 32) throw InboxError("invalid_argument")
            for (i in 0 until more.length()) blocks.put(more.getJSONObject(i))
        }
        "replace" -> {
            val index = update.getInt("index")
            if (index !in 0 until blocks.length()) throw InboxError("invalid_argument")
            blocks.put(index, update.getJSONObject("block"))
        }
        "finish", "cancel", "error" -> previous.put("detail", update.optString("detail"))
            .put("stream", when (op) { "finish" -> "complete"; "cancel" -> "cancelled"; else -> "error" })
        else -> throw InboxError("invalid_argument")
    }
    if (revision == 256 && previous.optString("stream") == "open") throw InboxError("invalid_argument")
    return previous.put("deadline", now + 120000)
}
