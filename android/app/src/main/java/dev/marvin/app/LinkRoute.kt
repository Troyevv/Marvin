package dev.marvin.app

import java.io.IOException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import javax.net.ssl.SSLException

internal class Refused : Exception()
internal class LinkConflict : Exception()
internal data class LinkNetwork(val local: Boolean, val cellular: Boolean, val vpn: Boolean)
internal enum class LinkStage { CONNECT, SEND, RESPONSE }

internal class LinkFailure(val away: Boolean, val stage: LinkStage, error: IOException) : IOException(error) {
    fun reason(): String {
        val route = if (away) "Через интернет" else "Домашняя сеть"
        val detail = when {
            cause is UnknownHostException -> "не удалось найти адрес сервера"
            cause is SSLException -> "ошибка защищённого соединения"
            stage == LinkStage.SEND -> "отправка прервана"
            stage == LinkStage.RESPONSE && cause is SocketTimeoutException -> "нет ответа сервера"
            stage == LinkStage.RESPONSE -> "ответ прерван"
            else -> "сервер недоступен"
        }
        return "$route · $detail"
    }
}

// VPN can advertise Wi-Fi and cellular at the same time. Keep Android's
// default network and never send a second frame once a body may have left.
internal fun <T> openLink(network: LinkNetwork, saved: String?, active: () -> Boolean, open: (String?) -> T): T {
    if (saved != null && network.cellular && !network.local) return open(saved)
    return try {
        open(null)
    } catch (error: LinkFailure) {
        if (saved == null || error.stage != LinkStage.CONNECT || !active()) throw error
        open(saved)
    }
}

// Select the route only between confirmed exchanges. In particular, do not
// retry a poll containing a decision, a message or a file after an I/O failure.
internal fun nextRoute(previous: LinkNetwork, current: LinkNetwork, route: String?, saved: String?): String? =
    when {
        current.local && !previous.local -> null
        !current.local && current.cellular && saved != null -> saved
        else -> route
    }
