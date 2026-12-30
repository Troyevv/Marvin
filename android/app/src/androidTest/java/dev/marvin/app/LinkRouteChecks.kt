package dev.marvin.app

import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.io.IOException

internal fun checkLinkRoutes() {
    val home = LinkNetwork(local = true, cellular = false, vpn = false)
    val cellular = LinkNetwork(false, true, false)
    val vpn = cellular.copy(vpn = true)
    val both = vpn.copy(local = true)
    val remote = "home-1.example.ts.net"
    val attempts = mutableListOf<String?>()
    fun success(route: String?): String {
        attempts.add(route)
        return "ok"
    }
    fun reset() = attempts.clear()
    check(openLink(both, remote, { true }, ::success) == "ok" && attempts == listOf(null))
    reset()
    val failure = LinkFailure(true, LinkStage.CONNECT, SocketTimeoutException())
    val result = runCatching {
        openLink(cellular, remote, { true }) { attempts.add(it); throw failure }
    }
    check(result.exceptionOrNull() === failure && attempts == listOf(remote))
    reset()
    check(openLink(vpn, remote, { true }, ::success) == "ok" && attempts == listOf(remote))
    reset()
    check(openLink(home, remote, { true }) {
        attempts.add(it)
        if (it == null) throw LinkFailure(false, LinkStage.CONNECT, SocketTimeoutException())
        true
    } && attempts == listOf(null, remote))
    reset()
    check(openLink(home, null, { true }, ::success) == "ok" && attempts == listOf(null))
    for (error in listOf(Refused(), LinkConflict(), IllegalStateException(),
        LinkFailure(false, LinkStage.RESPONSE, SocketTimeoutException()),
        LinkFailure(false, LinkStage.SEND, IOException()))) {
        reset()
        check(runCatching { openLink(home, remote, { true }) {
            attempts.add(it); throw error
        } }.exceptionOrNull() === error)
        check(attempts == listOf(null))
    }
    reset()
    check(runCatching { openLink(home, remote, { false }) {
        attempts.add(it); throw LinkFailure(false, LinkStage.CONNECT, SocketTimeoutException())
    } }.isFailure && attempts == listOf(null))
    check(nextRoute(home, home, remote, remote) == remote)
    check(nextRoute(home, cellular, null, remote) == remote)
    check(nextRoute(cellular, both, remote, remote) == null)
    check(nextRoute(vpn, vpn.copy(cellular = false), remote, remote) == remote)
    check(nextRoute(home, cellular, null, null) == null)
    check(failure.reason().contains("интернет"))
    check(LinkFailure(true, LinkStage.CONNECT, UnknownHostException("private")).reason().let {
        it.contains("адрес") && !it.contains("private") })
    check(LinkFailure(false, LinkStage.RESPONSE, SocketTimeoutException()).reason().contains("ответ"))
}
