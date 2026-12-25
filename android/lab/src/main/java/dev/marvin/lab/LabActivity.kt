package dev.marvin.lab

import android.app.Activity
import android.content.Intent
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.text.InputFilter
import android.text.InputType
import android.util.Base64
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.google.zxing.BinaryBitmap
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.util.concurrent.Executors

/** Disposable loopback pairing experiment. No production address or personal data. */
class LabActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    private lateinit var result: TextView
    private lateinit var code: EditText
    private lateinit var connect: Button
    private lateinit var qr: Button
    private val alias = "marvin-lab"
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
            val message = try {
                val value = readCode()
                require(value.matches(Regex("[0-9]{6}")))
                pair(value)
            } catch (_: IllegalArgumentException) {
                "Проверьте код или изображение."
            } catch (_: Exception) {
                "Проверьте связь со стендом и срок действия кода."
            }
            runOnUiThread {
                if (!isDestroyed) {
                    result.text = message
                    connect.isEnabled = true
                    qr.isEnabled = true
                }
            }
        }
    }

    private fun pair(value: String): String {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        if (!store.containsAlias(alias)) {
            KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore").apply {
                initialize(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
                    .setDigests(KeyProperties.DIGEST_SHA256).build())
                generateKeyPair()
            }
        }
        val publicKey = store.getCertificate(alias).publicKey.encoded
        val challenge = post("pair", JSONObject().put("code", value)
            .put("key", Base64.encodeToString(publicKey, Base64.NO_WRAP)))
        val token = challenge.getString("challenge")
        val proof = Signature.getInstance("SHA256withECDSA").run {
            initSign(store.getKey(alias, null) as PrivateKey)
            update("marvin-lab-v1/$token".toByteArray())
            sign()
        }
        val reply = post("verify", JSONObject().put("challenge", token)
            .put("signature", Base64.encodeToString(proof, Base64.NO_WRAP)))
        check(reply.getBoolean("verified"))
        return reply.getString("message")
    }

    private fun post(path: String, body: JSONObject): JSONObject {
        val http = URL("http://127.0.0.1:18768/$path").openConnection() as HttpURLConnection
        try {
            http.instanceFollowRedirects = false
            http.connectTimeout = 4000
            http.readTimeout = 4000
            http.requestMethod = "POST"
            http.doOutput = true
            http.setRequestProperty("Content-Type", "application/json")
            http.outputStream.use { it.write(body.toString().toByteArray()) }
            check(http.responseCode == 200)
            return JSONObject(http.inputStream.use { String(it.readNBytes(4096), Charsets.UTF_8) })
        } finally {
            http.disconnect()
        }
    }

    override fun onDestroy() {
        worker.shutdownNow()
        super.onDestroy()
    }
}
