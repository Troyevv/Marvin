package dev.marvin.app

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.net.Uri
import android.util.Base64
import androidx.activity.ComponentActivity
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.SecureFlagPolicy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

internal class SharedImage(val bitmap: Bitmap, val encoded: String)

internal fun Context.selectedImage(uri: Uri): SharedImage {
    require(uri.scheme == "content")
    val source = ImageDecoder.createSource(contentResolver, uri)
    val pixels = ImageDecoder.decodeBitmap(source) { decoder, info, _ ->
        val (w, h) = info.size.let { it.width to it.height }
        require(w in 1..8192 && h in 1..8192 && !info.isAnimated)
        val side = maxOf(w, h)
        if (side > 2048) decoder.setTargetSize(maxOf(1, w * 2048 / side), maxOf(1, h * 2048 / side))
        decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
    }
    // Send only the re-encoded preview, never the source URI or the original metadata.
    val bytes = ByteArrayOutputStream().use {
        check(pixels.compress(Bitmap.CompressFormat.JPEG, 90, it))
        require(it.size() in 1..1200000)
        it.toByteArray()
    }
    return SharedImage(requireNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size)),
        Base64.encodeToString(bytes, Base64.NO_WRAP))
}

@Composable
internal fun ShareNotice(input: PersonalInput) {
    Text("Сверьте код в чате · " + input.code, color = MaterialTheme.colorScheme.primary,
        style = MaterialTheme.typography.titleMedium)
    Text("Получить фрагмент можно один раз по ключу запроса. " +
        "Не передавайте пароли, коды входа и чужие данные.",
        style = MaterialTheme.typography.bodyMedium)
}

@Composable
internal fun FragmentCard(value: String) {
    Surface(Modifier.fillMaxWidth(), shape = MaterialTheme.shapes.medium, color = MaterialTheme.colorScheme.primary.copy(alpha = .09f)) {
        Text(value, Modifier.padding(14.dp))
    }
}

@Composable
private fun ImageSelection(host: ComponentActivity, send: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    var loading by remember { mutableStateOf(false) }
    var item by remember { mutableStateOf<SharedImage?>(null) }
    var error by remember { mutableStateOf(false) }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            loading = true
            scope.launch {
                item = withContext(Dispatchers.IO) {
                    try { host.selectedImage(uri) } catch (_: Exception) { null }
                }
                loading = false
                error = item == null
            }
        }
    }
    if (loading) LinearProgressIndicator(Modifier.fillMaxWidth())
    if (error) Text("Снимок недоступен или слишком большой. Выберите другой или обрежьте его.",
        color = MaterialTheme.colorScheme.error)
    item?.let { image ->
        val bitmap = image.bitmap
        Image(bitmap.asImageBitmap(), "Снимок для передачи", Modifier.fillMaxWidth().heightIn(max = 440.dp))
        Text("JPEG · ${bitmap.width} × ${bitmap.height} · без исходных метаданных",
            style = MaterialTheme.typography.bodySmall)
        Button(onClick = { send(image.encoded) }, modifier = Modifier.fillMaxWidth()) { Text("Передать один раз") }
    }
    OutlinedButton(onClick = {
        item = null
        error = false
        try { picker.launch(arrayOf("image/*")) } catch (_: android.content.ActivityNotFoundException) { error = true }
    }, enabled = !loading, modifier = Modifier.fillMaxWidth()) {
        Text(if (item == null) "Выбрать снимок" else "Выбрать другой")
    }
}

@Composable
private fun DraftPreview(tool: String, data: PersonalInput, submit: () -> Unit) {
    if (data.title.isNotEmpty()) Text(data.title, style = MaterialTheme.typography.titleMedium)
    if (tool == DRAFT_EVENT) {
        val format = DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm:ss XXX").withZone(ZoneId.systemDefault())
        Text(format.format(Instant.ofEpochMilli(data.start)) + " —\n" + format.format(Instant.ofEpochMilli(data.end)))
        if (data.location.isNotEmpty()) Text(data.location)
    }
    if (data.text.isNotEmpty()) FragmentCard(data.text)
    Text(when (tool) {
        INSERT_TEXT -> "В нужном поле выделите текст и нажмите «Marvin» в меню выделения. " +
            "Вы сможете заменить фрагмент или вставить текст после него."
        DRAFT_SMS -> "Выберите получателя и отправьте сообщение в приложении SMS."
        CREATE_NOTE -> "Выбранное приложение может сразу сохранить заметку."
        else -> "Проверьте время в календаре и сохраните событие."
    })
    Button(onClick = submit, modifier = Modifier.fillMaxWidth()) {
        Text(when (tool) {
            INSERT_TEXT -> "Свернуть Marvin"
            CREATE_NOTE -> "Передать в заметки"
            else -> "Открыть редактор"
        })
    }
}

@Composable
internal fun PersonalPreview(cmd: Command) {
    val host = LocalActivity.current as ComponentActivity
    val plan = cmd.plan
    val input = requireNotNull(plan.personal)
    val ready = cmd.result.status == READY
    var error by remember { mutableStateOf(false) }
    fun deny() { Controls.personalChoice(host, cmd, "deny") }
    Dialog(onDismissRequest = { deny() }, properties = DialogProperties(
        dismissOnClickOutside = false, securePolicy = SecureFlagPolicy.SecureOn)) {
        Surface(shape = MaterialTheme.shapes.extraLarge, color = MaterialTheme.colorScheme.surfaceContainerHigh) {
            Column(Modifier.fillMaxWidth().padding(20.dp)) {
                Text("ChatGPT · " + remaining(cmd.until), color = MaterialTheme.colorScheme.primary,
                    style = MaterialTheme.typography.labelLarge)
                Text(if (ready) "Ожидает получения" else plan.title, Modifier.padding(vertical = 10.dp),
                    style = MaterialTheme.typography.headlineSmall)
                Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    when {
                        ready -> Text("Код " + input.code + ". Пока фрагмент не получен, передачу можно отозвать.")
                        plan.tool == REQUEST_SHARE -> {
                            ShareNotice(input)
                            if (plan.target == "image") ImageSelection(host) {
                                error = !Controls.personalChoice(host, cmd, "image", it)
                            } else {
                                Text("Выделите фрагмент в приложении и нажмите «Marvin» или «Поделиться» → «Marvin». " +
                                    "Перед передачей вы увидите весь текст.")
                                Button(onClick = { host.moveTaskToBack(true) }, modifier = Modifier.fillMaxWidth()) {
                                    Text("Свернуть Marvin")
                                }
                            }
                        }
                        else -> DraftPreview(plan.tool, input) {
                            if (plan.tool == INSERT_TEXT) host.moveTaskToBack(true)
                            else error = !Controls.personalChoice(host, cmd, "editor") {
                                host.startActivity(plan.draftIntent())
                            }
                        }
                    }
                    if (error) Text("Не удалось выполнить действие. Проверьте срок запроса и наличие подходящего приложения.",
                        color = MaterialTheme.colorScheme.error)
                }
                TextButton(onClick = { deny() }, modifier = Modifier.fillMaxWidth()) {
                    Text(if (ready) "Отозвать" else "Отклонить")
                }
            }
        }
    }
}
