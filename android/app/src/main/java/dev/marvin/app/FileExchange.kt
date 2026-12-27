package dev.marvin.app

import android.text.format.Formatter
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.Alignment
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight

@Composable
internal fun FileExchange(files: Transfers, peers: List<Peer>, page: Int, reading: Boolean, allowSend: Boolean = true) {
    val state by files.state.collectAsState()
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) files.select(uri)
    }
    val c = MaterialTheme.colorScheme
    if (allowSend && !reading && !state.busy && state.message.isEmpty() && (page == 0 || page == 2)) {
        val context = LocalContext.current
        Button(onClick = {
            try { picker.launch(arrayOf("*/*")) }
            catch (_: android.content.ActivityNotFoundException) {
                android.widget.Toast.makeText(context, "Установите приложение для выбора файлов",
                    android.widget.Toast.LENGTH_LONG).show()
            }
        },
            modifier = Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 13.dp).heightIn(min = 52.dp)) {
            Icon(painterResource(R.drawable.ic_upload_simple), null, Modifier.size(23.dp))
            Spacer(Modifier.width(10.dp))
            Text("Отправить файл", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
        }
    }
    if (state.message.isNotEmpty() && (page == 0 || page == 2)) {
        Surface(Modifier.fillMaxWidth().padding(16.dp), shape = RoundedCornerShape(20.dp),
            color = c.surfaceVariant, border = BorderStroke(1.dp, c.primary.copy(.25f))) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Icon(painterResource(if (state.busy) R.drawable.ic_arrows_left_right else R.drawable.ic_upload_simple),
                        null, Modifier.size(24.dp), tint = c.primary)
                    Text(state.message, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                    if (state.busy && state.percent > 0) Text(state.percent.toString() + "%", color = c.primary)
                }
                if (state.busy) {
                    if (state.percent > 0) LinearProgressIndicator(progress = { state.percent / 100f },
                        modifier = Modifier.fillMaxWidth(), trackColor = c.primary.copy(.14f))
                    else LinearProgressIndicator(Modifier.fillMaxWidth(), trackColor = c.primary.copy(.14f))
                }
                TextButton(onClick = files::cancel, modifier = Modifier.align(Alignment.End)) {
                    Text(if (state.busy) "Отменить" else "Закрыть")
                }
            }
        }
    }
    val incoming = state.incoming
    val file = incoming ?: state.selected ?: return
    val size = Formatter.formatFileSize(LocalContext.current, file.size)
    val recipients = peers.filterNot { it.self }.sortedByDescending { it.online && it.files }
    key(file) {
        Dialog(onDismissRequest = { if (incoming == null) files.cancel() },
            properties = DialogProperties(usePlatformDefaultWidth = false)) {
            val shape = RoundedCornerShape(26.dp)
            Column(Modifier.padding(18.dp).widthIn(max = 440.dp).fillMaxWidth()
                .background(Brush.verticalGradient(listOf(c.primary.copy(.08f).compositeOver(c.surfaceVariant),
                    c.surfaceVariant)), shape)
                .border(1.dp, c.primary.copy(.25f), shape).padding(20.dp),
                horizontalAlignment = Alignment.CenterHorizontally) {
                Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    FileBadge(file.name)
                    Heading(if (incoming != null) "Принять файл?" else "Кому отправить?")
                    if (incoming != null) Text(file.sender, color = c.primary, textAlign = TextAlign.Center)
                    Text(file.name, textAlign = TextAlign.Center, fontWeight = FontWeight.SemiBold)
                    Text(if (incoming != null) "$size   →   Загрузки" else size, color = c.onSurfaceVariant)
                    if (incoming == null) {
                        if (recipients.isEmpty()) Text("Подключите ещё одно устройство к этому серверу.",
                            textAlign = TextAlign.Center, color = c.onSurfaceVariant)
                        recipients.forEach { peer ->
                            key(peer.id) { Recipient(peer) { files.send(file, peer) } }
                        }
                    }
                }
                Spacer(Modifier.height(18.dp))
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedButton(onClick = { if (incoming != null) files.answer(file, false) else files.cancel() },
                        modifier = Modifier.weight(1f).heightIn(min = 50.dp), contentPadding = PaddingValues(8.dp),
                        shape = RoundedCornerShape(15.dp), border = BorderStroke(1.dp, c.primary.copy(.3f))) {
                        Text(if (incoming != null) "Отклонить" else "Отмена", color = c.onSurface)
                    }
                    if (incoming != null) Button(onClick = { files.answer(file, true) },
                        modifier = Modifier.weight(1.15f).heightIn(min = 50.dp), contentPadding = PaddingValues(8.dp),
                        shape = RoundedCornerShape(15.dp)) { Text("Принять") }
                }
            }
        }
    }
}

@Composable
private fun Recipient(peer: Peer, send: () -> Unit) {
    val c = MaterialTheme.colorScheme
    val enabled = peer.online && peer.files
    val icon = peer.symbol(peer.id in LocalContext.current.prefs().getStringSet("laptops", emptySet()).orEmpty())
    val shape = RoundedCornerShape(16.dp)
    Row(Modifier.fillMaxWidth().background(c.primary.copy(if (enabled) .09f else .025f), shape)
        .clip(shape).clickable(enabled = enabled, onClick = send).padding(14.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Box(Modifier.size(36.dp), contentAlignment = Alignment.Center) {
            Icon(painterResource(icon), null, Modifier.size(30.dp), tint = if (enabled) c.primary else c.onSurfaceVariant)
            if (enabled) Spacer(Modifier.align(Alignment.BottomEnd).size(10.dp).background(Color(0xff9ae5ac), CircleShape)
                .border(2.dp, c.surfaceVariant, CircleShape))
        }
        Column(Modifier.weight(1f)) {
            Text(peer.name, fontWeight = FontWeight.SemiBold)
            Text(when {
                !peer.online -> "Нет связи. Откройте Marvin на устройстве."
                peer.files -> peer.owner
                peer.kind == "windows" -> "ПК в сети. Для приёма нужен Marvin 0.1.186 или новее. Проверьте обновления на ПК."
                else -> "Устройство в сети. Проверьте модуль «Обмен файлами» и обновления Marvin."
            }, color = c.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
        }
        if (enabled) Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(18.dp), tint = c.primary)
    }
}

@Composable
private fun FileBadge(name: String) {
    val c = MaterialTheme.colorScheme
    val ext = name.substringAfterLast('.', "").uppercase().takeIf { it.matches(Regex("[A-Z0-9]{1,5}")) }
    Box(Modifier.fillMaxWidth().height(100.dp), contentAlignment = Alignment.Center) {
        Canvas(Modifier.matchParentSize()) {
            val center = Offset(size.width / 2, size.height / 2)
            for (sign in listOf(-1, 1)) {
                val start = center + Offset(sign * 47.dp.toPx(), 0f)
                val end = Offset(if (sign < 0) 0f else size.width, center.y)
                drawLine(Brush.linearGradient(listOf(c.primary, Color.Transparent), start, end), start, end, 1.dp.toPx())
                drawCircle(c.primary, 3.dp.toPx(), center + Offset(sign * 68.dp.toPx(), 0f))
            }
        }
        Box(Modifier.size(94.dp).border(1.dp, c.primary.copy(.35f), CircleShape)
            .padding(7.dp).background(c.primary.copy(.09f), CircleShape), contentAlignment = Alignment.Center) {
            Canvas(Modifier.size(40.dp, 50.dp).offset(y = (-4).dp)) {
                val w = size.width
                val h = size.height
                val paper = Path().apply {
                    moveTo(w * .12f, h * .08f); lineTo(w * .6f, h * .08f)
                    lineTo(w * .88f, h * .3f); lineTo(w * .88f, h * .9f)
                    lineTo(w * .12f, h * .9f); close()
                    moveTo(w * .6f, h * .08f); lineTo(w * .6f, h * .3f); lineTo(w * .88f, h * .3f)
                    moveTo(w * .3f, h * .45f); lineTo(w * .7f, h * .45f)
                    moveTo(w * .3f, h * .58f); lineTo(w * .7f, h * .58f)
                }
                drawPath(paper, c.primary, style = Stroke(width = 2.4.dp.toPx()))
            }
            if (ext != null) Text(ext, Modifier.align(Alignment.BottomCenter).padding(bottom = 8.dp)
                .background(c.primary, RoundedCornerShape(6.dp)).padding(horizontal = 8.dp, vertical = 1.dp),
                color = c.onPrimary, fontSize = 12.sp, lineHeight = 17.sp, fontWeight = FontWeight.Bold)
        }
    }
}
