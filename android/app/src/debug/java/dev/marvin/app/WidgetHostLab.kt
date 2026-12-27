package dev.marvin.app

import android.app.Activity
import android.appwidget.AppWidgetHostView
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Bundle
import android.os.SystemClock
import android.util.Log
import android.widget.Chronometer
import android.widget.RemoteViews
import android.widget.TextView
import androidx.core.content.ContextCompat

private const val LAB_LOG = "MarvinWidgetLab"
private const val FRAME = "dev.marvin.app.debug.SYNTHETIC_WIDGET"

/** Shell-controlled synthetic publisher on the disposable emulator only. */
class WidgetPublisherLab : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val state = if (intent.getBooleanExtra("publish", false))
            Live("Тест", listOf(Peer("Phone", "Test", true, true, "lab", false, "phone", null)),
                online = true, exchange = ExchangeTime())
        else Live("Нет связи")
        val data = widgetData(state, InboxState(), false, Residents.resolve("koda"), "phone", 81, null,
            System.currentTimeMillis() / 1000.0, SystemClock.elapsedRealtime())
        val view = widgetView(context, Card.HOME, data)
        context.sendBroadcast(Intent(FRAME).setPackage(context.packageName).putExtra("widget", view))
        Log.i(LAB_LOG, "published ${data.count}")
    }
}

/** Separate process on API 35. No widget binding permission and no production data. */
class WidgetHostLab : Activity() {
    private lateinit var host: AppWidgetHostView
    private val frames = object : BroadcastReceiver() {
        @Suppress("DEPRECATION")
        override fun onReceive(context: Context, intent: Intent) {
            val view = requireNotNull(intent.getParcelableExtra<RemoteViews>("widget"))
            host.updateAppWidget(view)
            host.post {
                val age = host.findViewById<Chronometer>(R.id.age)
                val count = host.findViewById<TextView>(R.id.value0)
                val event = host.findViewById<TextView>(R.id.event)
                check(age.isShown && count.isShown && event.isShown)
                val generation = SystemClock.elapsedRealtime()
                fun report() {
                    Log.i(LAB_LOG, "$generation|${count.text}|${event.text}|${age.text}")
                }
                age.setOnChronometerTickListener { report() }
                report()
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        host = AppWidgetHostView(this)
        val manager = android.appwidget.AppWidgetManager.getInstance(this)
        val component = android.content.ComponentName(this, HouseWidget::class.java)
        manager.installedProviders.firstOrNull { it.provider == component }?.let {
            host.setAppWidget(android.appwidget.AppWidgetManager.INVALID_APPWIDGET_ID, it)
        }
        setContentView(host)
        ContextCompat.registerReceiver(this, frames, IntentFilter(FRAME), ContextCompat.RECEIVER_NOT_EXPORTED)
        Log.i(LAB_LOG, "host ready")
    }

    override fun onDestroy() {
        unregisterReceiver(frames)
        super.onDestroy()
    }
}
