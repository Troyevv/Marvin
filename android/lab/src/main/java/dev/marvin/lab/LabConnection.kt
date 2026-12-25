package dev.marvin.lab

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.Looper
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** Bounded loopback experiment with a user-visible connection to the test computer. */
class LabConnection : Service() {
    private val worker = Executors.newSingleThreadScheduledExecutor()
    private val main = Handler(Looper.getMainLooper())
    private var last = ""

    override fun onBind(intent: Intent?) = null

    override fun onCreate() {
        super.onCreate()
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel("lab", "Связь со стендом", NotificationManager.IMPORTANCE_LOW))
        startForeground(1, notice("Подключаемся…"), ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        main.postDelayed({ stopSelf() }, 180000)
        worker.scheduleWithFixedDelay({
            val text = try {
                LabPeer.resume()
                "Стенд на связи"
            } catch (_: Exception) {
                "Связь прервана. Повторяем подключение…"
            }
            main.post {
                if (!worker.isShutdown && last != text) {
                    manager.notify(1, notice(text))
                    last = text
                }
            }
        }, 0, 4, TimeUnit.SECONDS)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, id: Int) = START_NOT_STICKY

    private fun notice(text: String): Notification {
        val open = PendingIntent.getActivity(this, 0, Intent(this, LabActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, "lab")
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("Marvin Lab")
            .setContentText(text)
            .setContentIntent(open)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .build()
    }

    override fun onDestroy() {
        worker.shutdownNow()
        main.removeCallbacksAndMessages(null)
        super.onDestroy()
    }
}
