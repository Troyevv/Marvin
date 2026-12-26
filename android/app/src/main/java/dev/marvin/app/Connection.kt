package dev.marvin.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.Looper
import kotlinx.coroutines.flow.MutableStateFlow
import java.util.concurrent.Executors

internal data class ReaderState(val supported: Boolean = false, val profile: String? = null,
                                val revision: String? = null, val edition: org.json.JSONObject? = null)

internal data class Live(val status: String, val peers: List<Peer> = emptyList(), val online: Boolean = false,
                         val files: Transfers? = null, val serverMetrics: org.json.JSONObject? = null,
                         val briefing: ReaderState = ReaderState(), val inboxKey: String = "",
                         val inboxSupported: Boolean = false)
internal val live = MutableStateFlow(Live("Связь остановлена"))

internal fun Context.resumeLink() {
    if (!prefs().getBoolean("enabled", false) || !prefs().contains("device")) return
    try {
        startForegroundService(Intent(this, Connection::class.java))
    } catch (_: IllegalStateException) {
        live.value = Live("Откройте Marvin, чтобы восстановить связь")
    } catch (_: SecurityException) {
        live.value = Live("Android ограничил запуск службы")
    }
}

class Boot : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED)
            context.resumeLink()
    }
}

class Connection : Service() {
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private var last = ""
    private fun active() = !worker.isShutdown && prefs().getBoolean("enabled", false)
    override fun onBind(intent: Intent?) = null
    override fun onStartCommand(intent: Intent?, flags: Int, id: Int) = START_STICKY

    override fun onCreate() {
        super.onCreate()
        if (!active()) {
            stopSelf()
            return
        }
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel("home", "Связь с сервером", NotificationManager.IMPORTANCE_LOW))
        manager.createNotificationChannel(NotificationChannel("files", "Входящие файлы", NotificationManager.IMPORTANCE_HIGH))
        last = "Подключаемся…"
        live.value = Live(last)
        manager.cancel(5)
        manager.cancel(6)
        manager.cancel(7)
        startForeground(1, notice(last), ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        main.post(object : Runnable {
            override fun run() {
                if (!active()) return
                Updates.check(applicationContext)
                main.postDelayed(this, 6 * 60 * 60 * 1000L)
            }
        })
        worker.execute {
            var delay = 1L
            while (active()) {
                try {
                    val channel = Channel(this)
                    var transfers: Transfers? = null
                    try {
                        channel.run(::active) { peers, files, offer, serverMetrics, briefing, inbox, supported ->
                            delay = 1L
                            if (files) {
                                if (transfers == null || transfers?.closed == true) transfers = Transfers(this, channel)
                                transfers?.poll(offer)
                            } else {
                                transfers?.close()
                                transfers = null
                            }
                            publish(Live("Сервер на связи", peers, true, transfers, serverMetrics, briefing, inbox, supported))
                        }
                    } finally {
                        Controls.bind(this, "")
                        HomeAlerts.bind(this, "")
                        transfers?.close()
                    }
                } catch (_: Refused) {
                    getSystemService(NotificationManager::class.java).cancel(3)
                    main.post {
                        if (active()) {
                            prefs().edit().putBoolean("enabled", false).apply()
                            live.value = Live("Сервер отклонил доступ. Проверьте привязку у владельца.")
                            stopSelf()
                        }
                    }
                    break
                } catch (_: Exception) {
                    if (!active()) break
                    publish(Live("Нет связи · повтор через $delay с"))
                    try {
                        Thread.sleep(delay * 1000)
                    } catch (_: InterruptedException) {
                        break
                    }
                    delay = (delay * 2).coerceAtMost(60)
                }
            }
        }
    }

    private fun publish(state: Live) {
        main.post {
            if (!active()) return@post
            live.value = state
            if (state.status != last) {
                last = state.status
                getSystemService(NotificationManager::class.java).notify(1, notice(last))
            }
        }
    }

    private fun notice(text: String): Notification {
        val open = PendingIntent.getActivity(this, 0, Intent(this, Home::class.java), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, "home").setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("Marvin").setContentText(text).setContentIntent(open)
            .setOnlyAlertOnce(true).setOngoing(true).build()
    }

    override fun onDestroy() {
        HomeAlerts.bind(this, "")
        Controls.bind(this, "")
        live.value.files?.close()
        worker.shutdownNow()
        main.removeCallbacksAndMessages(null)
        if (live.value.online || prefs().getBoolean("enabled", false)) live.value = Live("Связь остановлена")
        super.onDestroy()
    }
}
