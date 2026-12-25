package dev.marvin.app

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.util.Base64
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject
import java.security.MessageDigest
import java.util.concurrent.Executors

private const val BLOCK = 512 * 1024
private const val MAX_BYTES = 1024L * 1024 * 1024

internal data class Document(val name: String, val size: Long, val uri: Uri? = null,
                             val sender: String = "", val id: String = "")
internal data class TransferState(val incoming: Document? = null, val selected: Document? = null,
                                  val busy: Boolean = false, val message: String = "", val percent: Int = 0)

/** One file worker per connected session. Never carry consent into the next connection. */
internal class Transfers(private val context: Context, private val channel: Channel) {
    val state = MutableStateFlow(TransferState())
    private val worker = Executors.newSingleThreadExecutor()
    val closed get() = worker.isShutdown
    private val resolver = context.contentResolver
    private val manager = context.getSystemService(NotificationManager::class.java)
    @Volatile private var cancelled = false
    private var handled = ""
    private var ticket = ""

    @Synchronized fun poll(json: JSONObject?) {
        if (worker.isShutdown || state.value.busy) return
        val offer = json?.let {
            Document(it.getString("name"), it.getLong("size"), sender =
                listOfNotNull(it.getString("label"), it.optString("owner").takeIf { name -> name.isNotEmpty() })
                    .joinToString(" · "), id = it.getString("id"))
        }?.takeUnless { it.id == handled }
        if (state.value.incoming == offer) return
        state.value = TransferState(incoming = offer)
        if (offer == null) {
            manager.cancel(2)
        } else if (manager.areNotificationsEnabled()) {
            val open = PendingIntent.getActivity(context, 0,
                Intent(context, Home::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE)
            manager.notify(2, Notification.Builder(context, "files")
                .setSmallIcon(android.R.drawable.stat_sys_download)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .setContentTitle("Принять файл от " + offer.sender + "?")
                .setContentText(offer.name).setContentIntent(open).setAutoCancel(true).build())
        }
    }

    @Synchronized fun close() {
        if (worker.isShutdown) return
        cancelled = true
        worker.shutdownNow()
        manager.cancel(2)
    }

    @Synchronized fun cancel() {
        if (state.value.busy) cancelled = true
        else if (state.value.incoming == null) state.value = TransferState()
    }

    private fun progress(text: String, offset: Long = 0, size: Long = 0) {
        state.value = TransferState(busy = true, message = text,
            percent = if (size > 0) (offset * 100 / size).toInt() else 0)
    }

    @Synchronized private fun start(text: String, id: String = "", action: () -> TransferState) {
        if (state.value.busy || worker.isShutdown || id != (state.value.incoming?.id ?: "")) return
        cancelled = false
        if (id.isNotEmpty()) {
            handled = id
            manager.cancel(2)
        }
        progress(text)
        worker.execute {
            ticket = id
            val result = try {
                action()
            } catch (_: Exception) {
                TransferState(message = if (cancelled) "Передача отменена" else
                    "Передача не завершена. Проверьте связь и свободное место.")
            } finally {
                if (ticket.isNotEmpty() && !worker.isShutdown) {
                    runCatching { channel.file(obj("op" to "cancel", "id" to ticket)) }
                }
            }
            state.value = result
        }
    }

    private fun request(operation: String, vararg fields: Pair<String, Any>): JSONObject {
        val body = obj("op" to operation, "id" to ticket, *fields)
        while (!cancelled) {
            val result = channel.file(body)
            check(!result.has("error") && (!cancelled || operation == "offer"))
            if (!result.optBoolean("retry")) return result
        }
        error("cancelled")
    }

    fun select(uri: Uri) = start("Проверяем файл…") {
        require(uri.scheme == "content")
        val doc = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use {
            if (it.moveToFirst() && !it.isNull(0) && !it.isNull(1)) Document(it.getString(0), it.getLong(1), uri)
            else null
        }
        when {
            cancelled -> TransferState()
            doc == null || doc.size < 0 -> TransferState(message = "Размер неизвестен. Сначала скачайте файл на устройство.")
            doc.size > MAX_BYTES -> TransferState(message = "Выберите файл размером до 1 ГиБ")
            else -> TransferState(selected = doc)
        }
    }

    fun send(file: Document, peer: Peer) = start("Ожидаем приёма · " + peer.name) {
        val offer = request("offer", "name" to file.name, "size" to file.size, "target" to peer.id)
        ticket = offer.getString("id")
        if (runCatching { request("wait").getString("state") }.getOrNull() != "sending")
            return@start TransferState(message = if (cancelled) "Передача отменена" else "Получатель не принял файл")
        val digest = MessageDigest.getInstance("SHA-256")
        var offset = 0L
        val buffer = ByteArray(BLOCK)
        requireNotNull(resolver.openInputStream(requireNotNull(file.uri))).use { source ->
            while (!cancelled) {
                val n = source.read(buffer)
                if (n < 0) break
                require(n > 0 && offset + n <= file.size)
                digest.update(buffer, 0, n)
                request("put", "offset" to offset, "data" to Base64.encodeToString(buffer, 0, n, Base64.NO_WRAP))
                offset += n
                progress("Отправляем · " + file.name, offset, file.size)
            }
        }
        check(offset == file.size)
        request("finish", "offset" to offset, "digest" to digest.digest().hex())
        check(request("wait").getString("state") == "saved")
        ticket = ""
        TransferState(message = "Файл доставлен · " + peer.name)
    }

    fun answer(file: Document, accept: Boolean) = start("Отвечаем…", file.id) {
        if (!accept) return@start TransferState()
        require(file.size in 0..MAX_BYTES && '/' !in file.name && '\\' !in file.name)
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, file.name)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = requireNotNull(resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values))
        var saved = false
        try {
            val digest = MessageDigest.getInstance("SHA-256")
            var offset = 0L
            requireNotNull(resolver.openOutputStream(uri)).use { output ->
                request("accept")
                while (offset < file.size) {
                    val block = Base64.decode(request("get", "offset" to offset).getString("data"), Base64.NO_WRAP)
                    check(block.size in 1..BLOCK && offset + block.size <= file.size)
                    output.write(block)
                    digest.update(block)
                    offset += block.size
                    progress("Получаем · " + file.name, offset, file.size)
                }
            }
            val hash = digest.digest().hex()
            check(request("get", "offset" to offset).getString("digest") == hash)
            values.clear()
            values.put(MediaStore.Downloads.IS_PENDING, 0)
            check(!cancelled && resolver.update(uri, values, null, null) == 1)
            saved = true
            ticket = ""
            val ack = runCatching { channel.file(obj("op" to "saved", "id" to file.id, "digest" to hash))
                .getString("state") }.getOrNull()
            TransferState(message = "Сохранено в «Загрузки»" + if (ack == "saved") "" else " · Нет подтверждения связи")
        } finally {
            if (!saved) resolver.delete(uri, null, null)
        }
    }
}
