package dev.marvin.app

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.Ringtone
import android.media.RingtoneManager
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import kotlinx.coroutines.flow.MutableStateFlow

internal class StopFinder : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        intent.getStringExtra("ring")?.let { Finder.stop(context, it) }
    }
}

internal object Finder {
    private const val NOTICE = 7
    private val handler = Handler(Looper.getMainLooper())
    private var tone: Ringtone? = null
    val current = MutableStateFlow<String?>(null)
    private var deadline = 0L

    @Synchronized fun stop(context: Context, id: String? = null) {
        if (id != null && id != current.value) return
        val playing = tone
        tone = null
        current.value = null
        deadline = 0
        handler.removeCallbacksAndMessages(null)
        runCatching { playing?.stop() }
        context.getSystemService(NotificationManager::class.java).cancel(NOTICE)
    }

    @Synchronized fun checkTime(context: Context) {
        if (tone != null && SystemClock.elapsedRealtime() >= deadline) stop(context)
    }

    @Synchronized fun ring(context: Context, id: String, valid: () -> Boolean): ControlResult {
        if (tone != null) return ControlResult("failed", "already_ringing")
        val audio = context.getSystemService(AudioManager::class.java)
        if (audio.getStreamVolume(AudioManager.STREAM_ALARM) == 0) return ControlResult("failed", "alarm_muted")
        val app = context.applicationContext
        val sound = RingtoneManager.getRingtone(app, RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM))
            ?: return ControlResult("failed", "sound_unavailable")
        sound.audioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build()
        sound.isLooping = true
        if (!valid()) return ControlResult("cancelled", "access_ended")
        tone = sound
        current.value = id
        deadline = SystemClock.elapsedRealtime() + 30000L
        return try {
            handler.postDelayed({ stop(app, id) }, 30000L)
            sound.play()
            if (!sound.isPlaying) {
                stop(app)
                ControlResult("failed", "playback_unavailable")
            } else {
                runCatching { notice(app, id) }
                ControlResult("succeeded", "playback_started")
            }
        } catch (_: Exception) {
            stop(app)
            ControlResult("failed", "playback_unavailable")
        }
    }

    @SuppressLint("MissingPermission")
    private fun notice(context: Context, id: String) {
        val manager = context.getSystemService(NotificationManager::class.java)
        if (!manager.areNotificationsEnabled()) return
        manager.createNotificationChannel(NotificationChannel("finder", "Поиск устройства", NotificationManager.IMPORTANCE_LOW))
        val stop = PendingIntent.getBroadcast(context, NOTICE, Intent(context, StopFinder::class.java)
            .putExtra("ring", id), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_CANCEL_CURRENT)
        manager.notify(NOTICE, Notification.Builder(context, "finder")
            .setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle("Поиск устройства")
            .setContentText("Нажмите, чтобы выключить сигнал").setOngoing(true)
            .setContentIntent(stop).setTimeoutAfter(30000L).build())
    }
}
