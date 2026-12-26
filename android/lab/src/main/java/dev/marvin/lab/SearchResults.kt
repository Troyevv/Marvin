package dev.marvin.lab

import android.app.Activity
import android.app.SearchManager
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** Ordinary Android intent receiver for the disposable emulator. No IPC back channel. */
class SearchResults : Activity() {
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val label = when {
            intent.action == Intent.ACTION_SEARCH &&
                intent.getStringExtra(SearchManager.QUERY) == "Марс и Луна" -> "Результаты · Марс и Луна"
            intent.action == Intent.ACTION_VIEW && intent.dataString == "https://example.org/demo" -> "Пример ссылки"
            else -> "Нет результатов"
        }
        val column = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        repeat(40) { index ->
            column.addView(TextView(this).apply {
                text = if (index == 0) label else "Выпуск · $index"
                textSize = 21f
                setTextColor(Color.WHITE)
                setPadding(48, 62, 48, 62)
            })
        }
        setContentView(ScrollView(this).apply {
            addView(column)
            setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(android.view.WindowInsets.Type.systemBars())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
        })
    }
}
