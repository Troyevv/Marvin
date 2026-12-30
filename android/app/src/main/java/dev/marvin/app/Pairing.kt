package dev.marvin.app

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Proxy
import java.net.URL
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.Signature
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.security.spec.ECGenParameterSpec
import java.util.UUID
import javax.crypto.KeyGenerator
import javax.crypto.Mac
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager

internal fun ByteArray.hex() = joinToString("") { "%02x".format(it) }
internal fun ByteArray.digest() = MessageDigest.getInstance("SHA-256").digest(this)
internal fun id() = UUID.randomUUID().toString()
internal fun obj(vararg values: Pair<String, Any>) = JSONObject(mapOf(*values))
internal fun Context.prefs() = getSharedPreferences("private-link", Context.MODE_PRIVATE)

// Same canonical JSON as core.link.encode, for our own strings, lists, integers and booleans only.
internal fun canonical(value: Any): String = when (value) {
    is JSONObject -> value.keys().asSequence().sorted().joinToString(",", "{", "}") {
        canonical(it) + ":" + canonical(value.get(it))
    }
    is JSONArray -> (0 until value.length()).joinToString(",", "[", "]") { canonical(value.get(it)) }
    is String -> buildString {
        append('"')
        for (c in value) when (c) {
            '"', '\\' -> append('\\').append(c)
            in ' '..'~' -> append(c)
            else -> append("\\u").append(c.code.toString(16).padStart(4, '0'))
        }
        append('"')
    }
    is Boolean, is Int -> value.toString()
    else -> error("unsupported field")
}

internal object Keys {
    private val store get() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    fun create(alias: String): String {
        val key = KeyPairGenerator.getInstance("EC", "AndroidKeyStore").run {
            initialize(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256).build())
            generateKeyPair()
        }
        KeyGenerator.getInstance("HmacSHA256", "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder("link-$alias", KeyProperties.PURPOSE_SIGN).build())
            generateKey()
        }
        return Base64.encodeToString(key.public.encoded, Base64.NO_WRAP)
    }

    fun sign(alias: String, data: ByteArray): String = Signature.getInstance("SHA256withECDSA").run {
        initSign(store.getKey(alias, null) as java.security.PrivateKey)
        update(data)
        sign().hex()
    }

    fun linkKey(alias: String): ByteArray = Mac.getInstance("HmacSHA256").run {
        init(store.getKey("link-$alias", null))
        doFinal("marvin-device-link-v1".toByteArray())
    }

    fun remove(alias: String) {
        store.deleteEntry(alias)
        store.deleteEntry("link-$alias")
    }
}

internal class Target(val host: String, val server: String, val pin: String) {
    init {
        val parts = host.substringBefore(':').split('.').map { it.toInt() }
        require(parts.size == 4 && parts.all { it in 0..255 } && parts.joinToString(".") + ":8769" == host)
        require(parts[0] == 10 || parts[0] == 192 && parts[1] == 168 || parts[0] == 172 && parts[1] in 16..31)
        require(UUID.fromString(server).toString() == server && pin.matches(Regex("[0-9a-f]{64}")))
    }

    // Only the exact server certificate from the owner's invitation can be trusted.
    // HttpsURLConnection also verifies the IP subject alternative name.
    private val tls by lazy {
        val trust = object : X509TrustManager {
            override fun getAcceptedIssuers() = emptyArray<X509Certificate>()
            override fun checkClientTrusted(chain: Array<X509Certificate>, type: String): Unit =
                throw CertificateException()
            override fun checkServerTrusted(chain: Array<X509Certificate>, type: String) {
                val cert = chain.firstOrNull() ?: throw CertificateException()
                if (cert.encoded.digest().hex() != pin) throw CertificateException()
                cert.checkValidity()
                val anchors = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
                    load(null, null)
                    setCertificateEntry("marvin-server", cert)
                }
                val validator = javax.net.ssl.TrustManagerFactory.getInstance(
                    javax.net.ssl.TrustManagerFactory.getDefaultAlgorithm())
                validator.init(anchors)
                validator.trustManagers.filterIsInstance<X509TrustManager>().single()
                    .checkServerTrusted(chain, type)
            }
        }
        SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }.socketFactory
    }

    // Android can reuse a TLS connection when its verifier also stays the same.
    // Scope it to the paired target and exact remote hostname.
    private var remote: Pair<String, javax.net.ssl.HostnameVerifier>? = null

    @Synchronized
    private fun verifier(funnel: String): javax.net.ssl.HostnameVerifier {
        remote?.takeIf { it.first == funnel }?.let { return it.second }
        val verify = HttpsURLConnection.getDefaultHostnameVerifier()
        return javax.net.ssl.HostnameVerifier { requested, session ->
            requested == funnel && verify.verify(host.substringBefore(':'), session) &&
                session.peerCertificates.first().encoded.digest().hex() == pin
        }.also { remote = funnel to it }
    }

    fun post(path: String, bytes: ByteArray, headers: Map<String, String> = emptyMap(),
             funnel: String? = null, quickLocal: Boolean = false): Pair<ByteArray, String?> {
        require(funnel == null || path == "link" && validFunnel(funnel))
        val http = URL("https://${funnel ?: host}/v1/$path").openConnection(Proxy.NO_PROXY) as HttpsURLConnection
        var stage = LinkStage.CONNECT
        try {
            http.sslSocketFactory = tls
            if (funnel != null) {
                // Raw TCP uses the public DNS name for SNI. Verify the original LAN IP SAN
                // and pinned leaf before transmitting even a signed frame.
                http.hostnameVerifier = verifier(funnel)
            }
            http.instanceFollowRedirects = false
            http.connectTimeout = if (quickLocal) 1500 else 5000
            http.readTimeout = if (quickLocal) 4000 else 10000
            http.requestMethod = "POST"
            http.doOutput = true
            http.setFixedLengthStreamingMode(bytes.size)
            http.setRequestProperty("Content-Type", "application/json")
            http.setRequestProperty("Accept-Encoding", "identity")
            for ((key, value) in headers) http.setRequestProperty(key, value)
            http.outputStream.use {
                stage = LinkStage.SEND
                it.write(bytes)
            }
            stage = LinkStage.RESPONSE
            val status = http.responseCode
            if (status == 403) throw Refused()
            if (status == 409 && path == "link") throw LinkConflict()
            check(status == 200)
            val limit = if (path == "enroll") 1024 else 8 * 1024 * 1024
            val length = http.contentLength
            require(length in 1..limit)
            val result = ByteArray(length)
            java.io.DataInputStream(http.inputStream).use { it.readFully(result) }
            return result to http.getHeaderField("X-Marvin-Link")
        } catch (error: java.io.IOException) {
            if (path != "link") throw error
            throw LinkFailure(funnel != null, stage, error)
        } finally {
            http.disconnect()
        }
    }
}

internal class Offer(val target: Target, private val ticket: String) {
    init { require(ticket.matches(Regex("[0-9a-f]{64}"))) }

    companion object {
        fun link(raw: String): Pair<Offer, String> {
            val value = raw.trim()
            require(value.length <= 512 && value.startsWith("marvin://pair/"))
            val host = value.removePrefix("marvin://pair/").substringBefore('#')
            val fields = value.substringAfter('#').split('/')
            require(fields.size == 4 && fields[3].matches(Regex("[0-9]{6}")))
            return Offer(Target(host, fields[1], fields[0]), fields[2]) to fields[3]
        }

        fun discover(): Offer {
            val start = android.os.SystemClock.elapsedRealtime()
            DatagramSocket(8769).use { socket ->
                while (true) {
                    val left = start + 7500 - android.os.SystemClock.elapsedRealtime()
                    check(left > 0)
                    socket.soTimeout = left.toInt()
                    val packet = DatagramPacket(ByteArray(1024), 1024)
                    socket.receive(packet)
                    try {
                        val j = JSONObject(String(packet.data, 0, packet.length, Charsets.UTF_8))
                        if (j.getInt("marvin") != 1 || j.getString("host") != "${packet.address.hostAddress}:8769") continue
                        return Offer(Target(j.getString("host"), j.getString("server"), j.getString("pin")), j.getString("invitation"))
                    } catch (_: IllegalArgumentException) {
                        continue
                    } catch (_: org.json.JSONException) {
                        continue
                    }
                }
            }
        }
    }

    fun pair(context: Context, label: String, code: String, kind: String) {
        require(code.matches(Regex("[0-9]{6}")) && label.matches(Regex("[\\p{L}\\p{N}][\\p{L}\\p{N} _.-]{0,47}")))
        val prefs = context.prefs()
        check(!prefs.contains("device"))
        val device = id()
        val key = Keys.create(device)
        val data = obj("server" to target.server, "invitation" to ticket, "code" to code,
            "kind" to kind, "device_id" to device, "label" to label, "key" to key,
            "digest" to ByteArray(32).apply { SecureRandom().nextBytes(this) }.hex(),
            "link_digest" to Keys.linkKey(device).hex())
        data.put("signature", Keys.sign(device, ("marvin-join-v1\u0000" + canonical(data)).toByteArray()))
        check(prefs.edit().putString("device", device).putString("host", target.host)
            .putString("server", target.server).putString("pin", target.pin)
            .putString("kind", kind).putString("label", label).commit())
        try {
            val reply = JSONObject(String(target.post("enroll", data.toString().toByteArray()).first, Charsets.UTF_8))
            check(reply.getBoolean("accepted") && reply.getString("server") == target.server &&
                reply.getString("device_id") == device && reply.getInt("version") == 1)
        } catch (e: Refused) {
            prefs.edit().clear().apply()
            Keys.remove(device)
            throw e
        } catch (e: javax.net.ssl.SSLHandshakeException) {
            prefs.edit().remove("device").apply()
            Keys.remove(device)
            throw e
        } catch (_: java.io.IOException) {
            // Recover only by authenticating the new key. Never send the invitation twice.
        }
    }
}
