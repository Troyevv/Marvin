package dev.marvin.app

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.text.format.Formatter
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import java.io.File

class UpdateProvider : FileProvider()

internal data class UpdateState(
    val release: Release? = null, val status: String = "", val checking: Boolean = false,
    val percent: Int? = null, val pending: File? = null
)

// UI and service share a single check/download. No work on the link or transfer thread.
internal object Updates {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    val state = MutableStateFlow(UpdateState())
    private var next = 0L
    private var announced = 0

    fun check(app: Context, manual: Boolean = false) {
        val old = state.value
        if (old.checking || old.percent != null || old.pending != null) return
        val now = android.os.SystemClock.elapsedRealtime()
        if (!manual && (BuildConfig.BUILD_TYPE != "home" || now < next)) return
        next = now + 6 * 60 * 60 * 1000L
        state.value = old.copy(checking = true, status = "Ищем обновления…")
        scope.launch {
            val release = try {
                withContext(Dispatchers.IO) {
                    val dir = File(app.cacheDir, "marvin-update")
                    dir.listFiles()?.filter { it.name.matches(Regex("Marvin-[0-9]+[.]apk")) }
                        ?.filter { it.nameWithoutExtension.substringAfter('-').toIntOrNull()?.let { code ->
                            code <= BuildConfig.VERSION_CODE } == true }?.forEach { it.delete() }
                    latestRelease(BuildConfig.VERSION_CODE)
                }
            } catch (_: Exception) {
                next = now + 15 * 60 * 1000L
                state.value = old.copy(status = "Не удалось проверить GitHub. Повторите позже.")
                return@launch
            }
            state.value = UpdateState(release, if (release == null) "Установлена последняя версия" else "")
            if (release != null && release.code != announced) {
                runCatching { announce(app, release) }
            }
        }
    }

    private fun announce(app: Context, release: Release) {
        if (Build.VERSION.SDK_INT >= 33 &&
            app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        val manager = app.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel("updates", "Обновления Marvin", NotificationManager.IMPORTANCE_DEFAULT))
        val intent = Intent(app, Home::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val open = PendingIntent.getActivity(app, 3, intent, PendingIntent.FLAG_IMMUTABLE)
        manager.notify(3, Notification.Builder(app, "updates").setSmallIcon(android.R.drawable.stat_sys_download_done)
            .setContentTitle("Доступен Marvin " + release.version)
            .setContentText("Откройте приложение, чтобы обновить его").setAutoCancel(true)
            .setOnlyAlertOnce(true).setContentIntent(open).build())
        announced = release.code
    }

    fun busy(): Boolean {
        val files = live.value.files?.state?.value ?: return false
        return files.busy || files.incoming != null || files.selected != null
    }

    fun start(app: Context) {
        val old = state.value
        val release = old.release ?: return
        if (old.percent != null || old.checking || old.pending != null) return
        if (busy()) return message("Сначала завершите передачу файла.")
        state.value = old.copy(percent = 0, status = "")
        scope.launch {
            val file = try {
                withContext(Dispatchers.IO) {
                    app.download(release) { value -> state.value = old.copy(status = "", percent = value) }
                }
            } catch (_: IllegalArgumentException) {
                message("Не совпала версия или подпись APK. Установка остановлена.")
                return@launch
            } catch (_: Exception) {
                message("Загрузка не завершена. Проверьте сеть и свободное место.")
                return@launch
            }
            state.value = UpdateState(release, pending = file)
        }
    }

    fun message(text: String) {
        state.value = UpdateState(state.value.release, status = text)
    }
}

@Composable
internal fun InstallPrompt(home: Home) {
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (home.packageManager.canRequestPackageInstalls()) Updates.start(home.applicationContext)
        else Updates.message("Для установки разрешите обновления из Marvin в настройках Android.")
    }
    LaunchedEffect(home) {
        home.lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            Updates.state.collect { state ->
                val file = state.pending ?: return@collect
                if (Updates.state.value !== state) return@collect
                if (Updates.busy()) {
                    Updates.message("Файл обновления готов. Завершите передачу и нажмите «Обновить».")
                    return@collect
                }
                try {
                    if (!home.packageManager.canRequestPackageInstalls()) {
                        Updates.message("Разрешите установку из Marvin и вернитесь в приложение.")
                        permission.launch(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            Uri.parse("package:" + home.packageName)))
                    } else {
                        val uri = FileProvider.getUriForFile(home, home.packageName + ".updates", file)
                        Updates.message("Подтвердите обновление в Android. Если отменили, можно попробовать снова.")
                        home.startActivity(Intent(Intent.ACTION_VIEW)
                            .setDataAndType(uri, "application/vnd.android.package-archive")
                            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
                    }
                } catch (_: Exception) {
                    Updates.message("Не удалось открыть установщик Android. Проверьте разрешение на установку приложений.")
                }
            }
        }
    }
}

@Composable
internal fun UpdatePanel(full: Boolean) {
    val context = LocalContext.current.applicationContext
    val state by Updates.state.collectAsState()
    val release = state.release
    if (!full && release == null) return
    Card(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
        Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Marvin " + BuildConfig.VERSION_NAME, style = MaterialTheme.typography.titleMedium)
            if (release != null) Text("Доступна версия " + release.version + " · " +
                Formatter.formatFileSize(context, release.size), color = MaterialTheme.colorScheme.primary)
            if (state.status.isNotBlank()) Text(state.status)
            val percent = state.percent
            if (percent != null) {
                LinearProgressIndicator(progress = { percent / 100f }, modifier = Modifier.fillMaxWidth())
                Text(if (percent == 100) "Проверяем подпись…" else "Загрузка · $percent%")
            } else if (release != null) {
                Button(enabled = !state.checking && state.pending == null, onClick = { Updates.start(context) }) {
                    Text("Обновить")
                }
            } else if (full) {
                TextButton(enabled = !state.checking, onClick = { Updates.check(context, manual = true) }) {
                    Text("Проверить обновления")
                }
            }
        }
    }
}
