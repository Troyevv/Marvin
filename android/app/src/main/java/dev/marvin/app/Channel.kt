package dev.marvin.app

import android.app.ActivityManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.Build
import android.os.StatFs
import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

internal data class Peer(val name: String, val owner: String, val online: Boolean, val self: Boolean,
                         val id: String, val files: Boolean)

internal class Channel(private val context: Context) {
    private val prefs = context.prefs()
    private fun field(key: String) = requireNotNull(prefs.getString(key, null))
    private val target = Target(field("host"), field("server"), field("pin"))
    private val device = field("device")
    private val instance = id()
    private val secret = Keys.linkKey(device)
    private var sequence = 0
    private var fileSequence = 0
    @Volatile private var session = ""
    private var revision = ""
    private val known = JSONObject()
    private val names = linkedMapOf(
        "marvin_get_status" to "Read Android device connection status",
        "marvin_get_capabilities" to "Read enabled Android tools",
        "android_get_device_info" to "Read model, manufacturer, Android version and device type",
        "android_get_battery" to "Read battery level, charging state and temperature in Celsius",
        "android_get_system_load" to "Read available and total RAM in bytes, CPU and thermal availability",
        "android_get_storage" to "Read data partition capacity and available space in bytes",
        "android_get_network" to "Read active network type and internet validation status"
    )
    private val tools = JSONArray(names.map { (name, description) ->
        obj("name" to name, "description" to description, "grant" to "read", "read" to true,
            "schema" to obj("type" to "object", "properties" to JSONObject(), "additionalProperties" to false))
    })

    private fun proof(bytes: ByteArray, request: ByteArray = byteArrayOf()) = Mac.getInstance("HmacSHA256").run {
        init(SecretKeySpec(secret, "HmacSHA256"))
        update("marvin-link-v1\u0000".toByteArray())
        update(request.digest())
        doFinal(bytes).hex()
    }

    private fun exchange(action: String, result: JSONObject? = null): JSONObject {
        val frame = obj("action" to action, "version" to 2, "server" to target.server, "device" to device,
            "instance" to instance, "sequence" to (if (action == "files") ++fileSequence else sequence), "nonce" to id())
        if (session.isNotEmpty()) frame.put("session", session)
        if (action == "check") frame.put("tools", tools).put("revision", revision)
        if (action == "poll") frame.put("revision", revision).put("known_catalogues", known)
        if (result != null) frame.put("result", result)
        val raw = frame.toString().toByteArray()
        val (body, mac) = target.post("link", raw, mapOf("X-Marvin-Proof" to Keys.sign(device, raw),
            "X-Marvin-Link" to proof(raw)))
        require(mac != null && MessageDigest.isEqual(proof(body, raw).toByteArray(), mac.toByteArray()))
        val reply = JSONObject(String(body, Charsets.UTF_8))
        require(reply.getString("server") == target.server && reply.getString("device") == device)
        if (action == "open") session = reply.getString("session")
        require(session.isNotEmpty() && reply.getString("session") == session)
        if (action != "files") sequence++
        return reply
    }

    private fun read(name: String): JSONObject = when (name) {
        "marvin_get_status" -> obj("status" to "ok", "device_id" to device, "platform" to "android")
        "marvin_get_capabilities" -> obj("tools" to JSONArray(names.keys))
        "android_get_device_info" -> obj("model" to Build.MODEL, "manufacturer" to Build.MANUFACTURER,
            "os" to Build.VERSION.RELEASE, "sdk" to Build.VERSION.SDK_INT, "kind" to field("kind"))
        "android_get_battery" -> {
            val state = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            val scale = state?.getIntExtra(BatteryManager.EXTRA_SCALE, 0) ?: 0
            val level = state?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
            val temp = state?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, Int.MIN_VALUE) ?: Int.MIN_VALUE
            obj("percent" to if (scale > 0 && level in 0..scale) 100.0 * level / scale else JSONObject.NULL,
                "charging" to context.getSystemService(BatteryManager::class.java).isCharging,
                "temperature_c" to if (temp == Int.MIN_VALUE) JSONObject.NULL else temp / 10.0,
                "unavailable_reason" to "null means not reported by Android")
        }
        "android_get_storage" -> StatFs(context.filesDir.path).run {
            obj("capacity_bytes" to totalBytes, "available_bytes" to availableBytes, "used_bytes" to totalBytes-freeBytes)
        }
        "android_get_system_load" -> {
            val info = ActivityManager.MemoryInfo()
            context.getSystemService(ActivityManager::class.java).getMemoryInfo(info)
            obj("memory_bytes" to info.totalMem, "available_bytes" to info.availMem, "low_memory" to info.lowMemory,
                "cpu_percent" to JSONObject.NULL, "cpu_temperature_c" to JSONObject.NULL,
                "unavailable_reason" to "No system-wide CPU metrics available to this Android app")
        }
        "android_get_network" -> {
            val manager = context.getSystemService(ConnectivityManager::class.java)
            val net = manager.getNetworkCapabilities(manager.activeNetwork)
            obj("connected" to (net != null),
                "wifi" to (net?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true),
                "cellular" to (net?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true),
                "vpn" to (net?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true),
                "validated" to (net?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true))
        }
        else -> error("unsupported tool")
    }

    private fun respond(call: JSONObject, probe: Boolean = false): JSONObject {
        val result = obj("request_id" to call.getString("request_id"))
        val name = call.getString("name")
        if (call.getString("device_id") != device || call.getString("revision") != revision ||
            call.getJSONObject("arguments").length() != 0 || !names.containsKey(name) ||
            !prefs.getBoolean("enabled", false) || probe && name != "marvin_get_status") {
            return result.put("error", "permission_denied")
        }
        val value = read(name).put("observed_at", System.currentTimeMillis())
        if (probe) return result.put("ok", value.getString("status") == "ok")
        val content = JSONArray().put(obj("type" to "text", "text" to value.toString()))
        return result.put("reply", obj("content" to content, "structuredContent" to value, "isError" to false))
    }

    fun file(data: JSONObject): JSONObject {
        check(prefs.getBoolean("enabled", false) && field("device") == device)
        return exchange("files", data).getJSONObject("transfer")
    }

    fun run(active: () -> Boolean, update: (List<Peer>, Boolean, JSONObject?) -> Unit) {
        val hello = exchange("open")
        check(hello.getBoolean("addressed"))
        val files = hello.optInt("file_transfer") == 1
        revision = canonical(JSONArray().put(session).put(tools)).toByteArray().digest().hex()
        val probe = exchange("check").getJSONObject("call")
        check(exchange("reply", respond(probe, true)).getBoolean("verified"))
        while (active()) {
            val reply = exchange("poll", if (files) obj("file_transfer" to 1) else null)
            if (!active()) break
            val call = reply.optJSONObject("call")
            if (call != null) {
                exchange("reply", respond(call))
                continue
            }
            val rows = reply.getJSONArray("devices")
            val owners = reply.getJSONObject("profiles")
            known.keys().asSequence().toList().forEach { known.remove(it) }
            val peers = (0 until rows.length()).map {
                val row = rows.getJSONObject(it)
                val peer = row.getString("device_id")
                if (row.has("catalogue_revision")) known.put(peer, row.getString("catalogue_revision"))
                val owner = if (row.optBoolean("shared")) "Общее" else owners.optString(row.optString("profile_id"), "Без профиля")
                Peer(row.getString("label"), owner, row.getBoolean("online"), peer == device, peer, row.optBoolean("files"))
            }
            update(peers, files, reply.optJSONObject("incoming_file"))
        }
        exchange("close")
    }
}
