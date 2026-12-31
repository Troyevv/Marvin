package dev.marvin.app

import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import org.json.JSONArray

/** Synthetic views used by the shell-only DisplayLab on the disconnected CI emulator. */
@Composable
internal fun AgentLab(amber: Boolean, scene: String) {
    val connected by AgentChat.state.collectAsState()
    if (connected.available || LocalContext.current.prefs().contains("device")) return
    val data = remember(scene) {
        val now = System.currentTimeMillis()
        val thread = "lab-server"
        val stage = if (scene == "history") "done" else scene
        val models = listOf(
            obj("id" to "test-a", "name" to "Лабораторная модель", "group" to "Основные"),
            obj("id" to "test-b", "name" to "Резервная модель", "group" to "Резерв", "blocked" to true))
        val step = obj("label" to "Проверил доступность", "detail" to "Сервер в сети", "state" to "ok")
        val job = obj("id" to "lab-request", "thread" to thread, "model" to "test-a", "status" to stage,
            "created" to now-60000, "at" to now, "phase" to "Готовлю сводку…",
            "question" to if (stage == "waiting") "Проверь тестовую службу." else "Покажи состояние сервера.",
            "steps" to JSONArray().put(step).put(obj("label" to "Собрал показатели",
                "detail" to "Процессор, память и диск", "state" to "ok")))
        when (stage) {
            "done" -> job.put("answer", "На диске свободно **186 ГБ**.").put("rich_response", obj(
                "version" to 1, "blocks" to JSONArray()
                    .put(obj("type" to "metrics", "items" to JSONArray()
                        .put(obj("label" to "Процессор", "value" to 12, "unit" to "%"))
                        .put(obj("label" to "Память", "value" to 8.4, "unit" to "ГБ"))))
                    .put(obj("type" to "chart", "kind" to "line", "title" to "Загрузка процессора",
                        "unit" to "%", "labels" to JSONArray(listOf("09:12","09:13","09:14","09:15","09:16","09:17")),
                        "series" to JSONArray().put(obj("name" to "CPU", "values" to JSONArray(listOf(20, 72, 84, 32, 19, 12))))))))
            "waiting" -> job.put("approval", obj("ticket" to "lab-only", "expires" to now+270000,
                "title" to "Перезапустить тестовую службу?", "detail" to "Только проверка интерфейса.",
                "command" to "test-service restart"))
            "running" -> job.put("can_cancel", true)
            "failed" -> job.put("error", "Служба не ответила.")
        }
        AgentState(available = true, online = scene != "offline", scope = "display-lab", owner = true,
            thread = if (scene == "history") "" else thread,
            unread = if (scene == "history") setOf(thread) else emptySet(),
            models = models, jobs = if (scene == "new") emptyList() else listOf(job),
            threads = listOf(obj("thread" to thread, "title" to "Состояние сервера", "at" to now, "status" to stage),
                obj("thread" to "lab-old", "title" to "Место на диске", "at" to now - 86400000, "status" to "done")))
    }
    AgentScreen(amber, data) { }
}
