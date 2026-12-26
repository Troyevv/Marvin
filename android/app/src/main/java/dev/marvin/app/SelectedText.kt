package dev.marvin.app

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

// Untrusted Android input. Never accept an operation ID, approval or output destination from extras.
class SelectedText : ComponentActivity() {
    override fun onStop() {
        super.onStop()
        if (!isFinishing) finish()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        setResult(Activity.RESULT_CANCELED)
        if (savedInstanceState != null || intent.type != "text/plain") return finish()
        val expected = Controls.state.value.pending
        val process = intent.action == Intent.ACTION_PROCESS_TEXT
        val extra = when (intent.action) {
            Intent.ACTION_PROCESS_TEXT -> Intent.EXTRA_PROCESS_TEXT
            Intent.ACTION_SEND -> Intent.EXTRA_TEXT
            else -> return finish()
        }
        val selection = runCatching { intent.getCharSequenceExtra(extra)?.toString() }
            .getOrNull()?.takeIf(::validPersonalText)
        val editor = callingPackage?.takeIf { process && !intent.getBooleanExtra(Intent.EXTRA_PROCESS_TEXT_READONLY, true) }
        setContent {
            MarvinTheme(prefs().getBoolean("amber", false)) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding().widthIn(max = 610.dp).fillMaxWidth()
                        .verticalScroll(rememberScrollState()).padding(24.dp),
                        verticalArrangement = Arrangement.spacedBy(14.dp)) {
                        val current by Controls.state.collectAsState()
                        val cmd = current.pending
                        var failed by remember { mutableStateOf(false) }
                        Text("MARVIN  /  ChatGPT", style = MaterialTheme.typography.labelLarge,
                            color = MaterialTheme.colorScheme.primary)
                        when {
                            cmd == null || cmd !== expected || cmd.result.status != APPROVAL ||
                                (cmd.plan.tool != INSERT_TEXT && (cmd.plan.tool != REQUEST_SHARE || cmd.plan.target != "text")) ->
                                Text("Нет подходящего запроса. Попросите ChatGPT запросить фрагмент или подготовить вставку.")
                            selection == null -> Text("Выделите обычный текст длиной до $TEXT_LIMIT символов.")
                            cmd.plan.tool == REQUEST_SHARE -> {
                                Text("Передать текст", style = MaterialTheme.typography.headlineMedium)
                                ShareNotice(requireNotNull(cmd.plan.personal))
                                FragmentCard(selection)
                                Button(onClick = {
                                    if (Controls.personalChoice(this@SelectedText, cmd, "text", selection)) finish()
                                    else failed = true
                                }, modifier = Modifier.fillMaxWidth()) { Text("Передать один раз") }
                            }
                            editor == null -> Text("Вставка доступна только из меню выделения в редактируемом поле.")
                            else -> {
                                Text("Вставить текст", style = MaterialTheme.typography.headlineMedium)
                                Text("Получатель · " + editor)
                                Text("Выделено в приложении")
                                FragmentCard(selection)
                                Text("Предложение ChatGPT")
                                val value = requireNotNull(cmd.plan.personal).text
                                FragmentCard(value)
                                fun apply(valueToInsert: String) {
                                    if (Controls.personalChoice(this@SelectedText, cmd, "editor") {
                                        setResult(Activity.RESULT_OK,
                                            Intent().putExtra(Intent.EXTRA_PROCESS_TEXT, valueToInsert))
                                    }) finish() else failed = true
                                }
                                Button(onClick = { apply(value) }, modifier = Modifier.fillMaxWidth()) { Text("Заменить") }
                                OutlinedButton(onClick = { apply(selection + value) }, modifier = Modifier.fillMaxWidth()) {
                                    Text("Вставить после")
                                }
                            }
                        }
                        if (failed) Text("Запрос больше недоступен.", color = MaterialTheme.colorScheme.error)
                        TextButton(onClick = { finish() }, modifier = Modifier.fillMaxWidth()) { Text("Закрыть") }
                    }
                }
            }
        }
    }
}
