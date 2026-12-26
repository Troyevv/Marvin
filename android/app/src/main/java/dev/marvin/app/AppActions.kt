package dev.marvin.app

import android.app.SearchManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.MediaStore
import android.provider.Settings
import androidx.core.net.toUri
import org.json.JSONArray
import org.json.JSONObject
import java.net.URI

internal val appActions = linkedMapOf("search" to "Поиск", "web_search" to "Поиск в интернете",
    "map_search" to "Поиск на карте", "play_from_search" to "Найти и воспроизвести")
internal val navigationActions = linkedMapOf("back" to "Назад", "home" to "Домой",
    "scroll_down" to "Прокрутить вниз", "scroll_up" to "Прокрутить вверх")
internal val settingsSections = mapOf(
    "wifi" to ("Wi-Fi" to Settings.ACTION_WIFI_SETTINGS),
    "bluetooth" to ("Bluetooth" to Settings.ACTION_BLUETOOTH_SETTINGS),
    "display" to ("Экран" to Settings.ACTION_DISPLAY_SETTINGS),
    "sound" to ("Звук" to Settings.ACTION_SOUND_SETTINGS),
    "storage" to ("Память" to Settings.ACTION_INTERNAL_STORAGE_SETTINGS),
    "battery" to ("Батарея" to Intent.ACTION_POWER_USAGE_SUMMARY),
    "date" to ("Дата и время" to Settings.ACTION_DATE_SETTINGS)
)

internal fun validQuery(value: String, max: Int): Boolean = value.isNotBlank() && value.length <= max &&
    value.none { it.isISOControl() || it.category in setOf(CharCategory.FORMAT, CharCategory.LINE_SEPARATOR,
        CharCategory.PARAGRAPH_SEPARATOR) }

internal fun safeLink(value: String): Boolean {
    if (!validQuery(value, 1024) || !value.startsWith("https://")) return false
    val link = runCatching { URI(value) }.getOrNull() ?: return false
    val host = link.host ?: return false
    return link.rawAuthority == host && host.contains('.') && host.last().isLetter() &&
        !Regex("%(0a|0d|00)", RegexOption.IGNORE_CASE).containsMatchIn(value)
}

// Only these Android actions and fields can be constructed. Never parse caller-supplied intents.
internal fun appIntent(action: String, text: String): Intent = when (action) {
    "search" -> Intent(Intent.ACTION_SEARCH).putExtra(SearchManager.QUERY, text)
    "search_action" -> Intent("com.google.android.gms.actions.SEARCH_ACTION").putExtra(SearchManager.QUERY, text)
    "web_search" -> Intent(Intent.ACTION_WEB_SEARCH).putExtra(SearchManager.QUERY, text)
    "play_from_search" -> Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH)
        .putExtra(MediaStore.EXTRA_MEDIA_FOCUS, "").putExtra(SearchManager.QUERY, text)
    "map_search" -> Intent(Intent.ACTION_VIEW, ("geo:0,0?q=" + Uri.encode(text)).toUri())
    "https" -> {
        require(safeLink(text))
        Intent(Intent.ACTION_VIEW, text.toUri()).addCategory(Intent.CATEGORY_BROWSABLE)
    }
    else -> Intent(settingsSections.getValue(action).second)
}

private fun Context.handler(pkg: String, action: String, text: String): ComponentName? {
    val settings = action in settingsSections
    val intent = appIntent(action, text)
    if (!settings) intent.setPackage(pkg)
    val flags = PackageManager.MATCH_DEFAULT_ONLY or if (settings) PackageManager.MATCH_SYSTEM_ONLY else 0
    val info = packageManager.resolveActivity(intent, flags)?.activityInfo ?: return null
    if (!info.enabled || !info.exported || !info.applicationInfo.enabled || info.packageName == "android" ||
        (!settings && info.packageName != pkg) ||
        (info.permission != null && checkSelfPermission(info.permission) != PackageManager.PERMISSION_GRANTED)) return null
    return ComponentName(info.packageName, info.name)
}

internal fun Context.launcher(pkg: String): ControlPlan {
    val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER).setPackage(pkg)
    val pm = packageManager
    val match = pm.queryIntentActivities(intent, 0).firstOrNull {
        it.activityInfo.packageName == pkg && it.activityInfo.exported && it.activityInfo.enabled &&
            it.activityInfo.applicationInfo.enabled
    } ?: throw AppRequestError("source_unavailable")
    val title = match.loadLabel(pm).toString().filterNot { it.isISOControl() || it.category == CharCategory.FORMAT }
        .take(80).dropLastWhile(Char::isHighSurrogate)
    return ControlPlan("", LAUNCH, pkg, title, match.activityInfo.name, pm.getPackageInfo(pkg, 0).lastUpdateTime)
}

private fun Context.route(pkg: String, action: String, value: String): Pair<String, ComponentName>? {
    val direct = handler(pkg, action, value)
    if (direct != null) return action to direct
    if (action == "search") return handler(pkg, "search_action", value)?.let { "search_action" to it }
    return null
}

internal fun Context.appOptions(pkg: String, url: String, state: ControlState): JSONObject {
    val app = launcher(pkg)
    val chosen = state.permits(app)
    val navigation = chosen && AppNavigation.live != null && canNavigate(pkg)
    val granted = state.actions.intersect(appControls).filter { chosen && (it != NAVIGATE || navigation) }
    return obj("package_name" to pkg, "selected" to chosen,
        "actions" to JSONArray(appActions.keys.filter { route(pkg, it, "test") != null }),
        "navigation" to JSONArray(if (navigation) navigationActions.keys.toList() else emptyList<String>()),
        "session_actions" to JSONArray(granted))
        .apply { if (url.isNotEmpty()) put("handles_url", handler(pkg, "https", url) != null) }
}

internal fun Context.appPlan(id: String, tool: String, pkg: String, text: String, action: String): ControlPlan {
    fun missing(): Nothing = throw AppRequestError("source_unavailable")
    if (tool == SETTINGS) {
        val handler = handler("", action, "") ?: missing()
        return ControlPlan(id, tool, "", "Настройки · " + settingsSections.getValue(action).first,
            handler.flattenToString(), packageManager.getPackageInfo(handler.packageName, 0).lastUpdateTime, action = action)
    }
    val app = launcher(pkg).copy(id = id, tool = tool, label = text, action = action, inputDigest = text.toByteArray().digest().hex())
    if (tool == LAUNCH) return app.copy(title = "Открыть " + app.title)
    if (tool == NAVIGATE) {
        if (!Controls.state.value.permits(app) || !canNavigate(pkg)) throw AppRequestError("permission_denied")
        val window = AppNavigation.live?.windowId(pkg) ?: missing()
        return app.copy(title = navigationActions.getValue(action) + " · " + app.title, window = window)
    }
    val (resolved, component) = route(pkg, action, text) ?: missing()
    val title = if (tool == OPEN_URL) "Открыть ссылку" else appActions.getValue(action.removeSuffix("_action"))
    return app.copy(title = title + " · " + app.title, component = component.flattenToString(), action = resolved)
}

internal fun ControlPlan.intentForApp(): Intent {
    if (tool == LAUNCH) return Intent.makeMainActivity(ComponentName(target, component)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    val handler = requireNotNull(ComponentName.unflattenFromString(component))
    require(tool == SETTINGS || handler.packageName == target)
    return appIntent(action, label).setComponent(handler).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
}
