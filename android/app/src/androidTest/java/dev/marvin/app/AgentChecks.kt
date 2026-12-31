package dev.marvin.app

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

internal fun checkAgentChat(context: Context) {
    val scope = "a".repeat(64)
    val job = id()
    val thread = id()
    val history = obj("id" to job, "thread" to thread, "type" to "answer")
    fun reply() = obj("version" to 1, "owner" to true, "scope" to scope, "notices" to JSONArray().put(history))
    fun next(): JSONObject {
        val frame = JSONObject()
        AgentChat.attach(frame)
        return frame.getJSONObject("agent")
    }
    AgentChat.clear(context, detached = true)
    check(next().toString() == obj("action" to "sync").toString())
    AgentChat.receive(context, reply())
    check(AgentChat.state.value.unread.isEmpty()) // no historical notification
    AgentChat.open()
    check(next().getString("action") == "list")
    AgentChat.receive(context, reply().put("models", JSONArray()).put("threads", JSONArray()))
    AgentChat.newThread()
    val created = AgentChat.state.value.thread
    check(next().getString("action") == "list")
    AgentChat.send("Сообщение", "auto")
    // An old list response must not erase an action queued during a long poll.
    AgentChat.receive(context, reply().put("threads", JSONArray()))
    val send = next()
    check(send.getString("text") == "Сообщение" && send.getString("scope") == scope && send.getString("thread") == created)
    AgentChat.send("Дубликат", "auto")
    val item = obj("id" to job, "thread" to created, "can_cancel" to true)
    AgentChat.receive(context, reply().put("thread", created).put("jobs", JSONArray().put(item)))
    check(next().getString("action") == "read")
    AgentChat.receive(context, reply().put("thread", created).put("jobs", JSONArray().put(item)))
    AgentChat.cancel(job)
    check(next().getString("action") == "cancel")
    AgentChat.clear(context)
    check(next().getString("action") == "sync")
    AgentChat.receive(context, reply())
    check(AgentChat.state.value.error.contains("историю"))
    check(next().getString("action") == "read")
    AgentChat.receive(context, reply().put("scope", "b".repeat(64)).put("error", "stale"))
    check(AgentChat.state.value.thread.isEmpty() && AgentChat.state.value.jobs.isEmpty())
    AgentChat.close()
    AgentChat.clear(context, detached = true)
}
