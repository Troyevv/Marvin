package dev.marvin.app

import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking

internal fun checkPortal() = runBlocking {
    val host = "home-1.example.ts.net"
    check(validFunnel(host))
    for (bad in listOf("localhost", "a.ts.net", "$host:8443", "-x.example.ts.net", "$host@elsewhere", "$host/", "$host.evil"))
        check(!validFunnel(bad))
    val target = Target("10.0.2.2:8769", id(), "0".repeat(64))
    check(runCatching { target.post("enroll", byteArrayOf(), funnel = host) }.exceptionOrNull() is IllegalArgumentException)
    val access = PortalAccess(host)
    val result = async(start = CoroutineStart.UNDISPATCHED) { access.open() }
    val login = checkNotNull(access.pending.get())
    check(access.open() == null)
    val token = "b".repeat(64)
    access.receive(login, obj("request" to id(), "ticket" to token))
    access.receive(login, obj("request" to login.id, "ticket" to "https://example.org"))
    check(!login.link.isCompleted)
    access.receive(login, obj("request" to login.id, "ticket" to token))
    check(result.await() == "https://$host:8443/start#$token")
    check(access.pending.get() == null)
}
