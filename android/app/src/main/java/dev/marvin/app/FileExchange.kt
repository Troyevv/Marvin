package dev.marvin.app

import android.text.format.Formatter
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight

@Composable
internal fun FileExchange(files: Transfers, peers: List<Peer>, page: Int) {
    val state by files.state.collectAsState()
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) files.select(uri)
    }
    if (!state.busy && (page == 0 || page == 2)) {
        Button(onClick = { picker.launch(arrayOf("*/*")) },
            modifier = Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 13.dp).heightIn(min = 52.dp)) {
            Icon(painterResource(R.drawable.ic_upload_simple), null, Modifier.size(23.dp))
            Spacer(Modifier.width(10.dp))
            Text("Отправить файл", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
        }
    }
    if (state.message.isNotEmpty() && (page == 0 || page == 2)) {
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(state.message)
                if (state.busy && state.percent > 0) {
                    LinearProgressIndicator(progress = { state.percent / 100f }, modifier = Modifier.fillMaxWidth())
                    Text(state.percent.toString() + "%")
                }
                TextButton(onClick = files::cancel) { Text(if (state.busy) "Отменить" else "Закрыть") }
            }
        }
    }
    val incoming = state.incoming
    val file = incoming ?: state.selected ?: return
    val size = Formatter.formatFileSize(LocalContext.current, file.size)
    val recipients = peers.filterNot { it.self }.sortedByDescending { it.online && it.files }
    key(file) {
        AlertDialog(
            onDismissRequest = { if (incoming == null) files.cancel() },
            title = { Text(if (incoming != null) "Принять файл?" else "Кому отправить?") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (incoming != null) Text("От кого · " + file.sender)
                    Text(file.name + " · " + size, style = MaterialTheme.typography.titleMedium)
                    if (incoming != null) {
                        Text("Файл сохранится в папке «Загрузки».")
                    } else {
                        if (recipients.isEmpty()) Text("Подключите ещё одно устройство к этому серверу.")
                        recipients.forEach { peer ->
                            key(peer.id) {
                                if (peer.online && peer.files) {
                                    OutlinedButton(onClick = { files.send(file, peer) }, modifier = Modifier.fillMaxWidth()) {
                                        Text(peer.name + " · " + peer.owner)
                                    }
                                } else {
                                    Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                                        Text(peer.name + " · " + peer.owner, fontWeight = FontWeight.SemiBold)
                                        Text(when {
                                            !peer.online -> "Нет связи. Откройте Marvin на устройстве."
                                            peer.kind == "windows" -> "ПК в сети. Для приёма файлов нужен Marvin 0.1.186 или новее. Проверьте обновления на ПК."
                                            else -> "Устройство в сети. Проверьте модуль «Обмен файлами» и обновления Marvin."
                                        }, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                            style = MaterialTheme.typography.bodyMedium)
                                    }
                                }
                            }
                        }
                    }
                }
            },
            dismissButton = {
                if (incoming != null) TextButton(onClick = { files.answer(file, false) }) { Text("Отклонить") }
            },
            confirmButton = {
                if (incoming != null) Button(onClick = { files.answer(file, true) }) { Text("Принять") }
                else TextButton(onClick = files::cancel) { Text("Отмена") }
            }
        )
    }
}
