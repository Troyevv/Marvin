package dev.marvin.app

import android.content.Context
import android.content.BroadcastReceiver
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import androidx.activity.compose.BackHandler
import androidx.compose.animation.Crossfade
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.*
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.font.FontVariation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@OptIn(androidx.compose.ui.text.ExperimentalTextApi::class)
private val brand = FontFamily(Font(R.font.manrope, weight = FontWeight.Bold,
    variationSettings = FontVariation.Settings(FontVariation.weight(680))))
private val mint = Color(0xff9ae5ac)
private val tabs = listOf("Обзор" to R.drawable.ic_house, "Модули" to R.drawable.ic_stack,
    "Задачи" to R.drawable.ic_check_square, "Ответы" to R.drawable.ic_replies, "Настройки" to R.drawable.ic_gear_six)

@Composable
internal fun Brand(amber: Boolean) {
    Image(painterResource(if (amber) R.drawable.covas else R.drawable.marvin), null, Modifier.size(29.dp))
    Spacer(Modifier.width(6.dp))
    Image(painterResource(if (amber) R.drawable.covas_word else R.drawable.marvin_word),
        if (amber) "COVAS" else "MARVIN", Modifier.width(103.dp).height(23.dp))
}

@Composable
internal fun Heading(text: String, large: Boolean = false) {
    Text(text, fontFamily = brand, fontWeight = FontWeight.Bold, fontSize = if (large) 31.sp else 22.sp,
        lineHeight = if (large) 40.sp else 30.sp)
}

@Composable
internal fun Rule() {
    val ink = MaterialTheme.colorScheme.primary
    Spacer(Modifier.fillMaxWidth().height(1.dp).background(Brush.horizontalGradient(
        listOf(ink.copy(.04f), ink.copy(.31f), ink.copy(.04f)))))
}

@Composable
internal fun Tile(icon: Int, title: String, detail: String, online: Boolean = false,
                  onOpen: () -> Unit, end: @Composable RowScope.() -> Unit) {
    val c = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(13.dp)
    Row(Modifier.fillMaxWidth().clickable(onClick = onOpen).padding(vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(13.dp)) {
        Box(Modifier.size(49.dp).background(Brush.linearGradient(listOf(c.primary.copy(.12f),
            c.surfaceVariant.copy(.32f))), shape).border(1.dp, c.primary.copy(.19f), shape), Alignment.Center) {
            Icon(painterResource(icon), null, Modifier.size(33.dp), tint = c.primary)
        }
        Column(Modifier.weight(1f)) {
            Text(title, fontFamily = brand, fontWeight = FontWeight.Bold, fontSize = 17.sp, lineHeight = 23.sp,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (online) Light()
                Text(detail, color = c.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
            }
        }
        end()
    }
    Rule()
}

@Composable
private fun Light() {
    Spacer(Modifier.size(8.dp).background(mint, CircleShape))
    Spacer(Modifier.width(7.dp))
}

@Composable
internal fun dotTint(amber: Boolean) = remember(amber) {
    val matrix = ColorMatrix().apply { setToSaturation(.25f) }
    val scale = ColorMatrix().apply {
        if (amber) setToScale(1.09f, .97f, .78f, 1f) else setToScale(.64f, .94f, 1.24f, 1f)
    }
    scale.timesAssign(matrix)
    ColorFilter.colorMatrix(scale)
}

@Composable
private fun Banner(amber: Boolean, state: Live, profile: String, alerts: () -> Unit, read: () -> Unit, open: () -> Unit) {
    val c = MaterialTheme.colorScheme
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val wide = maxWidth > 520.dp
        val width = if (wide) 520.dp else maxWidth
        val tint = dotTint(amber)
        Box(Modifier.width(width).aspectRatio(2f).align(Alignment.TopEnd)) {
            Image(painterResource(R.drawable.dot_horizon), null, Modifier.fillMaxSize(),
                contentScale = ContentScale.FillBounds, colorFilter = tint)
            Spacer(Modifier.matchParentSize().background(Brush.verticalGradient(
                0f to c.background.copy(.6f), .38f to Color.Transparent, .79f to Color.Transparent, 1f to c.background)))
            if (wide) Spacer(Modifier.matchParentSize().background(
                Brush.horizontalGradient(listOf(c.background, Color.Transparent))))
        }
        Column(Modifier.padding(horizontal = 21.dp, vertical = 12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Brand(amber)
                Spacer(Modifier.weight(1f))
                val notices by HomeAlerts.state.collectAsState()
                IconButton(onClick = alerts) {
                    Box {
                        Icon(painterResource(R.drawable.ic_bell), "События дома", tint = c.primary, modifier = Modifier.size(26.dp))
                        if (notices.key == state.inboxKey && notices.unread > 0)
                            Badge(Modifier.align(Alignment.TopEnd), containerColor = c.primary)
                    }
                }
                Spacer(Modifier.width(6.dp))
                OutlinedButton(onClick = open, modifier = Modifier.sizeIn(minWidth = 44.dp, minHeight = 44.dp),
                    shape = CircleShape, contentPadding = PaddingValues(4.dp),
                    border = BorderStroke(1.dp, c.primary.copy(.6f))) {
                    Text(profile.take(1).uppercase(), fontSize = 19.sp)
                }
            }
            Spacer(Modifier.height(if (width < 365.dp) 1.dp else 7.dp))
            Heading("Мой дом", true)
            Row(Modifier.widthIn(max = width * .62f),
                verticalAlignment = Alignment.CenterVertically) {
                if (state.online) Light()
                Text(state.status, color = c.onSurfaceVariant)
            }
            Spacer(Modifier.height(10.dp))
            OutlinedButton(onClick = read, border = BorderStroke(1.dp, c.primary.copy(.45f)),
                colors = ButtonDefaults.outlinedButtonColors(containerColor = c.background.copy(.7f))) {
                Text("Брифинг Dot")
                Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.padding(start = 4.dp).size(16.dp))
            }
        }
        Spacer(Modifier.align(Alignment.CenterEnd).width(width * .36f).height(width * .25f)
            .semantics { contentDescription = "Dot" }
            .clickable(onClickLabel = "Открыть брифинг Dot", role = Role.Button, onClick = read))
    }
}

@Composable
private fun DeviceList(state: Live, profile: String, wide: Boolean, tasks: (String) -> Unit) {
    val groups = state.peers.map { it.owner }.distinct()
    var filter by rememberSaveable { mutableStateOf<String?>(null) }
    var menu by remember { mutableStateOf(false) }
    var chosen by remember { mutableStateOf<String?>(null) }
    val c = MaterialTheme.colorScheme
    val context = LocalContext.current
    val prefs = context.prefs()
    var laptops by remember { mutableStateOf(prefs.getStringSet("laptops", emptySet()).orEmpty()) }
    val group = filter?.takeIf { it in groups || it == "Общее" }
    val server = Peer("Marvin Server", "Общее", state.online, false, "server", false, "server", null, state.serverMetrics)
    val rows = state.peers + server
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Heading("Устройства")
        Spacer(Modifier.weight(1f))
        Box {
            OutlinedButton(onClick = { menu = true }, contentPadding = PaddingValues(horizontal = 12.dp),
                border = BorderStroke(1.dp, c.primary.copy(.45f))) {
                Text(group ?: "Все")
                Icon(painterResource(R.drawable.ic_caret_down), null, Modifier.padding(start = 6.dp).size(16.dp))
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                (listOf<String?>(null) + (groups + "Общее").distinct()).forEach {
                    DropdownMenuItem(text = { Text(it ?: "Все") }, onClick = { filter = it; menu = false })
                }
            }
        }
    }
    Rule()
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
    rows.filter { group == null || it.owner == group }.chunked(if (wide) 2 else 1).forEach { pair ->
        Row(horizontalArrangement = Arrangement.spacedBy(24.dp)) {
            pair.forEach { peer ->
                val icon = when (peer.kind) {
                    "server" -> R.drawable.ic_hard_drives
                    "phone" -> R.drawable.ic_device_mobile
                    "tablet" -> R.drawable.ic_device_tablet
                    "tv" -> R.drawable.ic_television
                    "windows" -> if (peer.id in laptops) R.drawable.ic_laptop else R.drawable.ic_desktop
                    else -> R.drawable.ic_desktop
                }
                val status = when {
                    peer.self -> "Это устройство"
                    !peer.online -> "Нет связи"
                    peer == server -> "Общий сервер"
                    peer.owner != profile -> peer.owner + " · В сети"
                    else -> "В сети"
                }
                Column(Modifier.weight(1f)) {
                    Tile(icon, peer.name, status, peer.online && !peer.self, { chosen = peer.id }) {
                        val power = if (peer.self) battery else peer.metrics?.takeIf { it.optBoolean("fresh") }
                            ?.optJSONObject("latest")?.optInt("battery", -1) ?: -1
                        if (power in 0..100 && !wide) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Icon(painterResource(R.drawable.ic_battery_high), null,
                                    Modifier.size(21.dp), tint = mint)
                                Text(" $power%", style = MaterialTheme.typography.bodyMedium)
                            }
                        }
                        Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(19.dp), tint = c.primary)
                    }
                }
            }
            if (wide && pair.size == 1) Spacer(Modifier.weight(1f))
        }
    }
    rows.find { it.id == chosen }?.let { peer ->
        AlertDialog(onDismissRequest = { chosen = null }, title = { Text(peer.name) }, text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(peer.owner)
                Text(if (peer.online) "В сети" else "Нет связи")
                peer.metrics?.let { Measurements(it) }
                if (peer == server) Text(context.prefs().getString("host", "").orEmpty())
                else {
                    if (peer.kind == "windows") {
                        if (peer.tasks != null) {
                            Button(onClick = { chosen = null; tasks(peer.id) }) {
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
        }, confirmButton = { TextButton(onClick = { chosen = null }) { Text("Готово") } })
    }
}

@Composable
internal fun Dashboard(amber: Boolean, state: Live, generation: Int, destination: String?,
                       opened: () -> Unit, settings: @Composable () -> Unit) {
    var page by rememberSaveable { mutableIntStateOf(0) }
    val context = LocalContext.current
    val prefs = context.prefs()
    var filesOn by remember { mutableStateOf(prefs.getBoolean(FILES, true)) }
    val files = state.files?.takeIf { filesOn && !it.closed }
    val profile = state.peers.firstOrNull { it.self }?.owner ?: prefs.getString("label", "М").orEmpty()
    val c = MaterialTheme.colorScheme
    var selectedPc by rememberSaveable { mutableStateOf<String?>(null) }
    var apps by rememberSaveable { mutableStateOf(false) }
    var reading by rememberSaveable { mutableStateOf(false) }
    val inbox by Inbox.state.collectAsState()
    var alerts by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(destination) {
        if (destination == OPEN_ALERTS || destination == OPEN_REPLIES) {
            alerts = destination == OPEN_ALERTS
            apps = false
            reading = false
            page = if (alerts) 0 else 3
            opened()
        }
    }
    var control by rememberSaveable { mutableStateOf(false) }
    // Returning from DocumentsUI increments generation. Keep the picker callback and preview
    // for this exact request alive, but discard both on expiry, cancellation or reassignment.
    val commands by Controls.state.collectAsState()
    val preview = commands.pending?.takeIf { it.plan.tool in personalTools }
    key(preview ?: generation) { ControlDialogs(state.inboxKey, control) { control = false } }
    if (alerts) AlertPanel(state, generation) { alerts = false }
    BackHandler(enabled = page != 0 || reading) {
        if (reading) reading = false else if (apps) apps = false else page = 0
    }
    Column(Modifier.widthIn(max = 1024.dp).fillMaxSize()) {
        BoxWithConstraints(Modifier.weight(1f)) {
            val wide = maxWidth >= 740.dp
            if (apps) {
                key(state.inboxKey) {
                    AppScreen(state.inboxKey, generation, wide) { apps = false }
                }
            } else if (reading) {
                key(state.briefing.profile, state.briefing.revision) {
                    BriefingReader(state, profile, wide, amber) { reading = false }
                }
            } else Crossfade(page, label = "navigation") { tab ->
                if (tab == 3) key(state.inboxKey) {
                    ReplyScreen(state, inbox, amber, wide)
                } else Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
                    if (tab == 0) Banner(amber, state, profile, { alerts = true }, { reading = true }) { page = 4 }
                    Column(Modifier.fillMaxWidth().padding(horizontal = if (wide) 32.dp else 19.dp)) {
                        if (tab != 0) {
                            Row(Modifier.padding(vertical = 21.dp)) { Brand(amber) }
                            Heading(tabs[tab].first, true)
                            Spacer(Modifier.height(14.dp))
                        }
                        when (tab) {
                            0 -> {
                                UpdatePanel(full = false)
                                DeviceList(state, profile, wide) { selectedPc = it; page = 2 }
                            }
                            1 -> Modules(generation, filesOn, { apps = true }, { control = true }) { enabled ->
                                filesOn = enabled
                                prefs.edit().putBoolean(FILES, enabled).apply()
                                if (!enabled) state.files?.close()
                            }
                            2 -> {
                                TaskBoard(state, selectedPc) { selectedPc = it }
                                Spacer(Modifier.height(24.dp))
                                Heading("Передача файлов")
                                if (files != null) {
                                    val task by files.state.collectAsState()
                                    if (task.message.isEmpty()) Text("Активных передач нет", Modifier.padding(top = 12.dp),
                                        color = c.onSurfaceVariant)
                                } else Text(when {
                                    !filesOn -> "Включите передачу файлов в разделе «Модули»."
                                    !state.online -> state.status
                                    else -> "Обмен файлами недоступен на сервере."
                                }, Modifier.padding(top = 12.dp))
                            }
                            4 -> Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
                                Text(profile + " · " + prefs.getString("label", "").orEmpty(), color = c.primary)
                                Text(state.status)
                                settings()
                            }
                        }
                        Spacer(Modifier.height(18.dp))
                    }
                }
            }
        }
        ActiveControl(state.inboxKey) { control = true }
        if (files != null) FileExchange(files, state.peers, page, reading)
        Rule()
        Row(Modifier.fillMaxWidth().selectableGroup()) {
            tabs.forEachIndexed { index, (title, icon) ->
                val selected = index == page && !reading
                val ink = if (selected) c.primary else c.onSurfaceVariant
                Column(Modifier.weight(1f).selectable(selected, role = Role.Tab, onClick = { reading = false; apps = false; page = index })
                    .padding(vertical = 9.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Box {
                        Icon(painterResource(icon), null, Modifier.size(25.dp), tint = ink)
                        if (index == 3 && inbox.unread > 0 && inbox.scope == state.inboxKey && inbox.enabled)
                            Badge(Modifier.align(Alignment.TopEnd).offset(x = 6.dp), containerColor = c.primary)
                    }
                    Text(title, color = ink, fontSize = 12.sp)
                    Spacer(Modifier.height(4.dp))
                    Spacer(Modifier.width(52.dp).height(2.dp).background(Brush.horizontalGradient(
                        listOf(Color.Transparent, if (selected) ink else Color.Transparent, Color.Transparent))))
                }
            }
        }
    }
}
