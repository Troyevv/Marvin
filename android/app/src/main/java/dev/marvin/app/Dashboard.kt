package dev.marvin.app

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
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.ui.draw.clip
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
internal val brand = FontFamily(Font(R.font.manrope, weight = FontWeight.Bold,
    variationSettings = FontVariation.Settings(FontVariation.weight(680))))
internal val mint = Color(0xff9ae5ac)
private val LocalAgentEntry = staticCompositionLocalOf<(() -> Unit)?> { null }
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
                  onOpen: () -> Unit, selected: Boolean = false, end: @Composable RowScope.() -> Unit) {
    val c = MaterialTheme.colorScheme
    val compact = LocalPet.current.id != DOT
    val shape = RoundedCornerShape(16.dp)
    Row(Modifier.fillMaxWidth().clip(shape).then(if (selected)
        Modifier.background(c.primary.copy(.09f)).border(1.dp, c.primary.copy(.62f), shape)
            .padding(horizontal = 10.dp) else Modifier)
        .clickable(onClick = onOpen).padding(vertical = if (compact) 6.dp else 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(13.dp)) {
        if (compact) Icon(painterResource(icon), null, Modifier.size(26.dp), tint = c.primary) else Emblem(icon)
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
    if (!selected) Rule()
}

@Composable
internal fun Light() {
    Spacer(Modifier.size(8.dp).background(mint, CircleShape))
    Spacer(Modifier.width(7.dp))
}

@Composable
internal fun Banner(amber: Boolean, state: Live, profile: String, alerts: () -> Unit, read: () -> Unit, open: () -> Unit,
                    tabletScene: Boolean = false) {
    val c = MaterialTheme.colorScheme
    val context = LocalContext.current
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val tap = remember { MutableInteractionSource() }
        val pressed by tap.collectIsPressedAsState()
        val width = if (tabletScene) maxWidth else maxWidth.coerceAtMost(560.dp)
        val pet = LocalPet.current
        val scene = pet.id != DOT
        val roomHeight = width / 1.5f
        val inset = if (tabletScene) 0.dp else 51.dp
        if (scene) PetStage(pet, Modifier.align(Alignment.TopCenter).padding(top = inset)
            .width(width).height(roomHeight), state.cue)
        else DotHorizon(amber, Modifier.align(Alignment.TopEnd).width(width).height(212.dp), pressed)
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
                OutlinedButton(onClick = open, modifier = Modifier.size(46.dp).semantics { contentDescription = "Настройки профиля · $profile" },
                    shape = CircleShape, contentPadding = PaddingValues(4.dp),
                    border = BorderStroke(1.dp, c.primary.copy(.6f))) {
                    Text(profile.take(1).uppercase(), fontSize = 19.sp)
                }
            }
            Spacer(Modifier.height(if (width < 365.dp) 1.dp else 7.dp))
            Column(if (scene) Modifier.heightIn(min = roomHeight + inset - 64.dp) else Modifier) {
                Heading("Мой дом", true)
                Row(Modifier.widthIn(max = width * .62f).then(if (scene) Modifier.clip(RoundedCornerShape(10.dp))
                    .background(c.background.copy(.68f)).padding(horizontal = 8.dp, vertical = 3.dp) else Modifier),
                    verticalAlignment = Alignment.CenterVertically) {
                    if (state.online) Light()
                    Text(state.status, color = c.onSurfaceVariant)
                }
                if (scene) {
                    val cue = state.cue
                    if (!state.online && "повтор через" in state.status) {
                        FilledTonalButton(onClick = { context.resumeLink() }) { Text("Повторить сейчас") }
                    } else if (cue != null && cue.reaction != Reaction.LOST) {
                        Spacer(Modifier.height(9.dp))
                        Column(Modifier.widthIn(max = width * .48f).clip(RoundedCornerShape(14.dp))
                            .background(c.background.copy(.9f)).padding(11.dp)) {
                            Text(cue.reaction.caption, style = MaterialTheme.typography.bodyMedium)
                            if (cue.detail.isNotEmpty()) Text(cue.detail, fontFamily = brand, color = Color(0xffffbf78))
                        }
                    }
                }
            }
            Spacer(Modifier.height(10.dp))
            if (scene) Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(20.dp))
                .background(Brush.horizontalGradient(listOf(c.primary.copy(.17f), c.primary.copy(.05f))))
                .clickable(onClick = read).padding(horizontal = 16.dp, vertical = 11.dp),
                horizontalArrangement = Arrangement.spacedBy(14.dp), verticalAlignment = Alignment.CenterVertically) {
                DotIcon(Modifier.size(42.dp))
                Column(Modifier.weight(1f)) {
                    Text("Брифинг Dot", fontFamily = brand)
                    Text(state.editionLabel(), color = c.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
                }
                Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(18.dp), tint = c.primary)
            } else OutlinedButton(onClick = read, border = BorderStroke(1.dp, c.primary.copy(.45f)),
                colors = ButtonDefaults.outlinedButtonColors(containerColor = c.background.copy(.7f))) {
                Text("Брифинг Dot")
                Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.padding(start = 4.dp).size(16.dp))
            }
            LocalAgentEntry.current?.let { openChat ->
                val agent by AgentChat.state.collectAsState()
                if (agent.available && state.online && agent.scope.isNotEmpty()) {
                    Spacer(Modifier.height(9.dp))
                    AgentEntry(amber, agent, openChat)
                }
            }
        }
        if (!scene) Spacer(Modifier.align(Alignment.TopEnd).padding(top = 65.dp).width(width * .36f).height(109.dp)
            .semantics { contentDescription = "Dot" }
            .clickable(interactionSource = tap, indication = null, onClickLabel = "Открыть брифинг Dot", role = Role.Button, onClick = read))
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
    var serverRequest by remember { mutableStateOf(false) }
    var review by remember { mutableStateOf<String?>(null) }
    val phone = prefs.getString("kind", null) == "phone"
    var chatting by rememberSaveable { mutableStateOf(false) }
    val openChat: (() -> Unit)? = if (!phone) null else ({
        AgentChat.open()
        chatting = true
    })
    LaunchedEffect(destination) {
        if (destination?.startsWith(OPEN_AGENT) == true) {
            if (phone) {
                apps = false
                reading = false
                alerts = false
                page = 0
                AgentChat.open(destination.removePrefix(OPEN_AGENT))
                chatting = true
            }
            opened()
        }
        if (destination?.startsWith(OPEN_APPROVAL) == true) {
            chatting = false
            review = destination.removePrefix(OPEN_APPROVAL)
            apps = false
            reading = false
            alerts = false
            page = 2
            opened()
        }
        if (destination in setOf(OPEN_ALERTS, OPEN_REPLIES, WIDGET_HOME, WIDGET_SERVER, WIDGET_BRIEF, WIDGET_TASKS)) {
            chatting = false
            serverRequest = destination == WIDGET_SERVER
            alerts = destination == OPEN_ALERTS
            apps = false
            reading = destination == WIDGET_BRIEF
            page = when (destination) {
                OPEN_REPLIES -> 3
                WIDGET_TASKS -> 2
                else -> 0
            }
            opened()
        }
    }
    var control by rememberSaveable { mutableStateOf(false) }
    // Returning from DocumentsUI increments generation. Keep the picker callback and preview
    // for this exact request alive, but discard both on expiry, cancellation or reassignment.
    val commands by Controls.state.collectAsState()
    val preview = commands.pending?.takeIf { it.plan.tool in personalTools }
    key(preview ?: generation) { ControlDialogs(state.inboxKey, control, amber) { control = false } }
    if (alerts) AlertPanel(state, generation) { alerts = false }
    if (phone && chatting) {
        val agent by AgentChat.state.collectAsState()
        DisposableEffect(Unit) {
            onDispose {
                if ((context as? android.app.Activity)?.isChangingConfigurations != true) AgentChat.close()
            }
        }
        AgentScreen(amber, if (state.online) agent else AgentState()) { chatting = false }
        return
    }
    BackHandler(enabled = page != 0 || reading) {
        if (reading) reading = false else if (apps) apps = false else page = 0
    }
    BoxWithConstraints(Modifier.widthIn(max = 1440.dp).fillMaxSize()) {
        val wide = (maxWidth >= 840.dp || page == 0 && maxWidth >= 720.dp && maxHeight >= 840.dp) && maxHeight >= 455.dp
        val compact = maxWidth < 380.dp
        val leftWidth = (maxWidth * .45f).coerceIn(344.dp, 680.dp)
        val holder = androidx.compose.runtime.saveable.rememberSaveableStateHolder()
        Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.TopCenter) {
                if (apps) {
                    key(state.inboxKey) {
                        AppScreen(state.inboxKey, generation, wide) { apps = false }
                    }
                } else if (reading) {
                    key(state.briefing.profile, state.briefing.revision) {
                        BriefingReader(state, profile, wide, amber) { reading = false }
                    }
                } else Crossfade(page, label = "navigation") { tab ->
                    holder.SaveableStateProvider(tab) {
                        if (tab == 0) {
                            CompositionLocalProvider(LocalAgentEntry provides openChat) {
                                DevicesHome(amber, state, profile, if (wide) leftWidth else null,
                                    serverRequest, { serverRequest = false },
                                    { alerts = true }, { reading = true }, { page = 4 }) { selectedPc = it; page = 2 }
                            }
                        } else if (tab == 3) key(state.inboxKey) {
                            ReplyScreen(state, inbox, amber, wide)
                        } else Column(Modifier.widthIn(max = 820.dp).fillMaxSize().verticalScroll(rememberScrollState())) {
                            Column(Modifier.fillMaxWidth().padding(horizontal = if (wide) 32.dp else 19.dp)) {
                                Column {
                                    Row(Modifier.padding(vertical = 21.dp)) { Brand(amber) }
                                    Heading(tabs[tab].first, true)
                                    Spacer(Modifier.height(14.dp))
                                }
                                when (tab) {
                                    1 -> Modules(generation, filesOn, { apps = true }, { control = true }) { enabled ->
                                        filesOn = enabled
                                        prefs.edit().putBoolean(FILES, enabled).apply()
                                        if (!enabled) state.files?.close()
                                    }
                                    2 -> {
                                        PhonePanel(state,review) { review = null }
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
            }
            ActiveControl(state.inboxKey) { control = true }
            if (files != null) Box(Modifier.fillMaxWidth(), contentAlignment = if (wide && page == 0)
                Alignment.CenterStart else Alignment.Center) {
                Column(Modifier.widthIn(max = if (wide && page == 0) leftWidth else 680.dp)) {
                    FileExchange(files, state.peers, page, reading)
                }
            }
            Rule()
            Row(Modifier.widthIn(max = 810.dp).fillMaxWidth().selectableGroup()) {
                tabs.forEachIndexed { index, (title, icon) ->
                    val selected = index == page
                    val ink = if (selected) c.primary else c.onSurfaceVariant
                    Column(Modifier.weight(1f).selectable(selected, role = Role.Tab, onClick = { reading = false; apps = false; page = index })
                        .padding(vertical = 9.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                        Box {
                            Icon(painterResource(icon), null, Modifier.size(25.dp), tint = ink)
                            if (index == 3 && inbox.unread > 0 && inbox.scope == state.inboxKey && inbox.enabled)
                                Badge(Modifier.align(Alignment.TopEnd).offset(x = 6.dp), containerColor = c.primary)
                        }
                        Text(title, color = ink, fontSize = if (compact) 11.sp else 12.sp, lineHeight = 17.sp,
                            fontWeight = if (selected) FontWeight.Bold else FontWeight.Normal, maxLines = 1,
                            letterSpacing = 0.sp, overflow = TextOverflow.Ellipsis)
                        Spacer(Modifier.height(4.dp))
                        Spacer(Modifier.width(52.dp).height(2.dp).background(Brush.horizontalGradient(
                            listOf(Color.Transparent, if (selected) ink else Color.Transparent, Color.Transparent))))
                    }
                }
            }
        }
    }
}
