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
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Handler
import android.os.Looper
import kotlinx.coroutines.flow.MutableStateFlow
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

internal data class ReaderState(val supported: Boolean = false, val profile: String? = null,
                                val revision: String? = null, val edition: org.json.JSONObject? = null,
                                val phase: String? = null, val subscribed: Boolean = false,
                                val refresh: (() -> Unit)? = null, val findings: org.json.JSONArray? = null,
                                val findingsRevision: String? = null)

internal data class ExchangeTime(val wall: Long = System.currentTimeMillis(),
                                 val elapsed: Long = android.os.SystemClock.elapsedRealtime())

internal data class Live(val status: String, val peers: List<Peer> = emptyList(), val online: Boolean = false,
                         val files: Transfers? = null, val serverMetrics: org.json.JSONObject? = null,
                         val briefing: ReaderState = ReaderState(), val inboxKey: String = "",
                         val inboxSupported: Boolean = false, val cue: Cue? = null, val exchange: ExchangeTime? = null,
                         val away: Boolean = false, val portal: PortalAccess? = null)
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
        if (intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            context.resumeLink()
            val pending = goAsync()
            Widgets.refresh(context) { pending.finish() }
        }
    }
}

internal fun NetworkCapabilities?.linkNetwork() = LinkNetwork(
    local = this?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true ||
        this?.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) == true,
    cellular = this?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true,
    vpn = this?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true
)

class Connection : Service() {
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private var last = ""
    private fun active() = !worker.isShutdown && prefs().getBoolean("enabled", false)
    override fun onBind(intent: Intent?) = null
    // Only the existing worker opens a channel. Waking a retry never replaces an active session.
    private val wake = ArrayBlockingQueue<Unit>(1)
    private val network = object : ConnectivityManager.NetworkCallback() {
        private var lastNetwork: Network? = null
        private var lastTransports: LinkNetwork? = null
        override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
            // A VPN can keep its Network while switching its underlying transport.
            val transports = caps.linkNetwork()
            if (network != lastNetwork || transports != lastTransports) {
                lastNetwork = network
                lastTransports = transports
                wake.offer(Unit)
            }
        }
    }
    private val clock = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) = Widgets.changed(context)
    }
    private var watching = false
    override fun onStartCommand(intent: Intent?, flags: Int, id: Int): Int {
        if (active() && !live.value.online) wake.offer(Unit)
        return START_STICKY
    }

    override fun onCreate() {
        super.onCreate()
        registerReceiver(clock, android.content.IntentFilter(Intent.ACTION_TIME_TICK).apply {
            addAction(Intent.ACTION_BATTERY_CHANGED)
            addAction(Intent.ACTION_SCREEN_ON)
            addAction(Intent.ACTION_TIME_CHANGED)
            addAction(Intent.ACTION_TIMEZONE_CHANGED)
        })
        Widgets.refresh(this)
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
        watching = runCatching {
            getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(network)
        }.isSuccess
        main.post(object : Runnable {
            override fun run() {
                if (!active()) return
                Updates.check(applicationContext)
                main.postDelayed(this, 6 * 60 * 60 * 1000L)
            }
        })
        worker.execute {
            var delay = 1L
            var conflicts = 0
            while (active()) {
                wake.clear()
                try {
                    val channel = Channel(this)
                    var transfers: Transfers? = null
                    try {
                        channel.run(::active, { publish(Live("Сервер ответил · загружаем устройства")) }) { peers, files, offer, serverMetrics, briefing, inbox, supported, confirmed ->
                            delay = 1L
                            conflicts = 0
                            if (files) {
                                if (transfers == null || transfers?.closed == true) transfers = Transfers(this, channel)
                                transfers?.poll(offer)
                            } else {
                                transfers?.close()
                                transfers = null
                            }
                            val status = if (channel.away) "Сервер на связи · интернет" else "Сервер на связи"
                            publish(Live(status, peers, true, transfers, serverMetrics, briefing, inbox, supported,
                                exchange = confirmed, away = channel.away, portal = channel.portal))
                        }
                    } finally {
                        PhoneAccess.clear(this)
                        AgentChat.clear(this)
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
                } catch (error: Exception) {
                    if (!active()) break
                    // Replacing an APK may leave the previous link alive for up to 15 seconds.
                    // Retry a fresh handshake, never replay a command or take over that link.
                    val conflict = error is LinkConflict
                    conflicts = if (conflict) conflicts + 1 else 0
                    val settling = conflicts in 1..8
                    val seconds = when {
                        settling -> 2L
                        Controls.visible -> delay.coerceAtMost(5L)
                        else -> delay
                    }
                    val reason = when {
                        conflict -> "Сервер завершает прошлое подключение"
                        error is LinkFailure -> error.reason()
                        else -> "Нет связи"
                    }
                    publish(Live("$reason · повтор через $seconds с"))
                    val resumed = try {
                        wake.poll(seconds, TimeUnit.SECONDS) != null
                    } catch (_: InterruptedException) {
                        break
                    }
                    delay = when {
                        resumed -> 1L
                        settling -> 2L
                        else -> (delay * 2).coerceAtMost(60)
                    }
                }
            }
        }
    }

    private fun publish(state: Live) {
        main.post {
            if (!active()) return@post
            live.value = state.copy(cue = state.nextCue(live.value))
            Widgets.changed(this)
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
        if (watching) runCatching { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(network) }
        HomeAlerts.bind(this, "")
        Controls.bind(this, "")
        live.value.files?.close()
        worker.shutdownNow()
        main.removeCallbacksAndMessages(null)
        if (live.value.online || prefs().getBoolean("enabled", false)) live.value = Live("Связь остановлена")
        unregisterReceiver(clock)
        Widgets.refresh(this)
        super.onDestroy()
    }
}
