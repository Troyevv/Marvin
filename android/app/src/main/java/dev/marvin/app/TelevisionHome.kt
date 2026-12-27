package dev.marvin.app

import android.content.Context
import android.content.pm.PackageManager
import android.content.res.Configuration
import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.*
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.input.InputMode
import androidx.compose.ui.platform.LocalInputModeManager
import androidx.compose.ui.input.key.*
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

internal val Context.television: Boolean
    get() = (resources.configuration.uiMode and Configuration.UI_MODE_TYPE_MASK) ==
        Configuration.UI_MODE_TYPE_TELEVISION || packageManager.hasSystemFeature(PackageManager.FEATURE_LEANBACK)

@Composable
private fun SharedCard(peer: Peer, selectedDevice: Boolean, modifier: Modifier, select: () -> Unit, open: () -> Unit) {
    val c = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(22.dp)
    var focused by remember { mutableStateOf(false) }
    val scale by animateFloatAsState(if (focused) 1.025f else 1f, label = "Remote selection")
    Row(modifier.graphicsLayer { scaleX = scale; scaleY = scale }
        .onFocusChanged { focused = it.isFocused; if (focused) select() }
        .semantics { selected = selectedDevice }
        .clip(shape).background(if (focused) c.surfaceVariant else c.surfaceContainer)
        .border(if (focused) 3.dp else 1.dp, if (focused) c.primary else c.outline, shape)
        .clickable(role = Role.Button, onClickLabel = "Подробнее", onClick = open)
        .padding(22.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(17.dp)) {
        Emblem(peer.symbol(), 62.dp)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(peer.name, fontFamily = brand, fontWeight = FontWeight.Bold, fontSize = 23.sp,
                lineHeight = 32.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (peer.online) Light()
                Text(when {
                    peer.self -> "Это устройство"
                    peer.online -> "В сети"
                    else -> "Нет связи"
                }, color = c.onSurfaceVariant, fontSize = 18.sp)
            }
        }
        Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(24.dp), tint = c.primary)
    }
}

@Composable
internal fun TelevisionHome(amber: Boolean, state: Live, settings: @Composable () -> Unit) {
    val c = MaterialTheme.colorScheme
    val prefs = LocalContext.current.prefs()
    var filesOn by remember { mutableStateOf(prefs.getBoolean(FILES, true)) }
    var setup by rememberSaveable { mutableStateOf(false) }
    var selectedId by rememberSaveable { mutableStateOf("server") }
    var detail by rememberSaveable { mutableStateOf<String?>(null) }
    // A personal profile can be named "Общее". Only the signed catalogue flag identifies shared peers.
    val peers = listOf(state.server()) + state.peers.filter { it.shared }
    val index = peers.indexOfFirst { it.id == selectedId }.coerceAtLeast(0)
    val current = peers[index]
    val input = LocalInputModeManager.current
    val first = remember { FocusRequester() }
    val cards = remember(peers.map { it.id }) { List(peers.size) { FocusRequester() } }
    val settingsButton = remember { FocusRequester() }
    BackHandler(enabled = setup) { setup = false }
    Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
        if (setup) {
            var system by remember { mutableStateOf(prefs.getBoolean(SYSTEM, true)) }
            Column(Modifier.weight(1f).widthIn(max = 780.dp).fillMaxWidth()
                .verticalScroll(rememberScrollState()).padding(34.dp),
                verticalArrangement = Arrangement.spacedBy(15.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Heading("Настройки", true)
                    Spacer(Modifier.weight(1f))
                    Button(onClick = { setup = false }, modifier = Modifier.focusRequester(first)) { Text("К устройствам") }
                }
                Text("На телевизоре видна только общая техника семьи.", color = c.onSurfaceVariant)
                TvToggle("Системные показатели", system) { system = it; prefs.edit().putBoolean(SYSTEM, it).apply() }
                TvToggle("Приём файлов", filesOn) {
                    filesOn = it
                    prefs.edit().putBoolean(FILES, it).apply()
                    if (!it) state.files?.close()
                }
                Rule()
                settings()
            }
            LaunchedEffect(Unit) { first.requestFocus() }
        } else {
            BoxWithConstraints(Modifier.weight(1f).fillMaxWidth().onPreviewKeyEvent { event ->
                if (event.type != KeyEventType.KeyDown || detail != null) return@onPreviewKeyEvent false
                val next = when (event.key) {
                    Key.DirectionRight -> (index + 1).coerceAtMost(peers.lastIndex)
                    Key.DirectionLeft -> (index - 1).coerceAtLeast(0)
                    else -> return@onPreviewKeyEvent false
                }
                cards[next].requestFocus()
                true
            }) {
                val gutter = maxWidth * .05f
                val short = maxHeight < 610.dp
                val bannerHeight = if (short) 178.dp else 238.dp
                val cardWidth = (maxWidth - gutter * 2 - 28.dp) / 2
                val scroll = rememberScrollState()
                val pet = LocalPet.current
                if (pet.id == DOT) DotHorizon(amber, Modifier.align(Alignment.TopEnd).widthIn(max = 940.dp)
                    .fillMaxWidth().height(bannerHeight + 78.dp), gaze = if (index == 0) -1f else .9f)
                else PetStage(pet, Modifier.align(Alignment.TopEnd).padding(end = gutter * 2)
                    .width(bannerHeight * 1.65f).height(bannerHeight), state.cue, interactive = false, tv = true)
                Column(Modifier.fillMaxSize().verticalScroll(scroll).padding(vertical = if (short) 16.dp else 32.dp)) {
                    Column(Modifier.padding(horizontal = gutter)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Brand(amber)
                            Spacer(Modifier.weight(1f))
                            var focused by remember { mutableStateOf(false) }
                            OutlinedButton(onClick = { setup = true }, modifier = Modifier.focusRequester(settingsButton)
                                .focusProperties { down = cards[index] }.onFocusChanged { focused = it.isFocused },
                                border = BorderStroke(if (focused) 3.dp else 1.dp, c.primary),
                                colors = ButtonDefaults.outlinedButtonColors(
                                    containerColor = if (focused) c.primary else c.background,
                                    contentColor = if (focused) c.onPrimary else c.primary)) {
                                Icon(painterResource(R.drawable.ic_gear_six), null, Modifier.size(22.dp))
                                Spacer(Modifier.width(10.dp))
                                Text("Настройки", fontSize = 17.sp)
                            }
                        }
                        Spacer(Modifier.height(if (short) 8.dp else 32.dp))
                        Text("Мой дом", fontFamily = brand, fontWeight = FontWeight.Bold,
                            fontSize = if (short) 35.sp else 45.sp, lineHeight = if (short) 46.sp else 60.sp)
                        Row(Modifier.fillMaxWidth(.7f), verticalAlignment = Alignment.CenterVertically) {
                            if (state.online) Light()
                            Text(state.status, fontSize = 19.sp, color = c.onSurfaceVariant)
                        }
                        Spacer(Modifier.height(if (short) 14.dp else 34.dp))
                        Heading("Общие устройства")
                    }
                    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = gutter, vertical = 18.dp),
                        horizontalArrangement = Arrangement.spacedBy(24.dp)) {
                        peers.forEachIndexed { i, peer ->
                            key(peer.id) {
                                SharedCard(peer, i == index, Modifier.width(cardWidth)
                                    .focusRequester(cards[i])
                                    .focusProperties { up = settingsButton },
                                    { selectedId = peer.id }, { selectedId = peer.id; detail = peer.id })
                            }
                        }
                    }
                    Column(Modifier.padding(horizontal = gutter), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                        Rule()
                        Snapshot(current.metrics, current.name, tv = true)
                        Text("←  →   Выбрать устройство       OK   Подробнее", color = c.onSurfaceVariant, fontSize = 17.sp)
                    }
                }
                LaunchedEffect(Unit) {
                    input.requestInputMode(InputMode.Keyboard)
                    cards[index].requestFocus()
                }
                LaunchedEffect(selectedId, current.id) {
                    if (current.id != selectedId) { selectedId = current.id; cards[index].requestFocus() }
                }
            }
        }
        peers.firstOrNull { it.id == detail }?.let { peer ->
            DeviceDialog({ detail = null }) { DeviceFacts(peer) }
        }
        if (filesOn) state.files?.takeUnless { it.closed }?.let {
            FileExchange(it, peers, 0, false, allowSend = false)
        }
    }
}

@Composable
private fun TvToggle(label: String, on: Boolean, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), fontSize = 18.sp)
        Switch(on, change)
    }
}
