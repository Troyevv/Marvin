package dev.marvin.app

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@Composable
internal fun AppChooser(state: ControlState, close: () -> Unit) {
    val context = LocalContext.current
    var query by remember { mutableStateOf("") }
    var selected by remember(state.key) { mutableStateOf(state.apps) }
    val apps by produceState<List<LaunchApp>?>(null, state.key) {
        value = withContext(Dispatchers.IO) {
            runCatching { context.launchApps().filterNot { it.id == context.packageName }
                .sortedWith(compareByDescending<LaunchApp> { it.id in state.apps }.thenBy { it.title.lowercase() })
            }.getOrDefault(emptyList())
        }
    }
    val rows = remember(apps, query) { apps.orEmpty().filter {
        it.title.contains(query.trim(), true) || it.id.contains(query.trim(), true)
    } }
    AlertDialog(onDismissRequest = close, title = { Heading("Приложения сессии") }, text = {
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("Без повторных подтверждений только во время сессии. После обновления приложения выберите его заново.",
                style = MaterialTheme.typography.bodyMedium)
            OutlinedTextField(query, { query = it.take(128) }, Modifier.fillMaxWidth(),
                singleLine = true, label = { Text("Название приложения") })
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Выбрано · " + selected.size, Modifier.weight(1f), color = MaterialTheme.colorScheme.primary)
                TextButton(onClick = { selected = emptyMap() }) { Text("Сбросить") }
            }
            if (apps == null) LinearProgressIndicator(Modifier.fillMaxWidth())
            else if (rows.isEmpty()) Text("Нет доступных приложений")
            LazyColumn(Modifier.heightIn(max = 350.dp)) {
                items(rows, key = { it.id }) { app ->
                    val stamp = remember(app.id) {
                        runCatching { context.packageManager.getPackageInfo(app.id, 0).lastUpdateTime }.getOrNull()
                    }
                    val on = stamp != null && selected[app.id] == stamp
                    Row(Modifier.fillMaxWidth().semantics { contentDescription = "Приложение " + app.id }
                        .clickable(enabled = stamp != null) {
                            if (stamp != null) selected = if (on) selected - app.id else selected + (app.id to stamp)
                        }.padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(app.title, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            Text(app.id, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            if (!on && app.id in selected) Text("Версия изменилась", color = MaterialTheme.colorScheme.primary)
                        }
                        Checkbox(checked = on, onCheckedChange = null)
                    }
                    Rule()
                }
            }
        }
    }, confirmButton = {
        Button(onClick = { Controls.chooseApps(context, state.key, selected); close() }) { Text("Сохранить") }
    }, dismissButton = { TextButton(onClick = close) { Text("Отмена") } })
}
