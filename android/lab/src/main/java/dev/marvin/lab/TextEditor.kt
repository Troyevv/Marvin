package dev.marvin.lab

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView

// Synthetic selection only. This activity is part of the emulator lab, never the home APK.
@Suppress("DEPRECATION")
class TextEditor : Activity() {
    private lateinit var output: TextView
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            // Keep the synthetic controls clear of the command's heads-up notification.
            gravity = android.view.Gravity.CENTER_VERTICAL
            setPadding(48, 48, 48, 48)
        }
        fun button(label: String, send: Boolean = false, readOnly: Boolean = true) {
            column.addView(Button(this).apply {
                text = label
                isAllCaps = false
                setOnClickListener {
                    val request = Intent(if (send) Intent.ACTION_SEND else Intent.ACTION_PROCESS_TEXT)
                        .setType("text/plain").setPackage("dev.marvin.app.debug")
                        .putExtra(if (send) Intent.EXTRA_TEXT else Intent.EXTRA_PROCESS_TEXT, "Марс")
                        .putExtra(Intent.EXTRA_PROCESS_TEXT_READONLY, readOnly)
                    startActivityForResult(request, 1)
                }
            })
        }
        button("Передать фрагмент", send = true)
        button("Только чтение")
        button("Обработать", readOnly = false)
        output = TextView(this)
        column.addView(output)
        setContentView(column)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        output.text = if (resultCode == RESULT_OK) data?.getStringExtra(Intent.EXTRA_PROCESS_TEXT) else "Отмена"
    }
}
