package dev.marvin.app

import android.Manifest
import android.content.Intent
import android.content.SharedPreferences
import android.provider.Settings
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.foundation.border
import androidx.compose.ui.draw.clip
import android.content.pm.PackageManager
import android.graphics.ImageDecoder
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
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
import com.google.zxing.BinaryBitmap
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import dev.marvin.BackgroundGuide
import java.util.concurrent.Executors

@Composable
internal fun MarvinTheme(amber: Boolean, content: @Composable () -> Unit) {
    val accent = if (amber) Color(0xffffbc63) else Color(0xffa6d4ff)
    val background = if (amber) Color(0xff110e0c) else Color(0xff0c131d)
    val card = if (amber) Color(0xff281f18) else Color(0xff172332)
    val ink = if (amber) Color(0xfffff1df) else Color(0xffedf5ff)
    val panel = if (amber) Color(0xff1e1712) else Color(0xff111e2c)
    val border = if (amber) Color(0xff6d5440) else Color(0xff455e78)
    MaterialTheme(colorScheme = darkColorScheme(primary = accent, onPrimary = background,
        background = background, surfaceContainerHigh = card, surfaceContainerHighest = card,
        surfaceContainer = panel, surfaceContainerLow = panel, surfaceContainerLowest = background,
        surfaceBright = card, surfaceDim = background, surfaceTint = accent, outline = border,
        outlineVariant = border.copy(.56f), primaryContainer = card, onPrimaryContainer = accent,
        secondary = accent, onSecondary = background, secondaryContainer = card, onSecondaryContainer = ink,
        tertiary = accent, onTertiary = background, inversePrimary = background,
        surface = background, onSurface = ink, onBackground = ink, surfaceVariant = card,
        onSurfaceVariant = if (amber) Color(0xffd9c6b3) else Color(0xffbfd1e2)), content = content)
}

class Home : ComponentActivity() {
    private val connection by lazy { Intent(this, Connection::class.java) }
    private val worker = Executors.newSingleThreadExecutor()
    private val guide by lazy { BackgroundGuide(this) }
    private var battery by mutableStateOf("")
    private var paired by mutableStateOf(false)
    private var busy by mutableStateOf(false)
    private var feedback by mutableStateOf("")
    private var offer by mutableStateOf<Offer?>(null)
    private var generation by mutableIntStateOf(0)
    private var scanning by mutableStateOf(false)
    private var expanded by mutableStateOf(false)
    private var destination by mutableStateOf<String?>(null)

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        destination = intent.action
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) destination = intent.action
        paired = prefs().contains("device")
        setContent {
            InstallPrompt(this)
            var amber by remember { mutableStateOf(prefs().getBoolean("amber", false)) }
            val toggle = {
                amber = !amber
                prefs().edit().putBoolean("amber", amber).apply()
                Widgets.refresh(applicationContext)
            }
            MarvinTheme(amber) {
                Surface(Modifier.fillMaxSize()) {
                    Box(Modifier.safeDrawingPadding(), contentAlignment = Alignment.TopCenter) {
                        if (paired) {
                            val state by live.collectAsState()
                            LaunchedEffect(state.online) {
                                if (!television && state.online && !isFinishing && !isDestroyed) guide.offer()
                            }
                            var pet by remember { mutableStateOf(Residents.resolve(prefs().getString(PET_KEY, null))) }
                            val settings = @Composable {
                                PortalButton(state)
                                Heading("Оформление")
                                OutlinedButton(onClick = toggle) {
                                    Text(if (amber) "Сменить на MARVIN" else "Сменить на COVAS")
                                }
                                CharacterSetting(amber) {
                                    pet = it
                                    prefs().edit().putString(PET_KEY, it.id).apply()
                                    Widgets.refresh(applicationContext)
                                }
                                UpdatePanel(full = true)
                                Settings()
                            }
                            CompositionLocalProvider(LocalPet provides pet) {
                                if (television) TelevisionHome(amber, state, settings)
                                else Dashboard(amber, state, generation, destination, { destination = null }, settings)
                            }
                        } else {
                            Column(Modifier.widthIn(max = 610.dp).fillMaxWidth()
                                .verticalScroll(rememberScrollState()).imePadding().padding(20.dp),
                                verticalArrangement = Arrangement.spacedBy(18.dp)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Brand(amber)
                                    Spacer(Modifier.weight(1f))
                                    TextButton(onClick = toggle) { Text("Сменить тему") }
                                }
                                UpdatePanel(full = false)
                                Pairing()
                            }
                        }
                    }
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        Controls.visible = true
        Updates.check(applicationContext)
        generation++
        battery = guide.status()
        paired = prefs().contains("device")
        if (paired && !live.value.online) resumeLink()
    }

    override fun onPause() {
        scanning = false
        Controls.visible = false
        super.onPause()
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
                if (television) "Проверьте домашнюю сеть и приглашение, затем повторите поиск."
                else "Не удалось найти сервер. Попробуйте ссылку из приглашения."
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
        val kind = if (television) "tv" else if (resources.configuration.smallestScreenWidthDp >= 600) "tablet" else "phone"
        invite.pair(this, name.trim(), code, kind)
        prefs().edit().putBoolean("enabled", true).apply()
    }

    @Composable
    private fun Pairing() {
        var name by remember { mutableStateOf(if (television) "Телевизор" else Build.MODEL.take(48)) }
        var link by remember { mutableStateOf("") }
        var code by remember { mutableStateOf("") }
        var scanned by remember { mutableStateOf<Pair<Offer, String>?>(null) }
        var denied by remember { mutableStateOf(false) }
        var invalidImage by remember { mutableStateOf(false) }
        var unavailable by remember { mutableStateOf(false) }
        val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { allowed ->
            denied = !allowed
            scanning = allowed
        }
        val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
            if (uri != null) work {
                val result = runCatching { Offer.link(readQr(uri)) }.getOrNull()
                runOnUiThread {
                    if (!isDestroyed && !isFinishing && !paired) {
                        unavailable = false
                        denied = false
                        scanned = result
                        invalidImage = result == null
                    }
                }
            }
        }
        Heading(if (television) "Подключить телевизор" else "Подключить устройство")
        if (television) Text("Выберите общее устройство на сервере и подготовьте код из 6 цифр.",
            color = MaterialTheme.colorScheme.primary)
        Text("Создайте приглашение на своём Marvin Server. Подключайтесь только к знакомому серверу. Он сможет читать сведения об устройстве, заряде, памяти, хранилище и типе сети.")
        OutlinedTextField(name, { name = it.take(48) }, Modifier.fillMaxWidth(), enabled = !busy,
            label = { Text("Имя устройства") }, singleLine = true)
        val ready = !busy && name.isNotBlank()
        if (!television) Panel(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("Приглашение", style = MaterialTheme.typography.titleLarge)
                Button(enabled = ready, modifier = Modifier.fillMaxWidth(), onClick = {
                    feedback = ""
                    unavailable = false
                    invalidImage = false
                    denied = false
                    if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
                        scanning = true
                    else askCamera.launch(Manifest.permission.CAMERA)
                }) { Text("Сканировать QR-код") }
                if (denied) {
                    Text("Для сканирования разрешите доступ к камере или выберите снимок.")
                    TextButton(onClick = {
                        startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))
                    }) { Text("Открыть настройки Marvin") }
                }
                if (unavailable) Text("Камера недоступна. Закройте другие приложения камеры или выберите снимок.")
                OutlinedButton(enabled = ready, modifier = Modifier.fillMaxWidth(),
                    onClick = { pick.launch(arrayOf("image/*")) }) { Text("Выбрать снимок QR-кода") }
                if (invalidImage) Text("На снимке не найден QR-код приглашения Marvin. Выберите другое изображение.",
                    color = MaterialTheme.colorScheme.error)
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
            }
        }
        if (scanning) {
            var started by remember { mutableStateOf(false) }
            AlertDialog(onDismissRequest = { scanning = false }, title = { Text("Код приглашения") },
                text = {
                    Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                        Text(if (started) "Наведите камеру на QR-код Marvin Server" else "Открываем камеру…")
                        val shape = MaterialTheme.shapes.large
                        AndroidView(factory = { context ->
                            QrCamera(context, { started = true }) { value ->
                                if (scanning) {
                                    scanning = false
                                    unavailable = value == null
                                    scanned = value
                                }
                            }
                        }, modifier = Modifier.fillMaxWidth().aspectRatio(1f).clip(shape)
                            .border(2.dp, MaterialTheme.colorScheme.primary, shape),
                            onReset = null, onRelease = { it.releaseCamera() })
                        Text("Поместите код целиком в рамку. Кадры обрабатываются на устройстве.",
                            style = MaterialTheme.typography.bodySmall)
                    }
                }, confirmButton = { TextButton(onClick = { scanning = false }) { Text("Отмена") } })
        }
        scanned?.let { (invite, value) ->
            AlertDialog(onDismissRequest = { scanned = null }, title = { Text("Подключить устройство?") },
                text = { Text("Сверьте адрес и начало отпечатка на странице сервера.\n\n" +
                    invite.target.host + " · " + invite.target.pin.take(16)) },
                confirmButton = { Button(enabled = ready, onClick = {
                    scanned = null
                    work { join(invite, name, value) }
                }) { Text("Подключить") } },
                dismissButton = { TextButton(onClick = { scanned = null }) { Text("Отмена") } })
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
    private fun Settings() {
        if (!television) {
            Rule()
            Heading("Работа в фоне")
            Text(battery)
            OutlinedButton(onClick = { guide.show() }) { Text("Настроить работу в фоне") }
            if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
                TextButton(onClick = { ask.launch(Manifest.permission.POST_NOTIFICATIONS) }) { Text("Показывать состояние в уведомлениях") }
            }
        }
        Rule()
        Heading("Подключение")
        val store = remember { prefs() }
        var enabled by remember { mutableStateOf(store.getBoolean("enabled", false)) }
        DisposableEffect(store) {
            val listener = SharedPreferences.OnSharedPreferenceChangeListener { source, field ->
                if (field == "enabled" || field == null) enabled = source.getBoolean("enabled", false)
            }
            store.registerOnSharedPreferenceChangeListener(listener)
            onDispose { store.unregisterOnSharedPreferenceChangeListener(listener) }
        }
        Button(onClick = {
            val enable = !prefs().getBoolean("enabled", false)
            prefs().edit().putBoolean("enabled", enable).apply()
            if (enable) resumeLink() else {
                stopService(connection)
                live.value = Live("Связь остановлена")
            }
        }) { Text(if (enabled) "Остановить связь" else "Возобновить связь") }
        TextButton(onClick = { expanded = true }) { Text("Забыть подключение", color = MaterialTheme.colorScheme.error) }
        if (expanded) AlertDialog(onDismissRequest = { expanded = false },
            title = { Text("Удалить ключ на этом устройстве?") },
            text = { Text("История ответов на устройстве удалится. Для повторного подключения понадобится приглашение. Удалите прежнюю запись и на сервере.") },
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
                    Widgets.refresh(applicationContext)
                    worker.execute {
                        try { Inbox.bind(applicationContext, "") }
                        finally { if (device != null) Keys.remove(device) }
                    }
                }) { Text("Удалить ключ") }
            })
    }
}
