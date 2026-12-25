package dev.marvin.lab

import dev.marvin.BackgroundGuide

import android.app.Activity
import android.content.Intent
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.text.InputFilter
import android.text.InputType
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.google.zxing.BinaryBitmap
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.util.concurrent.Executors

/** Disposable loopback pairing experiment. No production address or personal data. */
class LabActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    private lateinit var result: TextView
    private lateinit var code: EditText
    private lateinit var connect: Button
    private lateinit var qr: Button
    private val guide by lazy { BackgroundGuide(this) }
    private lateinit var battery: TextView
    private lateinit var controls: LinearLayout
    private val connection by lazy { Intent(this, LabConnection::class.java) }
    private val accent = Color.rgb(137, 207, 255)

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val pad = (24 * resources.displayMetrics.density).toInt()
            setPadding(pad, pad * 2, pad, pad)
        }
        fun label(value: String, size: Float, color: Int) = TextView(this).apply {
            text = value
            textSize = size
            setTextColor(color)
            column.addView(this)
        }
        label("MARVIN   /   LAB", 15f, accent).typeface = Typeface.DEFAULT_BOLD
        label("Подключение к стенду", 26f, Color.WHITE).setPadding(0, 30, 0, 20)
        label("Введите код из консоли стенда или откройте изображение с QR-кодом.", 16f, Color.LTGRAY)
        code = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_VARIATION_PASSWORD
            filters = arrayOf(InputFilter.LengthFilter(6))
            hint = "6 цифр"
            isSaveEnabled = false
            column.addView(this)
        }
        connect = Button(this).apply {
            text = "Подключиться"
            setOnClickListener {
                val value = code.text.toString()
                code.text.clear()
                runCheck { value }
            }
            column.addView(this)
        }
        qr = Button(this).apply {
            text = "Открыть QR-код"
            setOnClickListener {
                startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                    type = "image/png"
                    addCategory(Intent.CATEGORY_OPENABLE)
                }, 1)
            }
            column.addView(this)
        }
        result = label("Ожидание подключения", 18f, accent)
        battery = label("", 15f, Color.LTGRAY)
        controls = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        column.addView(controls)
        fun action(title: String, run: () -> Unit) {
            controls.addView(Button(this).apply {
                text = title
                setOnClickListener { run() }
            })
        }
        action("Работа в фоне") { guide.show() }
        action("Связь со стендом на 3 минуты") {
            if (checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) !=
                android.content.pm.PackageManager.PERMISSION_GRANTED) {
                requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 2)
            } else {
                startForegroundService(connection)
            }
        }
        action("Остановить связь") { stopService(connection) }
        setContentView(ScrollView(this).apply {
            setBackgroundColor(Color.rgb(13, 21, 33))
            addView(column)
        })
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != 1 || resultCode != RESULT_OK) return
        val uri = data?.data ?: return
        runCheck {
            val bytes = contentResolver.openInputStream(uri)!!.use { it.readNBytes(524289) }
            require(bytes.size <= 524288)
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
            require(bounds.outWidth in 1..1600 && bounds.outHeight in 1..1600)
            val image = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
            val w = image.width
            val h = image.height
            val pixels = IntArray(w * h)
            image.getPixels(pixels, 0, w, 0, 0, w, h)
            val source = RGBLuminanceSource(w, h, pixels)
            val text = QRCodeReader().decode(BinaryBitmap(HybridBinarizer(source))).text
            require(text.startsWith("marvin-lab:"))
            text.removePrefix("marvin-lab:")
        }
    }

    private fun runCheck(readCode: () -> String) {
        connect.isEnabled = false
        qr.isEnabled = false
        result.text = "Проверяем соединение…"
        worker.execute {
            var success = false
            val message = try {
                val value = readCode()
                require(value.matches(Regex("[0-9]{6}")))
                LabPeer.pair(value).also { success = true }
            } catch (_: IllegalArgumentException) {
                "Проверьте код или изображение."
            } catch (_: Exception) {
                "Проверьте связь со стендом и срок действия кода."
            }
            runOnUiThread {
                if (!isDestroyed) {
                    result.text = message
                    if (success) {
                        getPreferences(MODE_PRIVATE).edit().putBoolean("paired", true).apply()
                        updateControls()
                        if (hasWindowFocus() && !isFinishing) guide.offer()
                    }
                    connect.isEnabled = true
                    qr.isEnabled = true
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        updateControls()
    }

    private fun updateControls() {
        val paired = getPreferences(MODE_PRIVATE).getBoolean("paired", false)
        controls.visibility = if (paired) android.view.View.VISIBLE else android.view.View.GONE
        battery.text = if (paired) guide.status() else ""
    }

    override fun onRequestPermissionsResult(code: Int, names: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, names, results)
        if (code == 2 && results.firstOrNull() == android.content.pm.PackageManager.PERMISSION_GRANTED) {
            startForegroundService(connection)
        } else if (code == 2) {
            result.text = "Для проверки связи в фоне включите уведомления."
        }
    }

    override fun onDestroy() {
        worker.shutdownNow()
        super.onDestroy()
    }
}
