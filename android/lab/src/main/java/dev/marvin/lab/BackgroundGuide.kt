package dev.marvin.lab

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import android.widget.Toast

/** Android reports its own power policy, not the vendor's separate app sleep list. */
class BackgroundGuide(private val screen: Activity) {
    private val prefs = screen.getSharedPreferences("background", Activity.MODE_PRIVATE)
    private val samsung = Build.MANUFACTURER.equals("samsung", ignoreCase = true)
    private val tv = screen.packageManager.hasSystemFeature(PackageManager.FEATURE_LEANBACK)
    private val exempt: Boolean
        get() = screen.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(screen.packageName)

    fun status() = when {
        exempt -> "Android разрешает работу без оптимизации батареи."
        else -> "Android может ограничивать связь при выключенном экране."
    }

    fun offer() {
        if (!tv && !prefs.getBoolean("offered", false) && (samsung || !exempt)) {
            show()
            prefs.edit().putBoolean("offered", true).apply()
        }
    }

    fun show() {
        val app = screen.applicationInfo.loadLabel(screen.packageManager)
        val steps = when {
            samsung -> "Откройте «Батарея» → «Не ограничено». В настройках батареи Samsung также проверьте " +
                "«Ограничения в фоновом режиме». Уберите $app из списков сна и глубокого сна. " +
                "Если доступен список исключений, добавьте туда $app."
            else -> "Выберите «Все приложения», найдите $app и отключите для него оптимизацию батареи."
        }
        AlertDialog.Builder(screen)
            .setTitle("Разрешить работу в фоне?")
            .setMessage(status() + "\n\n" + steps + "\n\nТак связь с сервером будет стабильнее. " +
                "Заряд может расходоваться быстрее. Настройку можно изменить позже.")
            .setNegativeButton("Позже", null)
            .setPositiveButton("Открыть настройки") { _, _ -> settings() }
            .show()
    }

    private fun settings() {
        val app = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + screen.packageName))
        val battery = Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)
        for (intent in if (samsung) listOf(app, battery) else listOf(battery, app)) {
            try {
                screen.startActivity(intent)
                return
            } catch (_: ActivityNotFoundException) {
                continue
            } catch (_: SecurityException) {
                continue
            }
        }
        Toast.makeText(screen, "Откройте настройки батареи вручную.", Toast.LENGTH_LONG).show()
    }
}
