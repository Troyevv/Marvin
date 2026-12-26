package dev.marvin.app

import android.accessibilityservice.AccessibilityService
import android.app.KeyguardManager
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.PowerManager
import android.os.SystemClock
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch

internal fun Context.canNavigate(pkg: String): Boolean {
    if (pkg == packageName || pkg == "android" || pkg == "com.android.systemui" ||
        pkg.endsWith(".permissioncontroller") || pkg.endsWith(".packageinstaller") || pkg == "com.android.settings" ||
        pkg == Intent(android.provider.Settings.ACTION_SETTINGS).resolveActivity(packageManager)?.packageName ||
        pkg == Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME).resolveActivity(packageManager)?.packageName)
        return false
    return runCatching { packageManager.getApplicationInfo(pkg, 0).uid >= android.os.Process.FIRST_APPLICATION_UID }
        .getOrDefault(false)
}

/** A local, visible navigation control. No gestures, screenshots, clicks or text access. */
class AppNavigation : AccessibilityService() {
    internal companion object {
        val connected = kotlinx.coroutines.flow.MutableStateFlow(false)
        @Volatile var live: AppNavigation? = null
            private set
    }

    private val ui = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private data class Indicator(val key: String, val pkg: String, val window: Int, val prompt: Command?, val view: View)
    @Volatile private var indicator: Indicator? = null

    override fun onServiceConnected() {
        live = this
        connected.value = true
        ui.launch { Controls.state.collect { refresh() } }
    }

    override fun onUnbind(intent: Intent?): Boolean {
        disconnect()
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        disconnect()
        super.onDestroy()
    }

    private fun disconnect() {
        if (live === this) {
            live = null
            connected.value = false
            Controls.withdraw(this, Controls.state.value.key, NAVIGATE)
        }
        ui.cancel()
        hide()
    }

    override fun onInterrupt() {
        Controls.withdraw(this, Controls.state.value.key, NAVIGATE)
        hide()
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) { refresh() }

    // Reject the keyboard, multiple windows, PiP and system dialogs. Never export window data.
    private fun current(): AccessibilityNodeInfo? {
        if (live !== this || !getSystemService(PowerManager::class.java).isInteractive ||
            getSystemService(KeyguardManager::class.java).isKeyguardLocked) return null
        val list = windows
        if (list.any { it.type == AccessibilityWindowInfo.TYPE_INPUT_METHOD || it.isInPictureInPictureMode }) return null
        val app = list.singleOrNull { it.type == AccessibilityWindowInfo.TYPE_APPLICATION } ?: return null
        if (!app.isFocused || !app.isActive) return null
        return app.root?.takeIf { it.isVisibleToUser && it.windowId == app.id }
    }

    internal fun windowId(pkg: String) = current()?.takeIf { it.packageName?.toString() == pkg }?.windowId

    private fun hide() {
        val old = indicator ?: return
        indicator = null
        runCatching { getSystemService(WindowManager::class.java).removeViewImmediate(old.view) }
    }

    private fun refresh() {
        val state = Controls.state.value.expire(SystemClock.elapsedRealtime())
        val pending = state.pending?.takeIf { it.plan.tool == NAVIGATE && !it.delegated }
        if (!state.enabled || (NAVIGATE !in state.actions && pending == null) ||
            state.key != Inbox.state.value.scope || !AppTools.sharing(this, state.key)) return hide()
        runCatching {
            val root = current() ?: return hide()
            val pkg = root.packageName?.toString() ?: return hide()
            val stamp = state.apps[pkg] ?: return hide()
            if (!canNavigate(pkg) || packageManager.getPackageInfo(pkg, 0).lastUpdateTime != stamp) return hide()
            if (pending != null && (pending.plan.target != pkg || pending.plan.window != root.windowId)) return hide()
            val shown = indicator
            if (shown != null && shown.key == state.key && shown.pkg == pkg && shown.window == root.windowId &&
                shown.prompt == pending) return
            hide()
            val view = badge(state.key, pending)
            val layout = WindowManager.LayoutParams(WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.WRAP_CONTENT, WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                PixelFormat.TRANSLUCENT).apply {
                gravity = Gravity.TOP or Gravity.END
                x = dp(8)
                y = dp(8)
            }
            getSystemService(WindowManager::class.java).addView(view, layout)
            indicator = Indicator(state.key, pkg, root.windowId, pending, view)
        }.onFailure { hide() }
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    private fun badge(key: String, prompt: Command?): LinearLayout {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(16).toFloat()
                setColor(Color.rgb(20, 28, 38))
                setStroke(dp(1), Color.rgb(122, 219, 246))
            }
            setPadding(dp(6), dp(2), dp(6), dp(2))
        }
        fun button(label: String, click: () -> Unit) {
            box.addView(Button(this).apply {
                text = label
                isAllCaps = false
                filterTouchesWhenObscured = true
                setTextColor(Color.rgb(144, 226, 255))
                setBackgroundColor(Color.TRANSPARENT)
                setOnClickListener { if (indicator?.view === box) click() }
            })
        }
        if (prompt == null) {
            button("Marvin · Стоп") { Controls.stopFromIndicator(this, key) }
        } else {
            box.addView(TextView(this).apply {
                text = getString(R.string.navigation_request, navigationActions.getValue(prompt.plan.action))
                setTextColor(Color.WHITE)
                setPadding(dp(12), dp(8), dp(12), dp(4))
            })
            if (prompt.result.status == APPROVAL) {
                button("Разрешить один раз") { Controls.navigationChoice(this, prompt, true) }
                button("Отклонить") { Controls.navigationChoice(this, prompt, false) }
            } else button("Отменить") { Controls.withdraw(this, key, NAVIGATE) }
        }
        return box
    }

    // Only a unique, visible, non-editable scroll area can receive a single page step.
    private fun scrollTarget(root: AccessibilityNodeInfo, pkg: String, action: Int): AccessibilityNodeInfo? {
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        var budget = 180
        var target: AccessibilityNodeInfo? = null
        while (queue.isNotEmpty()) {
            val node = queue.removeFirst()
            if (!node.isVisibleToUser || node.isEditable || node.isPassword ||
                node.windowId != root.windowId || node.packageName?.toString() != pkg) continue
            // Android can cache the top-of-list actions after a successful page down.
            // Re-read scrollable nodes, including visibility, before deciding the next direction.
            if (node.isScrollable && !node.refresh()) return null
            if (node.isScrollable && node.isEnabled && node.isVisibleToUser && !node.isEditable && !node.isPassword &&
                node.packageName?.toString() == pkg && node.windowId == root.windowId &&
                node.actionList.any { it.id == action }) {
                if (target != null) return null
                target = node
            }
            val count = node.childCount
            budget -= count
            if (budget < 0) return null
            for (index in 0 until count) node.getChild(index)?.let { queue.add(it) }
        }
        return target
    }

    internal fun perform(plan: ControlPlan, valid: () -> Boolean): ControlResult {
        fun blocked() = ControlResult("cancelled", "window_changed")
        val badge = indicator ?: return blocked()
        if (badge.pkg != plan.target || badge.window != plan.window || badge.key != Controls.state.value.key ||
            !badge.view.isShown || badge.view.windowVisibility != View.VISIBLE ||
            !canNavigate(plan.target) || packageManager.getPackageInfo(plan.target, 0).lastUpdateTime != plan.installed)
            return blocked()
        val root = current() ?: return blocked()
        if (root.windowId != plan.window || root.packageName?.toString() != plan.target) return blocked()
        val scroll = when (plan.action) {
            "scroll_down" -> AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
            "scroll_up" -> AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
            else -> null
        }
        val target = if (scroll != null) scrollTarget(root, plan.target, scroll)
            ?: return ControlResult("failed", "scroll_unavailable") else null
        if (indicator !== badge || !valid() || windowId(plan.target) != plan.window) return blocked()
        val sent = when (plan.action) {
            "home" -> performGlobalAction(GLOBAL_ACTION_HOME)
            "back" -> performGlobalAction(GLOBAL_ACTION_BACK)
            else -> target != null && scroll != null && target.performAction(scroll)
        }
        return if (sent) ControlResult("submitted", "display_unverified") else ControlResult("failed", "android_denied")
    }
}
