package dev.marvin.app

import android.content.Context
import android.content.BroadcastReceiver
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.*
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties

@Composable
internal fun Emblem(icon: Int, size: Dp = 47.dp) {
    val c = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(size * .31f)
    Box(Modifier.size(size).background(Brush.linearGradient(listOf(c.primary.copy(.12f),
        c.surfaceVariant.copy(.34f))), shape).border(1.dp, c.primary.copy(.21f), shape), Alignment.Center) {
        Icon(painterResource(icon), null, Modifier.size(size * .64f), tint = c.primary)
    }
}

internal fun Peer.symbol(laptop: Boolean = false) = when (kind) {
    "server" -> R.drawable.ic_hard_drives
    "phone" -> R.drawable.ic_device_mobile
    "tablet" -> R.drawable.ic_device_tablet
    "tv" -> R.drawable.ic_television
    "windows" -> if (laptop) R.drawable.ic_laptop else R.drawable.ic_desktop
    else -> R.drawable.ic_desktop
}

internal fun Live.server() = Peer("Marvin Server", "Общее", online, false, "server",
    false, "server", null, serverMetrics, shared = true)

@Composable
private fun rememberPower(): Int {
    val context = LocalContext.current
    var battery by remember { mutableIntStateOf(-1) }
    DisposableEffect(context) {
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
                val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, 0)
                battery = if (scale > 0 && level in 0..scale) 100 * level / scale else -1
            }
        }
        context.registerReceiver(receiver, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        onDispose { context.unregisterReceiver(receiver) }
    }
    return battery
}

@Composable
internal fun DevicesHome(amber: Boolean, state: Live, profile: String, left: Dp?,
                         serverRequest: Boolean, opened: () -> Unit,
                         alerts: () -> Unit, read: () -> Unit, settings: () -> Unit, tasks: (String) -> Unit) {
    val groups = (state.peers.map { it.owner } + "Общее").distinct()
    var filter by rememberSaveable { mutableStateOf<String?>(null) }
    var menu by remember { mutableStateOf(false) }
    var chosen by rememberSaveable { mutableStateOf<String?>(null) }
    val c = MaterialTheme.colorScheme
    LaunchedEffect(serverRequest) {
        if (serverRequest) {
            filter = null
            chosen = "server"
            opened()
        }
    }
    val prefs = LocalContext.current.prefs()
    var laptops by remember { mutableStateOf(prefs.getStringSet("laptops", emptySet()).orEmpty()) }
    val group = filter?.takeIf { it in groups }
    val visible = if (!state.online && LocalPet.current.id != DOT && state.peers.isEmpty()) {
        val tablet = androidx.compose.ui.platform.LocalConfiguration.current.smallestScreenWidthDp >= 600
        listOf(Peer(if (tablet) "Планшет" else "Телефон", profile, false, true, prefs.getString("device", "").orEmpty(),
            false, if (tablet) "tablet" else "phone", null))
    } else state.peers
    val rows = (visible + state.server()).filter { group == null || it.owner == group }
    val power = rememberPower()
    val current = rows.find { it.id == chosen } ?: if (left != null) rows.last() else null
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val hasPet = LocalPet.current.id != DOT
        // Keep a full 3:2 room above both panes in portrait. In landscape the list scrolls
        // independently below the room. Very short split windows scroll as one column.
        val across = hasPet && maxWidth >= 600.dp && maxHeight >= maxWidth / 1.5f + 380.dp && maxHeight > maxWidth
        val pane = if (hasPet && !across && left != null) minOf(left, (maxHeight - 238.dp).coerceAtLeast(235.dp) * 1.5f) else left
        val pinned = hasPet && !across && pane != null && maxHeight >= 474.dp
        Column(Modifier.fillMaxSize()) {
            if (across) Banner(amber, state, profile, alerts, read, settings, tabletScene = true)
            Row(Modifier.fillMaxWidth().weight(1f), horizontalArrangement = Arrangement.Center) {
                val listScroll = rememberScrollState()
                Column(Modifier.widthIn(max = pane ?: 700.dp).fillMaxWidth()
                    .then(if (pinned || across) Modifier else Modifier.verticalScroll(listScroll))) {
                    if (!across) Banner(amber, state, profile, alerts, read, settings, tabletScene = pinned)
                    Column(Modifier.then(if (pinned || across) Modifier.weight(1f).verticalScroll(listScroll)
                        else Modifier).padding(horizontal = 19.dp)) {
                        UpdatePanel(full = false)
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Heading("Устройства")
                            Spacer(Modifier.weight(1f))
                            Box(Modifier.widthIn(max = 148.dp)) {
                                OutlinedButton(onClick = { menu = true }, contentPadding = PaddingValues(horizontal = 12.dp),
                                    border = BorderStroke(1.dp, c.primary.copy(.27f))) {
                                    Text(group ?: "Все", Modifier.weight(1f, fill = false), maxLines = 1, overflow = TextOverflow.Ellipsis)
                                    Icon(painterResource(R.drawable.ic_caret_down), null, Modifier.padding(start = 6.dp).size(16.dp))
                                }
                                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                                    (listOf<String?>(null) + groups).forEach {
                                        DropdownMenuItem(text = { Text(it ?: "Все") },
                                            onClick = { filter = it; chosen = null; menu = false })
                                    }
                                }
                            }
                        }
                        rows.forEach { peer ->
                            val status = when {
                                peer.self -> "Это устройство"
                                !peer.online -> "Нет связи"
                                peer.kind == "server" -> "Общий сервер"
                                peer.owner != profile -> peer.owner + " · В сети"
                                else -> "В сети"
                            }
                            Tile(peer.symbol(peer.id in laptops), peer.name, status, peer.online && !peer.self,
                                { chosen = peer.id }, left != null && peer.id == current?.id) {
                                val charge = if (peer.self) power else peer.metrics?.takeIf { peer.online }
                                    .fresh(System.currentTimeMillis() / 1000.0).percent("battery") ?: -1
                                if (charge in 0..100) {
                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                        if (LocalPet.current.id != DOT) {
                                            LinearProgressIndicator(progress = { charge / 100f }, modifier = Modifier.width(50.dp),
                                                color = if (charge < 16) Color(0xffffbf78) else c.primary)
                                        } else Icon(painterResource(R.drawable.ic_battery_high), null,
                                            Modifier.size(21.dp), tint = if (charge < 16) c.error else mint)
                                        Text(" $charge%", style = MaterialTheme.typography.bodyMedium)
                                    }
                                }
                                Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(18.dp), tint = c.primary)
                            }
                        }
                    }
                }
                if (current != null) key(current.id) {
                    val content = @Composable {
                        val peer = current
                        DeviceFacts(peer, peer.id in laptops) {
                            if (peer.kind == "server") {
                                val host = prefs.getString("host", "").orEmpty()
                                if (host.isNotEmpty()) Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text("Адрес сервера", color = c.onSurfaceVariant)
                                    Text(host)
                                }
                            }
                            else {
                                if (peer.kind == "windows") {
                                    if (peer.tasks != null) {
                                        Button(onClick = { tasks(peer.id) }) {
                                            Icon(painterResource(R.drawable.ic_check_square), null, Modifier.size(21.dp))
                                            Spacer(Modifier.width(8.dp))
                                            Text("Задачи компьютера")
                                        }
                                    }
                                    val laptop = peer.id in laptops
                                    OutlinedButton(onClick = {
                                        laptops = if (laptop) laptops - peer.id else laptops + peer.id
                                        prefs.edit().putStringSet("laptops", laptops).apply()
                                    }) {
                                        Icon(painterResource(if (laptop) R.drawable.ic_desktop else R.drawable.ic_laptop),
                                            null, Modifier.size(24.dp))
                                        Spacer(Modifier.width(8.dp))
                                        Text(if (laptop) "Показать как ПК" else "Показать как ноутбук")
                                    }
                                }
                                peer.toolCount?.let { Text("Инструментов MCP · $it") }
                                if (peer.online) Text(if (peer.files) "Обмен файлами доступен" else "Обмен файлами недоступен")
                            }
                        }
                    }
                    if (left != null) {
                        Column(Modifier.weight(1f).fillMaxHeight().padding(top = 16.dp, end = 16.dp)
                            .verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                            Panel(Modifier.fillMaxWidth()) {
                                Column(Modifier.padding(19.dp)) { content() }
                            }
                            val others = rows.filter { it.id != current.id && it.online &&
                                it.metrics.fresh(System.currentTimeMillis() / 1000.0) != null }
                            if (others.isNotEmpty()) {
                                Heading("Сейчас дома")
                                for (other in others) {
                                    Panel(Modifier.fillMaxWidth()) {
                                        Column(Modifier.clickable { chosen = other.id }.padding(17.dp)) {
                                            Snapshot(other.metrics, other.name)
                                        }
                                    }
                                }
                            }
                            Spacer(Modifier.height(6.dp))
                        }
                    } else DeviceDialog({ chosen = null }, content)
                }
            }
        }
    }
}

@Composable
internal fun Panel(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    val c = MaterialTheme.colorScheme
    Surface(modifier, color = c.surfaceContainer, shape = RoundedCornerShape(24.dp),
        border = BorderStroke(1.dp, c.primary.copy(.19f)), content = content)
}

@Composable
internal fun DeviceDialog(close: () -> Unit, content: @Composable () -> Unit) {
    Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Panel(Modifier.padding(14.dp).widthIn(max = 700.dp).fillMaxWidth()) {
            Column(Modifier.padding(horizontal = 20.dp, vertical = 10.dp)) {
                Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(top = 12.dp)) { content() }
                TextButton(onClick = close, modifier = Modifier.align(Alignment.End)) { Text("Готово") }
            }
        }
    }
}

@Composable
internal fun DeviceFacts(peer: Peer, laptop: Boolean = false, extra: @Composable () -> Unit = {}) {
    val c = MaterialTheme.colorScheme
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Emblem(peer.symbol(laptop), 54.dp)
            Column(Modifier.weight(1f)) {
                Heading(peer.name)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (peer.online) Light()
                    Text((if (peer.online) "В сети" else "Нет связи") + " · " +
                        if (peer.kind == "server") "Общий сервер" else peer.owner, color = c.onSurfaceVariant)
                }
            }
        }
        Measurements(peer.metrics)
        Rule()
        extra()
    }
}
