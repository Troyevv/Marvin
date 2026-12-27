package dev.marvin.app

import android.annotation.SuppressLint
import android.app.*
import android.content.Context
import android.content.Intent
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.os.SystemClock
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.concurrent.atomic.AtomicReference
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONArray
import org.json.JSONObject

internal const val OPEN_APPROVAL = "dev.marvin.app.REVIEW."
private const val NOTICE = 4871
private const val POINT = "review.public"
private fun String.hash() = MessageDigest.getInstance("SHA-256").digest(toByteArray()).hex()
private fun keyName(context: Context) = "marvin.review." + requireNotNull(context.prefs().getString("device",null))

internal data class ReviewCard(val name: String, val server: Boolean, val body: JSONObject) {
    val target = body.getString("target")
    val ticket = body.getString("ticket")
    val operation = body.optString("operation")
    val expires = body.getLong("expires")
    val choices = body.getJSONObject("choices")
    val raw = body.optString("command")
    val command = if (raw.isEmpty()) null else JSONObject(raw)
    val root = body.optBoolean("root")
    val until = body.optLong("until")
    val permanent = body.optBoolean("permanent")
    init {
        check(ticket.matches(Regex("[0-9a-f]{64}")))
        if (operation.isNotEmpty()) {
            check(operation.matches(Regex("[0-9a-f]{32}")))
            body.getLong("deadline")
            val cmd = requireNotNull(command)
            cmd.getString("cwd")
            if (!server) {
                check(cmd.getString("shell") in setOf("powershell","cmd"))
                check(cmd.getString("command").isNotBlank() && cmd.getInt("timeout") in 1..120)
                if (cmd.getBoolean("elevated")) check(!choices.has("open"))
            }
        }
        check(server || !choices.has("root"))
    }
    fun message(choice: String): String {
        val msg = choices.getString(choice)
        // Never allow a PC, a denial or a plain session to request a root signature.
        if (choice == "root" || choice == "once" && server) {
            check(server)
            val prefix = if (choice == "root") "marvin-root-session-7200-v1\n" else "marvin-root-v1\n"
            check(msg.startsWith(prefix))
            val plan = JSONObject(msg.substring(prefix.length))
            check(plan.getString("device_id") == target)
            if (choice == "once") {
                check(plan.getString("operation_id") == operation && operation.isNotEmpty())
                check(plan.getJSONArray("steps").getString(0) == raw.hash())
                check(plan.getString("script_sha256") == requireNotNull(command).getString("script").hash())
            } else {
                check(if (operation.isEmpty()) plan.isNull("pending") else plan.getString("pending") == operation)
            }
        } else {
            check(msg == "marvin-phone-v1\n" + canonical(obj("target" to target, "choice" to choice,
                "ticket" to ticket, "command_hash" to raw.hash())))
        }
        return msg
    }
}

internal data class ReviewFeed(val supported: Boolean = false, val code: String = "",
                               val cards: List<ReviewCard> = emptyList(), val waiting: String = "",
                               val sent: Long = 0, val result: String = "")

internal object PhoneAccess {
    val feed = MutableStateFlow(ReviewFeed())
    private var last = emptySet<String>()
    private val pending = AtomicReference<JSONObject?>()
    fun point(context: Context) = context.prefs().getString(POINT,null)
    fun enable(context: Context) {
        check(context.getSystemService(KeyguardManager::class.java).isDeviceSecure)
        val spec = KeyGenParameterSpec.Builder(keyName(context), KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1")).setDigests(KeyProperties.DIGEST_SHA256)
            .setUserAuthenticationRequired(true)
        if (Build.VERSION.SDK_INT >= 30) spec.setUserAuthenticationParameters(0,
            KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL)
        val generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
        generator.initialize(spec.build())
        val point = generator.generateKeyPair().public.encoded.takeLast(65).toByteArray().hex()
        check(point.startsWith("04") && point.length == 130)
        check(context.prefs().edit().putString(POINT, point).commit())
    }

    fun attach(context: Context, frame: JSONObject) {
        point(context)?.let {
            frame.put("phone_point", it)
            pending.getAndSet(null)?.let { reply -> frame.put("phone_decision", reply) }
        }
    }

    @Synchronized fun clear(context: Context) {
        pending.set(null)
        feed.value = ReviewFeed()
        last = emptySet()
        context.getSystemService(NotificationManager::class.java).cancel(NOTICE)
    }

    @SuppressLint("MissingPermission")
    @Synchronized fun receive(context: Context, server: String, rows: JSONArray, profile: String?, packet: JSONObject?) {
        if (profile == null) return clear(context)
        val cards = mutableListOf<ReviewCard>()
        val incoming = packet?.optJSONObject("cards")
        incoming?.optJSONObject(server)?.takeIf { it.optString("target") == server }?.let {
            cards.add(ReviewCard("Marvin Server",true,it))
        }
        for (i in 0 until rows.length()) {
            val row = rows.getJSONObject(i)
            val id = row.getString("device_id")
            val body = incoming?.optJSONObject(id) ?: continue
            if (body.optString("target") != id || !row.optBoolean("online")) continue
            if (id == server || row.optString("kind") != "windows" || row.optString("profile_id") != profile) continue
            runCatching { ReviewCard(row.getString("label"), id == server, body) }.getOrNull()?.let { cards.add(it) }
        }
        val state = feed.value
        val receipt = packet?.optJSONObject("receipt")?.takeIf { it.optString("ticket") == state.waiting }
        val timed = state.waiting.isNotBlank() && SystemClock.elapsedRealtime() - state.sent > 30000
        val feedback = when {
            receipt?.optBoolean("ok") == true -> "Решение принято"
            receipt != null -> "Запрос изменился. Проверьте его заново."
            timed -> "Нет квитанции. Проверьте результат на устройстве."
            else -> state.result
        }
        val point = point(context)
        feed.value = state.copy(supported = true, code = point?.hash()?.take(12).orEmpty(), cards = cards,
            waiting = if (receipt != null || timed) "" else state.waiting, result = feedback)
        val manager = context.getSystemService(NotificationManager::class.java)
        val ids = cards.map { it.operation }.filter { it.isNotBlank() }.toSet()
        if (ids.isEmpty()) manager.cancel(NOTICE)
        if (ids != last && ids.isNotEmpty() && manager.areNotificationsEnabled()) {
            manager.createNotificationChannel(NotificationChannel("approve", "Подтверждения команд", NotificationManager.IMPORTANCE_HIGH))
            val op = (ids - last).firstOrNull() ?: ids.first()
            val intent = Intent(context, Home::class.java).setAction(OPEN_APPROVAL + op)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            val timeout = cards.first { it.operation == op }.body.optLong("deadline") * 1000 - System.currentTimeMillis()
            if (timeout > 0) manager.notify(NOTICE, Notification.Builder(context, "approve")
                .setSmallIcon(R.drawable.ic_check_square).setContentTitle("Нужно подтверждение")
                .setContentText("Откройте Marvin, чтобы проверить запрос").setAutoCancel(true)
                .setTimeoutAfter(timeout).setVisibility(Notification.VISIBILITY_PRIVATE)
                .setContentIntent(PendingIntent.getActivity(context, NOTICE, intent, PendingIntent.FLAG_IMMUTABLE)).build())
        }
        last = ids
    }

    @Synchronized private fun send(card: ReviewCard, choice: String, signer: Signature) {
        val state = feed.value
        val msg = card.message(choice)
        check(state.waiting.isEmpty() && card.expires*1000 > System.currentTimeMillis() &&
            state.cards.any { it.ticket == card.ticket && it.target == card.target && it.message(choice) == msg })
        signer.update(msg.toByteArray())
        val decision = obj("target" to card.target,"ticket" to card.ticket,"choice" to choice,
            "signature" to signer.sign().hex())
        check(pending.compareAndSet(null,decision))
        feed.value = state.copy(waiting = card.ticket, sent = SystemClock.elapsedRealtime(), result = "")
    }

    fun approve(activity: Activity, card: ReviewCard, choice: String, done: (String) -> Unit) {
        val signal = CancellationSignal()
        try {
            card.message(choice)
            val key = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.getKey(keyName(activity), null)
            val signer = Signature.getInstance("SHA256withECDSA").apply { initSign(key as PrivateKey) }
            val scope = when (choice) {
                "root" -> "Полный доступ root на 2 часа"
                "open" -> "Обычные команды на 2 часа"
                "once" -> if (card.server) "Один скрипт root" else if (card.command?.optBoolean("elevated") == true) "Администратор Windows · один раз" else "Одна команда"
                "stop" -> "Остановить доступ"
                else -> "Отклонить команду"
            }
            val prompt = BiometricPrompt.Builder(activity).setTitle(scope).setSubtitle(card.name)
                .setConfirmationRequired(true)
            if (Build.VERSION.SDK_INT >= 30) prompt.setAllowedAuthenticators(
                BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL)
            else prompt.setNegativeButton("Отмена",activity.mainExecutor) { _,_ -> done("Отменено") }
            prompt.build().authenticate(BiometricPrompt.CryptoObject(signer),signal,activity.mainExecutor,
                object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                        runCatching {
                            check(!activity.isFinishing && !activity.isDestroyed && live.value.online)
                            send(card,choice,requireNotNull(result.cryptoObject?.signature))
                        }.onSuccess { done("") }.onFailure { done("Запрос изменился. Откройте его заново.") }
                    }
                    override fun onAuthenticationError(errorCode: Int, errString: CharSequence) = done(errString.toString())
                })
        } catch (_: Exception) {
            done("Подтверждение недоступно. Проверьте блокировку телефона и срок запроса.")
        }
    }
}
