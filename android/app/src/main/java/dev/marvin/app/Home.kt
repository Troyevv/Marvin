package dev.marvin.app

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.ImageDecoder
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.ui.res.painterResource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.google.zxing.BinaryBitmap
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import dev.marvin.BackgroundGuide
import java.util.concurrent.Executors

class Home : ComponentActivity() {
    private val connection by lazy { Intent(this, Connection::class.java) }
    private val worker = Executors.newSingleThreadExecutor()
    private val guide by lazy { BackgroundGuide(this) }
    private var battery by mutableStateOf("")
    private var paired by mutableStateOf(false)
    private var busy by mutableStateOf(false)
    private var feedback by mutableStateOf("")
    private var offer by mutableStateOf<Offer?>(null)
    private var expanded by mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        paired = prefs().contains("device")
        if (paired) resumeLink()
        setContent {
            var amber by remember { mutableStateOf(prefs().getBoolean("amber", false)) }
            val accent = if (amber) Color(0xffffb95b) else Color(0xff9dd0ff)
            val background = if (amber) Color(0xff16120f) else Color(0xff0c131d)
            val card = if (amber) Color(0xff251e18) else Color(0xff172332)
            MaterialTheme(colorScheme = darkColorScheme(primary = accent, background = background,
                surface = background, surfaceVariant = card, onSurfaceVariant = Color(0xffdfebf6))) {
                Surface(Modifier.fillMaxSize()) {
                    BoxWithConstraints(Modifier.safeDrawingPadding()) {
                        val wide = maxWidth >= 740.dp
                        Column(Modifier.align(Alignment.TopCenter).widthIn(max = 1024.dp).fillMaxWidth()
                            .verticalScroll(rememberScrollState()).imePadding().padding(if (wide) 32.dp else 20.dp),
                            verticalArrangement = Arrangement.spacedBy(18.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Image(painterResource(if (amber) R.drawable.covas else R.drawable.marvin),
                                    contentDescription = null, modifier = Modifier.size(32.dp))
                                Spacer(Modifier.width(8.dp))
                                Text(if (amber) "COVAS" else "MARVIN", color = accent,
                                    fontSize = 23.sp, letterSpacing = 3.sp, modifier = Modifier.weight(1f))
                                TextButton(onClick = {
                                    amber = !amber
                                    prefs().edit().putBoolean("amber", amber).apply()
                                }) { Text("Сменить тему") }
                            }
                            if (paired) Dashboard(wide) else Pairing()
                        }
                    }
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        battery = guide.status()
        paired = prefs().contains("device")
    }

    override fun onDestroy() {
        worker.shutdown()
        super.onDestroy()
    }

    private fun readQr(uri: Uri): String {
        val image = ImageDecoder.decodeBitmap(ImageDecoder.createSource(contentResolver, uri)) { decoder, info, _ ->
            require(info.size.width in 1..8192 && info.size.height in 1..8192)
            decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
            decoder.setTargetSampleSize((maxOf(info.size.width, info.size.height) / 1400).coerceAtLeast(1))
        }
        val w = image.width
        val h = image.height
        val pixels = IntArray(w * h)
        image.getPixels(pixels, 0, w, 0, 0, w, h)
        val source = RGBLuminanceSource(w, h, pixels)
        return QRCodeReader().decode(BinaryBitmap(HybridBinarizer(source))).text
    }

    private fun work(task: () -> Unit) {
        if (busy) return
        busy = true
        feedback = ""
        worker.execute {
            val error = try {
                task()
                ""
            } catch (_: Refused) {
                "Код не принят. Проверьте приглашение на сервере."
            } catch (_: javax.net.ssl.SSLHandshakeException) {
                "Сертификат сервера не прошёл проверку. Получите приглашение у владельца."
            } catch (_: java.net.SocketTimeoutException) {
                "Не удалось найти сервер. Попробуйте ссылку из приглашения."
            } catch (_: Exception) {
                "Проверьте имя устройства, домашнюю сеть и приглашение."
            }
            runOnUiThread {
                busy = false
                feedback = error
                paired = prefs().contains("device")
                if (paired && !isDestroyed) resumeLink()
            }
        }
    }

    private fun join(invite: Offer, name: String, code: String) {
        val kind = if (resources.configuration.smallestScreenWidthDp >= 600) "tablet" else "phone"
        invite.pair(this, name.trim(), code, kind)
        prefs().edit().putBoolean("enabled", true).apply()
    }

    @Composable
    private fun Pairing() {
        var name by remember { mutableStateOf(Build.MODEL.take(48)) }
        var link by remember { mutableStateOf("") }
        var code by remember { mutableStateOf("") }
        val pick = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
            if (uri != null) work {
                val (invite, value) = Offer.link(readQr(uri))
                join(invite, name, value)
            }
        }
        Text("Подключить устройство", style = MaterialTheme.typography.headlineMedium)
        Text("Создайте приглашение на своём Marvin Server. Подключайтесь только к знакомому серверу. Он сможет читать сведения об устройстве, заряде, памяти, хранилище и типе сети.")
        OutlinedTextField(name, { name = it.take(48) }, Modifier.fillMaxWidth(), enabled = !busy,
            label = { Text("Имя устройства") }, singleLine = true)
        val ready = !busy && name.isNotBlank()
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("Приглашение", style = MaterialTheme.typography.titleLarge)
                OutlinedTextField(link, { link = it.take(512) }, Modifier.fillMaxWidth(),
                    label = { Text("Ссылка с сервера") }, singleLine = true, enabled = !busy,
                    visualTransformation = PasswordVisualTransformation())
                Button(enabled = ready && link.isNotBlank(), onClick = {
                    val raw = link
                    link = ""
                    work {
                        val (invite, value) = Offer.link(raw)
                        join(invite, name, value)
                    }
                }) { Text("Подключить по ссылке") }
                OutlinedButton(enabled = ready, onClick = { pick.launch("image/*") }) { Text("Выбрать снимок QR-кода") }
            }
        }
        OutlinedButton(enabled = ready, onClick = {
            code = ""
            offer = null
            work {
                val found = Offer.discover()
                runOnUiThread { offer = found }
            }
        }) { Text("Найти сервер для ввода кода") }
        offer?.let { invite ->
            Text(invite.target.host + " · " + invite.target.pin.take(16), color = MaterialTheme.colorScheme.primary)
            Text("Сверьте 16 символов со страницей владельца. Вводите код только при совпадении.")
            OutlinedTextField(code, { code = it.filter { c -> c in '0'..'9' }.take(6) }, Modifier.fillMaxWidth(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword), enabled = !busy,
                visualTransformation = PasswordVisualTransformation(), label = { Text("6 цифр") }, singleLine = true)
            Button(enabled = ready && code.length == 6, onClick = {
                val value = code
                code = ""
                work { join(invite, name, value) }
            }) { Text("Совпадает, подключить") }
        }
        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (feedback.isNotBlank()) Text(feedback, color = MaterialTheme.colorScheme.error)
    }

    @Composable
    private fun Dashboard(wide: Boolean) {
        val state by live.collectAsState()
        LaunchedEffect(state.online) {
            if (state.online && !isFinishing && !isDestroyed) guide.offer()
        }
        Text("Мои устройства", style = MaterialTheme.typography.headlineMedium)
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Marvin Server · Общее", style = MaterialTheme.typography.titleLarge)
                Text(state.status, color = if (state.online) Color(0xff82deb1) else Color(0xffffc684))
                Text(prefs().getString("host", "") ?: "")
            }
        }
        state.files?.let { FileExchange(it, state.peers) }
        if (state.online) {
            val groups = state.peers.map { it.owner }.distinct()
            var filter by remember(groups) { mutableStateOf(state.peers.firstOrNull { it.self }?.owner) }
            var menu by remember { mutableStateOf(false) }
            Box {
                OutlinedButton(onClick = { menu = true }) { Text((filter ?: "Все устройства") + "  ▾") }
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    (listOf<String?>(null) + groups).forEach { group ->
                        DropdownMenuItem(text = { Text(group ?: "Все устройства") },
                            onClick = { filter = group; menu = false })
                    }
                }
            }
            state.peers.filter { filter == null || it.owner == filter }.chunked(if (wide) 2 else 1).forEach { row ->
                Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                    row.forEach { peer ->
                        Card(Modifier.weight(1f)) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Text(peer.name, style = MaterialTheme.typography.titleMedium)
                                Text(peer.owner + if (peer.self) " · Это устройство" else "")
                                Text(if (peer.online) "В сети" else "Нет связи",
                                    color = if (peer.online) Color(0xff82deb1) else Color.LightGray)
                            }
                        }
                    }
                }
            }
        }
        Text("Работа в фоне", style = MaterialTheme.typography.titleLarge)
        Text(battery)
        OutlinedButton(onClick = { guide.show() }) { Text("Настроить работу в фоне") }
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
            TextButton(onClick = { ask.launch(Manifest.permission.POST_NOTIFICATIONS) }) { Text("Показывать состояние в уведомлениях") }
        }
        Button(onClick = {
            val enable = !prefs().getBoolean("enabled", false)
            prefs().edit().putBoolean("enabled", enable).apply()
            if (enable) resumeLink() else {
                stopService(connection)
                live.value = Live("Связь остановлена")
            }
        }) { Text(if (prefs().getBoolean("enabled", false)) "Остановить связь" else "Возобновить связь") }
        TextButton(onClick = { expanded = true }) { Text("Забыть подключение") }
        if (expanded) AlertDialog(onDismissRequest = { expanded = false },
            title = { Text("Удалить ключ на этом устройстве?") },
            text = { Text("Для повторного подключения понадобится приглашение. Удалите прежнюю запись и на сервере.") },
            dismissButton = { TextButton(onClick = { expanded = false }) { Text("Отмена") } },
            confirmButton = {
                TextButton(onClick = {
                    expanded = false
                    val device = prefs().getString("device", null)
                    prefs().edit().clear().apply()
                    stopService(connection)
                    live.value = Live("Связь остановлена")
                    offer = null
                    paired = false
                    if (device != null) worker.execute { Keys.remove(device) }
                }) { Text("Удалить ключ") }
            })
    }
}
