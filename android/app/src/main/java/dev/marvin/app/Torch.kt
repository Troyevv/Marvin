package dev.marvin.app

import android.content.Context
import android.content.pm.PackageManager
import android.hardware.camera2.CameraAccessException
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.os.Handler
import android.os.Looper
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

internal fun Context.hasFlash() = packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_FLASH)

// Called on the authenticated channel worker. Android dispatches torch state on the main looper.
internal fun Context.setFlashlight(enabled: Boolean, valid: () -> Boolean): ControlResult {
    val manager = getSystemService(CameraManager::class.java)
    return try {
        val camera = manager.cameraIdList.firstOrNull {
            val info = manager.getCameraCharacteristics(it)
            info.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true &&
                info.get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_BACK
        } ?: return ControlResult("failed", "no_flash")
        val matched = CountDownLatch(1)
        val callback = object : CameraManager.TorchCallback() {
            override fun onTorchModeChanged(cameraId: String, on: Boolean) {
                if (cameraId == camera && on == enabled) matched.countDown()
            }
        }
        if (!valid()) return ControlResult("cancelled", "access_ended")
        manager.setTorchMode(camera, enabled)
        manager.registerTorchCallback(callback, Handler(Looper.getMainLooper()))
        try {
            if (matched.await(1, TimeUnit.SECONDS)) ControlResult("succeeded", if (enabled) "torch_on" else "torch_off")
            else ControlResult("needs_review", "torch_unconfirmed")
        } finally {
            manager.unregisterTorchCallback(callback)
        }
    } catch (e: CameraAccessException) {
        val busy = e.reason == CameraAccessException.CAMERA_IN_USE || e.reason == CameraAccessException.MAX_CAMERAS_IN_USE
        ControlResult("failed", if (busy) "camera_busy" else "torch_unavailable")
    }
}
