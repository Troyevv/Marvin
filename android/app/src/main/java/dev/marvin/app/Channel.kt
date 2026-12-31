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
                         val id: String, val files: Boolean, val kind: String, val toolCount: Int?,
                         val metrics: JSONObject? = null, val tasks: PcTasks? = null, val shared: Boolean = false)

internal class Channel(private val context: Context) {
    private val prefs = context.prefs()
    private fun field(key: String) = requireNotNull(prefs.getString(key, null))
    private val target = Target(field("host"), field("server"), field("pin"))
    private val device = field("device")
    private val instance = id()
    private val routeKey = "funnel.$device"
    @Volatile private var funnel: String? = null
    val away get() = funnel != null
    var portal: PortalAccess? = null
        private set
    private val secret = Keys.linkKey(device)
    private var sequence = 0
    private var fileSequence = 0
    @Volatile private var session = ""
    private var revision = ""
    private var briefing = ReaderState()
    private val refreshRequest = java.util.concurrent.atomic.AtomicReference<Triple<String, Long, String>?>()
    private var supportsTasks = false
    private var approvals = false
    private var agent = false
    private var measurements = false
    private var generation = 0L
    private var minute = -1L
    private var sent = -1L
    private var metrics = JSONObject()
    private val known = JSONObject()
    private val core = linkedMapOf(
        "marvin_get_status" to "Read Android device connection status",
        "marvin_get_capabilities" to "Read enabled Android tools"
    )
    private val system = linkedMapOf(
        "android_get_device_info" to "Read model, manufacturer, Android version and device type",
        "android_get_battery" to "Read battery level, charging state and temperature in Celsius",
        "android_get_system_load" to "Read available and total RAM in bytes, CPU and thermal availability",
        "android_get_storage" to "Read data partition capacity and available space in bytes",
        "android_get_network" to "Read active network type and internet validation status"
    )
    private var supportsInbox = false
    private var binding = ""
    private val inbox = mapOf(
        "marvin_show_message" to "Send a private Android reply. Supply profile_id, unique message_id, source, title and content_markdown or rich_response v1. Identical retries return the receipt.",
        "marvin_get_message_status" to "Check stored or displayed delivery for profile_id and message_id. Does not read the text.",
        "marvin_update_message" to "Stream a private Android reply for profile_id and message_id. Start at revision 1 with create, then append or replace and finish. Timeout 120s.",
        "marvin_get_stream_status" to "Read the current Android delivery, revision and stream state for profile_id and message_id."
    )
    private var names = core
    private var modules = emptyList<Extension>()
    private var tools = JSONArray()

    private fun catalogue(): Boolean {
        val active = context.activeExtensions()
        val next = LinkedHashMap(core)
        if (prefs.getBoolean(SYSTEM, true)) next.putAll(system)
        if (supportsInbox && binding.isNotEmpty() && Inbox.state.value.enabled && binding == Inbox.state.value.scope)
            next.putAll(inbox)
        next.putAll(AppTools.available(context, binding))
        next.putAll(Controls.available(context, binding))
        for (module in active) for (tool in module.tools) {
            next[module.fullName(tool)] = "Read " + tool.replace('_', ' ') + " from Android extension " +
                module.id + " (" + module.identity.toByteArray().digest().hex().take(16) + ")"
        }
        if (revision.isNotEmpty() && names == next && modules == active) return false
        modules = active
        names = next
        tools = JSONArray(names.map { (name, description) ->
            val message = name in inbox
            if (name in Controls.names) return@map Controls.definition(name)
            if (name in AppTools.names) return@map AppTools.definition(name, description)
            val inputs = JSONObject()
            if (message) {
                for (field in listOf("profile_id", "message_id")) inputs.put(field, obj("type" to "string"))
                if (name == "marvin_show_message") {
                    for (field in listOf("title", "source", "content_markdown")) inputs.put(field, obj("type" to "string"))
                    inputs.put("rich_response", obj("type" to "object"))
                }
                if (name == "marvin_update_message")
                    inputs.put("revision", obj("type" to "integer")).put("update", obj("type" to "object"))
            }
            obj("name" to name, "description" to description, "grant" to if (message) "message" else "read",
                "read" to (!message || name.startsWith("marvin_get_")),
                "schema" to obj("type" to "object", "properties" to inputs, "additionalProperties" to false))
        })
        revision = canonical(JSONArray().put(session).put(tools)).toByteArray().digest().hex()
        return true
    }

    private fun proof(bytes: ByteArray, request: ByteArray = byteArrayOf()) = Mac.getInstance("HmacSHA256").run {
        init(SecretKeySpec(secret, "HmacSHA256"))
        update("marvin-link-v1\u0000".toByteArray())
        update(request.digest())
        doFinal(bytes).hex()
    }

    private fun watchesTasks() = HomeAlerts.readsJobs(binding) || Widgets.readsTasks || watchingPet

    private fun exchange(action: String, result: JSONObject? = null, changed: Boolean = false,
                         quickLocal: Boolean = false): JSONObject {
        val frame = obj("action" to action, "version" to 2, "server" to target.server, "device" to device,
            "instance" to instance, "sequence" to (if (action == "files") ++fileSequence else sequence), "nonce" to id())
        if (session.isNotEmpty()) frame.put("session", session)
        if (action == "check" || changed) frame.put("tools", tools).put("revision", revision)
        if (action == "poll") frame.put("revision", revision).put("known_catalogues", known)
        if (action == "poll" && supportsTasks && (taskScreenOpen || watchesTasks())) frame.put("task_reader", true)
        val login = if (action == "poll") portal?.pending?.get() else null
        if (login != null) frame.put("portal_request", login.id)
        if (action == "poll" && approvals) PhoneAccess.attach(context, frame)
        if (action == "poll" && agent) AgentChat.attach(frame)
        if (action == "poll" && briefing.supported) {
            frame.put("briefing_reader", true)
            briefing.revision?.let { frame.put("known_briefing", it) }
            briefing.findingsRevision?.let { frame.put("known_findings", it) }
            refreshRequest.get()?.takeIf { it.first == briefing.profile && it.second == generation }?.let {
                frame.put("briefing_profile", it.first).put("briefing_refresh", it.third)
            }
        }
        if (action == "poll" && measurements) {
            frame.put("measurement_generation", generation)
            if (minute != sent && prefs.getBoolean(SYSTEM, true)) {
                val sample = runCatching { sample() }.getOrNull()
                if (sample != null && prefs.getBoolean(SYSTEM, true) && prefs.getBoolean("enabled", false)) {
                    frame.put("measurement", sample)
                    sent = minute
                }
            }
            if (!prefs.getBoolean(SYSTEM, true)) {
                frame.remove("measurement")
                frame.put("withdraw_measurements", true)
                sent = -1
            }
        }
        if (result != null) frame.put("result", result)
        val raw = frame.toString().toByteArray()
        val (body, mac) = target.post("link", raw, mapOf("X-Marvin-Proof" to Keys.sign(device, raw),
            "X-Marvin-Link" to proof(raw), "X-Marvin-Device" to device), funnel, quickLocal)
        require(mac != null && MessageDigest.isEqual(proof(body, raw).toByteArray(), mac.toByteArray()))
        val reply = JSONObject(String(body, Charsets.UTF_8))
        require(reply.getString("server") == target.server && reply.getString("device") == device)
        if (action == "open") session = reply.getString("session")
        require(session.isNotEmpty() && reply.getString("session") == session)
        if (login != null) portal?.receive(login, reply.optJSONObject("portal_ticket"))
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

    private fun sample(): JSONObject {
        val result = obj("observed" to System.currentTimeMillis() / 1000.0)
        val power = read("android_get_battery")
        if (!power.isNull("percent")) result.put("battery", power.getDouble("percent"))
            .put("charging", power.getBoolean("charging"))
        val temp = power.optDouble("temperature_c")
        if (temp in -80.0..250.0) result.put("battery_c", temp)
        val ram = read("android_get_system_load")
        val total = ram.getLong("memory_bytes")
        val available = ram.getLong("available_bytes")
        if (total > 0 && available in 0..total) result.put("ram", 100.0 * (total - available) / total)
        val storage = read("android_get_storage")
        val capacity = storage.getLong("capacity_bytes")
        val used = storage.getLong("used_bytes")
        if (capacity > 0 && used in 0..capacity) result.put("disk", 100.0 * used / capacity)
        val network = read("android_get_network")
        return result.put("network", when {
            !network.getBoolean("connected") -> "offline"
            network.getBoolean("vpn") -> "vpn"
            network.getBoolean("wifi") -> "wifi"
            network.getBoolean("cellular") -> "mobile"
            else -> "other"
        })
    }

    private fun respond(call: JSONObject, probe: Boolean = false): JSONObject {
        val result = obj("request_id" to call.getString("request_id"))
        val name = call.getString("name")
        if (call.getString("device_id") != device || call.getString("revision") != revision ||
            (name !in inbox && name !in AppTools.names && name !in Controls.names && call.getJSONObject("arguments").length() != 0) || !names.containsKey(name) ||
            !prefs.getBoolean("enabled", false) || probe && name != "marvin_get_status") {
            return result.put("error", "permission_denied")
        }
        val provider = modules.singleOrNull { m -> m.tools.any { m.fullName(it) == name } }
        fun allowed() = prefs.getBoolean("enabled", false) && prefs.getString("device", null) == device &&
            (name !in system || prefs.getBoolean(SYSTEM, true)) &&
            (name !in inbox || (supportsInbox && Inbox.state.value.enabled && binding == Inbox.state.value.scope)) &&
            (name !in AppTools.names || name in AppTools.available(context, binding)) &&
            (name !in Controls.names || name in Controls.available(context, binding)) &&
            (provider == null || provider in context.activeExtensions())
        if (!allowed()) return result.put("error", "permission_denied")
        val value = try {
            if (name in inbox) Inbox.handle(context, device, call)
            else if (name in ScreenLab.descriptions) ScreenLab.handle(binding, name, call.getJSONObject("arguments"))
            else if (name in Controls.names) Controls.handle(context, binding, name, call.getJSONObject("arguments"))
            else if (name in AppTools.names) AppTools.read(context, binding, name, call.getJSONObject("arguments"))
            else if (provider == null) read(name) else context.readExtension(provider, name)
        } catch (error: AppRequestError) {
            return result.put("error", error.code)
        } catch (error: InboxError) {
            return result.put("error", error.code)
        } catch (_: Exception) {
            return result.put("error", "source_unavailable")
        }
        // Navigation out of the lab closes access. Only the matching receipt can still be returned.
        if (!allowed() && !(name in ScreenLab.descriptions && value.optString("reason") == "leaving" &&
                value.optString("tool") == name && binding == Inbox.state.value.scope &&
                "operations_get" in Controls.available(context, binding) && prefs.getBoolean("enabled", false) &&
                prefs.getString("device", null) == device)) return result.put("error", "permission_denied")
        value.put("observed_at", System.currentTimeMillis())
        if (probe) return result.put("ok", value.getString("status") == "ok")
        val jpeg = if (name == COLLECT_SHARE) value.remove("_jpeg") as? String else null
        val content = JSONArray().put(obj("type" to "text", "text" to value.toString()))
        if (jpeg != null) content.put(obj("type" to "image", "mimeType" to "image/jpeg", "data" to jpeg))
        return result.put("reply", obj("content" to content, "structuredContent" to value, "isError" to false))
    }

    fun file(data: JSONObject): JSONObject {
        check(prefs.getBoolean("enabled", false) && prefs.getBoolean(FILES, true) && field("device") == device)
        return exchange("files", data).getJSONObject("transfer")
    }

    fun run(active: () -> Boolean, verified: () -> Unit, update: (List<Peer>, Boolean, JSONObject?, JSONObject?, ReaderState, String, Boolean, ExchangeTime) -> Unit) {
        val saved = prefs.getString(routeKey, null)?.takeIf(::validFunnel)
        val network = context.getSystemService(ConnectivityManager::class.java)
        fun current() = network.getNetworkCapabilities(network.activeNetwork).linkNetwork()
        var previous = current()
        val hello = openLink(previous, saved, active) { route ->
            funnel = route
            exchange("open", quickLocal = route == null && saved != null)
        }
        check(hello.getBoolean("addressed"))
        val host = funnel ?: hello.optString("device_funnel").takeIf(::validFunnel)
        if (!away && saved != host && active() && prefs.getString("device", null) == device)
            prefs.edit().putString(routeKey, host).apply()
        val personal = !context.television
        if (personal && host != null && hello.optInt("portal") == 1) portal = PortalAccess(host)
        briefing = ReaderState(supported = personal && hello.optInt("profile_briefing") == 1)
        supportsInbox = personal && hello.optInt("profile_inbox") == 1
        agent = personal && field("kind") == "phone" && hello.optInt("agent_chat") == 1
        if (!agent) AgentChat.clear(context, detached = true)
        approvals = personal && prefs.getString("kind",null) == "phone" && hello.optInt("phone_access") == 1
        supportsTasks = personal && hello.optInt("profile_tasks") == 1
        measurements = hello.optInt("measurements") == 1
        val supportsFiles = hello.optInt("file_transfer") == 1
        catalogue()
        val probe = exchange("check").getJSONObject("call")
        check(exchange("reply", respond(probe, true)).getBoolean("verified"))
        if (active()) verified()
        while (active()) {
            val now = current()
            funnel = nextRoute(previous, now, funnel, host)
            previous = now
            val files = supportsFiles && prefs.getBoolean(FILES, true)
            val reply = exchange("poll", if (files) obj("file_transfer" to 1) else null, catalogue())
            val confirmed = ExchangeTime()
            if (!active()) break
            if (supportsInbox) {
                binding = reply.optJSONObject("inbox")?.let { Inbox.scope(device, it) }.orEmpty()
                try {
                    Inbox.bind(context, binding)
                    AppTools.reconcile(context, binding)
                } catch (_: android.database.SQLException) {
                    binding = ""
                    supportsInbox = false
                }
            }
            if (agent) AgentChat.receive(context, reply.optJSONObject("agent_chat")?.takeIf { binding.isNotEmpty() })
            HomeAlerts.bind(context, binding)
            Controls.bind(context, binding)
            val call = reply.optJSONObject("call")
            if (call?.optString("name") != "operations_cancel") Controls.execute(context, binding)
            if (call != null) {
                exchange("reply", respond(call))
                continue
            }
            if (measurements) {
                generation = reply.getLong("measurement_generation")
                minute = reply.getLong("measurement_minute")
                metrics = reply.optJSONObject("metrics") ?: metrics
            }
            val rows = reply.getJSONArray("devices")
            val owners = reply.getJSONObject("profiles")
            val mine = (0 until rows.length()).map { rows.getJSONObject(it) }
                .find { it.getString("device_id") == device }?.takeUnless { it.isNull("profile_id") }
                ?.getString("profile_id")
            if (approvals) PhoneAccess.receive(context,target.server,rows,mine,reply.optJSONObject("phone_access"))
            if (briefing.supported) {
                val info = reply.optJSONObject("briefing")
                val profile = info?.takeUnless { it.isNull("profile_id") }?.getString("profile_id")
                val revision = info?.takeUnless { it.isNull("revision") }?.getString("revision")
                val edition = if (profile == null || revision == null) null else info.optJSONObject("edition")
                    ?: briefing.edition?.takeIf { profile == briefing.profile && revision == briefing.revision }
                val dot = reply.optJSONObject("family_dot")?.takeIf { profile != null && profile == mine }
                val currentGeneration = generation
                val request = refreshRequest.get()
                if (request != null && (dot == null || request.first != profile || request.second != generation ||
                        dot.optString("received") == request.third)) refreshRequest.compareAndSet(request, null)
                val phase = if (refreshRequest.get() != null) "sending" else dot?.optString("state")
                val subscribed = dot?.optBoolean("subscribed") == true
                val findingsRevision = dot?.optString("findings_revision")?.takeIf { it.isNotBlank() }
                val findings = dot?.optJSONArray("findings") ?: briefing.findings?.takeIf {
                    findingsRevision != null && briefing.findingsRevision == findingsRevision && profile == briefing.profile
                }
                briefing = ReaderState(true, profile, if (edition == null) null else revision, edition, phase,
                    subscribed, if (profile == null || !subscribed) null else ({
                        refreshRequest.compareAndSet(null, Triple(profile, currentGeneration, id()))
                        Unit
                    }), findings, findingsRevision)
            }
            known.keys().asSequence().toList().forEach { known.remove(it) }
            val peers = (0 until rows.length()).map {
                val row = rows.getJSONObject(it)
                val peer = row.getString("device_id")
                if (row.has("catalogue_revision")) known.put(peer, row.getString("catalogue_revision"))
                val owner = if (row.optBoolean("shared")) "Общее" else owners.optString(row.optString("profile_id"), "Без профиля")
                Peer(row.getString("label"), owner, row.getBoolean("online"), peer == device, peer, row.optBoolean("files"),
                    row.optString("kind"), if (row.isNull("tools")) null else row.getInt("tools"),
                    metrics.optJSONObject(peer), if (mine != null && mine == row.optString("profile_id") &&
                        row.optString("kind") == "windows") pcTasks(row, supportsTasks, watchesTasks()) else null,
                    shared = row.optBoolean("shared"))
            }
            val visiblePeers = if (personal) peers else peers.filter { it.shared }
            if (personal) HomeAlerts.receive(context, binding, visiblePeers, metrics.optJSONObject(target.server))
            update(visiblePeers, files && prefs.getBoolean(FILES, true), reply.optJSONObject("incoming_file"),
                metrics.optJSONObject(target.server), briefing, binding, supportsInbox, confirmed)
        }
        exchange("close")
    }
}
