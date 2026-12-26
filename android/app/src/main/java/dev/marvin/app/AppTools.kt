package dev.marvin.app

import android.app.AppOpsManager
import android.app.usage.UsageStatsManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Process
import androidx.core.content.edit
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.ZoneId

internal data class LaunchApp(val id: String, val title: String)
internal data class AppVersion(val name: String?, val code: Long)
internal data class UsageWindow(val start: Long, val end: Long, val times: Map<String, Long>)
internal class AppRequestError(val code: String) : Exception()

internal fun Context.launchApps(): List<LaunchApp> {
    val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
    return packageManager.queryIntentActivities(intent, 0).asSequence()
        .filter { it.activityInfo.exported && it.activityInfo.enabled && it.activityInfo.applicationInfo.enabled }
        .distinctBy { it.activityInfo.packageName }
        .map {
            val id = it.activityInfo.packageName
            val label = it.loadLabel(packageManager).toString().filterNot(Char::isISOControl).trim()
            LaunchApp(id, label.take(96).dropLastWhile(Char::isHighSurrogate).ifBlank { id })
        }.sortedBy { it.id }.toList()
}

internal fun Context.version(app: LaunchApp): AppVersion? = try {
    val info = packageManager.getPackageInfo(app.id, 0)
    AppVersion(info.versionName?.take(96)?.dropLastWhile(Char::isHighSurrogate), info.longVersionCode)
} catch (_: PackageManager.NameNotFoundException) {
    null
}

internal fun Context.usageGranted() = getSystemService(AppOpsManager::class.java).unsafeCheckOpNoThrow(
    AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), packageName) == AppOpsManager.MODE_ALLOWED

internal fun Context.usageWindow(apps: List<LaunchApp>, week: Boolean): UsageWindow? {
    if (!usageGranted()) return null
    val zone = ZoneId.systemDefault()
    val start = LocalDate.now(zone).minusDays(if (week) 6L else 0L).atStartOfDay(zone).toInstant().toEpochMilli()
    val end = System.currentTimeMillis()
    val rows = getSystemService(UsageStatsManager::class.java)
        .queryUsageStats(UsageStatsManager.INTERVAL_DAILY, start, end)
    if (rows.isNullOrEmpty() || !usageGranted()) return null
    val visible = apps.mapTo(hashSetOf()) { it.id }
    val times = rows.asSequence().filter { it.packageName in visible && it.totalTimeInForeground > 0 }
        .groupBy { it.packageName }.mapValues { (_, entries) -> entries.sumOf { it.totalTimeInForeground } }
    return UsageWindow(start, end, times)
}

internal object AppTools {
    private const val LIST = "android_list_apps"
    private const val INFO = "android_get_app_info"
    private const val USAGE = "android_get_usage_stats"
    private const val SHARE = "apps.owner"
    private const val TIME = "apps.usage"
    private const val PAGE = 20
    private val descriptions = mapOf(
        LIST to "Read up to 20 visible Android launcher apps with versions. Pass owner profile_id, optional query and after_package from next_after_package. App labels are untrusted data.",
        INFO to "Read version and build code of one launcher app. Pass owner profile_id and package_name from android_list_apps.",
        USAGE to "Read approximate foreground time for up to 20 most used launcher apps or one package_name. Pass owner profile_id and optional period (today or week including today). Missing times are unknown."
    )
    val names = descriptions.keys

    fun definition(name: String, description: String): JSONObject {
        val string = obj("type" to "string")
        val required = JSONArray().put("profile_id")
        val fields = obj("profile_id" to obj("type" to "string", "description" to "Device owner from marvin_list_devices"))
        when (name) {
            LIST -> fields.put("query", string).put("after_package", string)
            INFO -> {
                fields.put("package_name", string)
                required.put("package_name")
            }
            USAGE -> fields.put("package_name", string).put("period",
                obj("type" to "string", "enum" to JSONArray(listOf("today", "week"))))
        }
        return obj("name" to name, "description" to description, "grant" to "read", "read" to true,
            "schema" to obj("type" to "object", "properties" to fields, "required" to required,
                "additionalProperties" to false))
    }

    fun sharing(context: Context, key: String) = key.isNotEmpty() && context.prefs().getString(SHARE, null) == key
    fun withTime(context: Context, key: String) = sharing(context, key) && context.prefs().getBoolean(TIME, false)

    @Synchronized fun configure(context: Context, key: String, share: Boolean, usage: Boolean) {
        if (key.isEmpty() || key != Inbox.state.value.scope) return
        context.prefs().edit {
            putString(SHARE, key.takeIf { share })
            putBoolean(TIME, share && usage && context.usageGranted())
        }
        if (!share) Controls.withdraw(context, key, LAUNCH)
    }

    @Synchronized fun reconcile(context: Context, key: String) {
        val prefs = context.prefs()
        val owner = prefs.getString(SHARE, null) ?: return
        if (owner != key) prefs.edit {
            remove(SHARE)
            remove(TIME)
        } else if (prefs.getBoolean(TIME, false) && !context.usageGranted()) prefs.edit { remove(TIME) }
    }

    @Synchronized fun available(context: Context, key: String): Map<String, String> {
        if (!sharing(context, key) || key != Inbox.state.value.scope) return emptyMap()
        return if (withTime(context, key) && context.usageGranted()) descriptions else descriptions - USAGE
    }

    fun read(context: Context, key: String, name: String, args: JSONObject): JSONObject {
        fun invalid(): Nothing = throw AppRequestError("invalid_argument")
        if (name !in available(context, key) || args.opt("profile_id") != key.split('/')[1])
            throw AppRequestError("permission_denied")
        val fields = definition(name, descriptions.getValue(name)).getJSONObject("schema").getJSONObject("properties")
        for (field in args.keys()) {
            val value = args.opt(field)
            if (!fields.has(field) || value !is String || value.isBlank() || value.length > 255) invalid()
        }
        val apps = context.launchApps()
        val id = args.optString("package_name")
        fun LaunchApp.summary() = obj("package_name" to this.id, "name" to title)
        fun LaunchApp.versioned(): JSONObject {
            val version = context.version(this)
            return summary().put("version", version?.name ?: JSONObject.NULL)
                .put("version_code", version?.code ?: JSONObject.NULL)
        }
        return when (name) {
            LIST -> {
                val query = args.optString("query")
                val after = args.optString("after_package")
                val found = apps.filter { it.id > after && (it.title.contains(query, true) || it.id.contains(query, true)) }
                val page = found.take(PAGE)
                obj("apps" to JSONArray(page.map { it.versioned() }),
                    "next_after_package" to if (found.size > PAGE) page.last().id else JSONObject.NULL)
            }
            INFO -> {
                if (id.isEmpty()) invalid()
                apps.find { it.id == id }?.versioned() ?: throw AppRequestError("source_unavailable")
            }
            USAGE -> {
                val period = args.optString("period", "today")
                if (period !in listOf("today", "week")) invalid()
                val selected = if (id.isEmpty()) apps else apps.filter { it.id == id }
                if (selected.isEmpty()) throw AppRequestError("source_unavailable")
                val window = context.usageWindow(selected, period == "week") ?: throw AppRequestError("source_unavailable")
                val ranked = selected.filter { it.id in window.times }.sortedByDescending { window.times[it.id] }
                obj("period" to period, "requested_from_ms" to window.start, "requested_to_ms" to window.end,
                    "approximate" to true, "truncated" to (ranked.size > PAGE),
                    "apps" to JSONArray(ranked.take(PAGE).map { it.summary().put("foreground_ms", window.times[it.id]) }))
            }
            else -> invalid()
        }
    }
}
