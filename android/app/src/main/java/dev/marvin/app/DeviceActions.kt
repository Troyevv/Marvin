package dev.marvin.app

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.provider.AlarmClock
import android.provider.Settings
import kotlin.math.roundToInt

internal fun Context.canSetBrightness() = Settings.System.canWrite(this)

internal fun Context.setBrightness(target: String, valid: () -> Boolean): ControlResult {
    if (!canSetBrightness()) return ControlResult("failed", "write_settings_required")
    val mode = Settings.System.SCREEN_BRIGHTNESS_MODE
    val level = Settings.System.SCREEN_BRIGHTNESS
    val automatic = Settings.System.SCREEN_BRIGHTNESS_MODE_AUTOMATIC
    val manual = Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL
    val resolver = contentResolver
    val previous = Settings.System.getInt(resolver, mode)
    val desired = if (target == "auto") automatic else manual
    if (!valid()) return ControlResult("cancelled", "access_ended")
    if (previous != desired && !Settings.System.putInt(resolver, mode, desired))
        return ControlResult("failed", "mode_denied")
    if (desired == automatic) return if (Settings.System.getInt(resolver, mode) == automatic)
        ControlResult("succeeded", "automatic") else ControlResult("needs_review", "mode_unconfirmed")

    val requested = (target.toInt() * 255.0 / 100).roundToInt().coerceIn(1, 255)
    val written = try {
        valid() && Settings.System.putInt(resolver, level, requested)
    } catch (_: SecurityException) { false }
    if (!written) {
        if (previous != manual && Settings.System.getInt(resolver, mode) == manual &&
            !Settings.System.putInt(resolver, mode, previous)) return ControlResult("needs_review", "restore_mode")
        return ControlResult("failed", "brightness_denied")
    }
    val actual = Settings.System.getInt(resolver, level)
    val percent = (100.0 * actual / 255).roundToInt()
    return if (Settings.System.getInt(resolver, mode) == manual && actual == requested)
        ControlResult("succeeded", "manual", percent)
    else ControlResult("needs_review", "brightness_unconfirmed", percent)
}

private fun clockAction(tool: String) = if (tool == ALARM) AlarmClock.ACTION_SET_ALARM else AlarmClock.ACTION_SET_TIMER

internal fun Context.clockHandler(tool: String): ComponentName? =
    Intent(clockAction(tool)).resolveActivity(packageManager)

internal fun Context.clockPlan(id: String, tool: String, target: String, label: String): ControlPlan {
    val clock = clockHandler(tool) ?: throw AppRequestError("source_unavailable")
    val title = if (tool == ALARM) "Будильник · $target" else "Таймер · " + timerDuration(target.toInt())
    return ControlPlan(id, tool, target, title, clock.flattenToString(),
        packageManager.getPackageInfo(clock.packageName, 0).lastUpdateTime, label)
}

internal fun ControlPlan.clockIntent(): Intent {
    require(tool == ALARM || tool == TIMER)
    return Intent(clockAction(tool)).apply {
        val handler = requireNotNull(ComponentName.unflattenFromString(this@clockIntent.component))
        if (handler.packageName != "android") setComponent(handler)
        if (tool == ALARM) {
            putExtra(AlarmClock.EXTRA_HOUR, target.substringBefore(':').toInt())
            putExtra(AlarmClock.EXTRA_MINUTES, target.substringAfter(':').toInt())
        } else putExtra(AlarmClock.EXTRA_LENGTH, target.toInt())
        if (label.isNotEmpty()) putExtra(AlarmClock.EXTRA_MESSAGE, label)
        putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }
}
