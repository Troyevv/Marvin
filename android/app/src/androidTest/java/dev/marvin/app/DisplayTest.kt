package dev.marvin.app

import android.app.Instrumentation
import android.content.Intent
import android.graphics.Bitmap
import android.view.KeyEvent
import android.view.accessibility.AccessibilityNodeInfo
import java.io.File

private fun AccessibilityNodeInfo.labels(): List<String> = buildList {
    text?.let { add(it.toString()) }
    contentDescription?.let { add(it.toString()) }
    repeat(childCount) { index -> getChild(index)?.let { addAll(it.labels()) } }
}

internal fun Instrumentation.checkDisplay(mode: String) {
    val context = targetContext
    val reduced = mode == "reduced"
    val activity = startActivitySync(Intent(context, DisplayLab::class.java)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra("amber", reduced))
    fun waitFor(label: String): List<String> {
        var labels = emptyList<String>()
        repeat(40) {
            Thread.sleep(150)
            labels = uiAutomation.rootInActiveWindow?.labels().orEmpty()
            if (label in labels) return labels
        }
        error("Missing $label on the test display. Visible labels $labels")
    }
    fun capture(name: String): Bitmap {
        val image = checkNotNull(uiAutomation.takeScreenshot())
        check(image.width > image.height) { "Expected landscape display" }
        File(context.cacheDir, "$name.png").outputStream().use {
            check(image.compress(Bitmap.CompressFormat.PNG, 100, it))
        }
        return Bitmap.createBitmap(image, image.width * 2 / 3, image.height / 5,
            image.width / 4, image.height / 5)
    }
    try {
        val labels = waitFor("Общие устройства")
        check("Телевизор" in labels && "Личный телефон" !in labels && "Брифинг Dot" !in labels)
        Thread.sleep(900)
        val name = if (reduced) "covas-tv" else "marvin-tv"
        val first = capture(name)
        Thread.sleep(780)
        val next = capture("$name-next")
        check(first.sameAs(next) == reduced) { "Unexpected Dot motion in $mode" }
        sendKeyDownUpSync(KeyEvent.KEYCODE_DPAD_RIGHT)
        waitFor("37%")
        capture("$name-focus")
        sendKeyDownUpSync(KeyEvent.KEYCODE_DPAD_CENTER)
        waitFor("Готово")
        sendKeyDownUpSync(KeyEvent.KEYCODE_BACK)
        waitFor("Общие устройства")
        sendKeyDownUpSync(KeyEvent.KEYCODE_DPAD_UP)
        sendKeyDownUpSync(KeyEvent.KEYCODE_DPAD_CENTER)
        waitFor("К устройствам")
        sendKeyDownUpSync(KeyEvent.KEYCODE_BACK)
        waitFor("Общие устройства")
    } finally {
        runOnMainSync { activity.finish() }
    }
}
