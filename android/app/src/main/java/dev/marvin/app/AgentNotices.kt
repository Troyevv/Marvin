package dev.marvin.app

import android.annotation.SuppressLint
import android.app.Activity
import android.app.KeyguardManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import org.json.JSONObject

@Suppress("DEPRECATION")
internal fun confirmAgentAction(activity: Activity, accept: () -> Unit, failed: (String) -> Unit) {
    if (!activity.getSystemService(KeyguardManager::class.java).isDeviceSecure) {
        failed("Установите блокировку экрана для разовых разрешений.")
        return
    }
    runCatching {
        val prompt = BiometricPrompt.Builder(activity).setTitle("Разрешить действие один раз")
            .setSubtitle("Марвин · показанное поручение").setConfirmationRequired(true)
        if (Build.VERSION.SDK_INT >= 30) prompt.setAllowedAuthenticators(
            BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL)
        else prompt.setDeviceCredentialAllowed(true)
        prompt.build().authenticate(CancellationSignal(), activity.mainExecutor,
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) = accept()
                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) = failed(errString.toString())
            })
    }.onFailure { failed("Не удалось подтвердить личность. Повторите попытку.") }
}

private const val ANSWER = 4872
private const val DECISION = 4873

internal class AgentNotices {
    private var seen: Set<String>? = null
    private val shown = mutableSetOf<Pair<String, Int>>()

    fun reset(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java)
        shown.forEach { (thread, code) -> manager.cancel(thread, code) }
        shown.clear()
        seen = null
    }

    fun dismiss(context: Context, thread: String) {
        for (code in listOf(ANSWER, DECISION))
            if (shown.remove(thread to code)) context.getSystemService(NotificationManager::class.java).cancel(thread, code)
    }

    fun update(context: Context, rows: List<JSONObject>, visible: String, previous: Set<String>): Set<String> {
        val current = mutableSetOf<String>()
        val unread = previous.toMutableSet()
        val active = mutableSetOf<Pair<String, Int>>()
        for (row in rows) {
            val thread = row.getString("thread")
            val approval = row.getString("type") == "approval"
            val code = if (approval) DECISION else ANSWER
            val key = row.getString("id") + "/" + code
            current += key
            active += thread to code
            // Do not replay completed history when pairing or restarting the app.
            if (visible == thread || seen?.contains(key) ?: !approval) continue
            unread += thread
            runCatching { post(context, thread, code) }
        }
        seen = current
        for ((thread, code) in shown - active) {
            context.getSystemService(NotificationManager::class.java).cancel(thread, code)
            shown.remove(thread to code)
        }
        if (visible.isNotEmpty()) dismiss(context, visible)
        return (unread - visible).intersect(active.map { it.first }.toSet())
    }

    @SuppressLint("MissingPermission")
    private fun post(context: Context, thread: String, code: Int) {
        val manager = context.getSystemService(NotificationManager::class.java)
        if (!manager.areNotificationsEnabled()) return
        val approval = code == DECISION
        val channel = if (approval) "agent_review" else "agent_answers"
        manager.createNotificationChannel(NotificationChannel(channel,
            if (approval) "Решения для Марвина" else "Ответы Марвина",
            if (approval) NotificationManager.IMPORTANCE_HIGH else NotificationManager.IMPORTANCE_DEFAULT))
        val intent = Intent(context, Home::class.java).setAction(OPEN_AGENT + thread)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val notification = Notification.Builder(context, channel)
            .setSmallIcon(if (approval) R.drawable.ic_check_square else android.R.drawable.ic_dialog_email)
            .setContentTitle(if (approval) "Марвин ждёт решения" else "Марвин ответил")
            .setContentText(if (approval) "Проверьте действие в приложении" else "Открыть чат")
            .setVisibility(Notification.VISIBILITY_PRIVATE).setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(context, code, intent, PendingIntent.FLAG_IMMUTABLE))
        if (approval) notification.setTimeoutAfter(300000)
        manager.notify(thread, code, notification.build())
        shown += thread to code
    }
}
