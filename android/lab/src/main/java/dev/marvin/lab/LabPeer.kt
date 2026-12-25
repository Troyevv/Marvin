package dev.marvin.lab

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature

object LabPeer {
    private const val alias = "marvin-lab"

    fun resume() {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val token = post("resume", JSONObject()).getString("challenge")
        require(token.matches(Regex("[a-f0-9]{64}")))
        val proof = sign(store, "marvin-lab-resume-v1/$token")
        val response = post("status", JSONObject().put("challenge", token)
            .put("signature", Base64.encodeToString(proof, Base64.NO_WRAP)))
        check(response.getBoolean("verified"))
    }

    private fun sign(store: KeyStore, message: String): ByteArray {
        return Signature.getInstance("SHA256withECDSA").run {
            initSign(store.getKey(alias, null) as PrivateKey)
            update(message.toByteArray())
            sign()
        }
    }

    fun pair(value: String): String {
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
        val proof = sign(store, "marvin-lab-v1/$token")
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
}
