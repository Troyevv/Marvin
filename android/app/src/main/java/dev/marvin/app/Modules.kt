package dev.marvin.app

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.os.Binder
import android.os.IBinder
import android.util.JsonReader
import android.util.JsonToken
import dev.marvin.module.IReader
import dev.marvin.module.IResult
import org.json.JSONObject
import java.io.StringReader
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit

internal const val SYSTEM = "modules.system"
internal const val FILES = "modules.files"
private const val ACTION = "dev.marvin.module.READ_V1"
private val identifier = Regex("[a-z][a-z0-9_]{0,31}")

internal data class Extension(
    val component: ComponentName, val uid: Int, val title: String, val id: String,
    val tools: List<String>, val signer: String, val version: Long, val installed: Long
) {
    val key get() = "extension." + component.flattenToString()
    val identity get() = listOf(uid, signer, version, installed, id, tools).joinToString("|")
    fun enabled(prefs: SharedPreferences) = prefs.getString(key, null) == identity
    fun fullName(tool: String) = "android_ext_" + id + "_" + tool
}

// Only the declared intent is visible. Do not bind to a service to discover it.
@Suppress("DEPRECATION")
internal fun Context.extensions(): List<Extension> {
    val pm = packageManager
    val candidates = pm.queryIntentServices(Intent(ACTION).addFlags(Intent.FLAG_INCLUDE_STOPPED_PACKAGES), PackageManager.GET_META_DATA)
    return candidates.mapNotNull { item ->
        runCatching {
            val service = item.serviceInfo
            require(service.exported && service.permission == "$packageName.permission.READ_MODULE")
            val meta = service.metaData
            val title = requireNotNull(meta.getString("marvin.title"))
            require(title.matches(Regex("[\\p{L}\\p{N}][\\p{L}\\p{N} .-]{0,39}")))
            val id = requireNotNull(meta.getString("marvin.id"))
            require(id.matches(Regex("[a-z][a-z0-9]{0,19}")))
            val tools = requireNotNull(meta.getString("marvin.tools")).split(",")
            require(tools.size in 1..8 && tools.distinct() == tools && tools.all(identifier::matches))
            val info = pm.getPackageInfo(service.packageName, PackageManager.GET_SIGNING_CERTIFICATES)
            val cert = requireNotNull(info.signingInfo).apkContentsSigners.single().toByteArray()
            Extension(ComponentName(service.packageName, service.name), service.applicationInfo.uid,
                title, id, tools, cert.digest().hex(), info.longVersionCode, info.lastUpdateTime)
        }.getOrNull()
    }.distinctBy { it.component }.sortedBy { it.component.flattenToString() }
}

internal fun Context.activeExtensions(): List<Extension> {
    val prefs = prefs()
    if (prefs.all.keys.none { it.startsWith("extension.") }) return emptyList()
    return extensions().filter { it.enabled(prefs) }.groupBy { it.id }.values
        .mapNotNull { it.singleOrNull() }.take(32)
}

// Reject nested documents, duplicate fields and metadata fabricated by a provider.
private fun decode(text: String): JSONObject = JsonReader(StringReader(text)).use { input ->
    val value = JSONObject()
    input.beginObject()
    while (input.hasNext()) {
        val key = input.nextName()
        require(identifier.matches(key) && key != "observed_at" && !value.has(key) && value.length() < 64)
        when (input.peek()) {
            JsonToken.BOOLEAN -> value.put(key, input.nextBoolean())
            JsonToken.NUMBER -> value.put(key, input.nextDouble().also { require(it.isFinite()) })
            JsonToken.STRING -> value.put(key, input.nextString().also { require(it.length <= 512) })
            else -> error("unsupported field")
        }
    }
    input.endObject()
    require(input.peek() == JsonToken.END_DOCUMENT && value.length() > 0)
    value
}

// Off the UI thread, one explicit binding per read. No keys, URI or device identifiers.
internal fun Context.readExtension(module: Extension, name: String): JSONObject {
    val tool = module.tools.single { module.fullName(it) == name }
    val answer = CompletableFuture<String>()
    val callback = object : IResult.Stub() {
        override fun complete(json: String?) {
            if (Binder.getCallingUid() == module.uid && json != null && json.length <= 8192) {
                answer.complete(json)
            } else answer.cancel(false)
        }
    }
    val connection = object : ServiceConnection {
        override fun onServiceConnected(component: ComponentName, binder: IBinder) {
            if (component == module.component) answerBinder.complete(binder)
            else answerBinder.cancel(false)
        }
        val answerBinder = CompletableFuture<IBinder>()
        private fun lost() {
            answerBinder.cancel(false)
            answer.cancel(false)
        }
        override fun onServiceDisconnected(name: ComponentName) = lost()
        override fun onBindingDied(name: ComponentName) = lost()
        override fun onNullBinding(name: ComponentName) = lost()
    }
    check(bindService(Intent(ACTION).setComponent(module.component).addFlags(Intent.FLAG_INCLUDE_STOPPED_PACKAGES), connection, Context.BIND_AUTO_CREATE))
    try {
        val binder = connection.answerBinder.get(1500, TimeUnit.MILLISECONDS)
        check(module in activeExtensions())
        IReader.Stub.asInterface(binder).read(tool, callback)
        return decode(answer.get(1500, TimeUnit.MILLISECONDS))
    } finally {
        unbindService(connection)
    }
}
