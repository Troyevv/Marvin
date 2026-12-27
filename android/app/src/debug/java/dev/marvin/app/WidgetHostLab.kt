package dev.marvin.app

import android.app.Activity
import android.appwidget.AppWidgetHostView
import android.content.Intent
import android.os.Bundle
import android.widget.RemoteViews

/** API 35 lab only. Receives the same parcel as a launcher, no bind-widget permission or real data. */
class WidgetHostLab : Activity() {
    private lateinit var host: AppWidgetHostView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        host = AppWidgetHostView(this)
        setContentView(host)
        display(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        display(intent)
    }

    @Suppress("DEPRECATION")
    private fun display(value: Intent) {
        host.updateAppWidget(requireNotNull(value.getParcelableExtra<RemoteViews>("widget")))
    }
}
