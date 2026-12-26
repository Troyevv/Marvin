package dev.marvin.app

import android.content.Context
import org.json.JSONObject

/** Build boundary. Only the debug variant supplies a first-party test window. */
internal interface ScreenTools {
    val descriptions: Map<String, String> get() = emptyMap()
    fun ready(context: Context, key: String) = false
    fun open(context: Context, key: String) = Unit
    fun close() = Unit
    fun offered(key: String): Map<String, String> = emptyMap()
    fun definition(name: String): JSONObject = throw AppRequestError("permission_denied")
    fun handle(key: String, name: String, args: JSONObject): JSONObject = throw AppRequestError("permission_denied")
}
