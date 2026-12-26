package dev.marvin.app

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.ImageFormat
import android.graphics.Matrix
import android.graphics.SurfaceTexture
import android.hardware.camera2.*
import android.hardware.camera2.params.OutputConfiguration
import android.hardware.camera2.params.SessionConfiguration
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.view.Surface
import android.view.TextureView
import com.google.zxing.BinaryBitmap
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader

internal fun invitationFromFrame(bytes: ByteArray, stride: Int, width: Int, height: Int): Pair<Offer, String>? =
    runCatching {
        require(stride >= width && bytes.size >= (height - 1) * stride + width)
        val side = minOf(width, height)
        val y = PlanarYUVLuminanceSource(bytes, stride, height, (width - side) / 2, (height - side) / 2,
            side, side, false)
        val text = QRCodeReader().decode(BinaryBitmap(HybridBinarizer(y))).text
        Offer.link(text).also { require(it.second.matches(Regex("[0-9]{6}"))) }
    }.getOrNull()

/** One visible scanner. Frames stay in memory and only the parsed invitation leaves the decoder. */
internal class QrCamera(context: Context, private val ready: () -> Unit,
                        private val result: (Pair<Offer, String>?) -> Unit) :
    TextureView(context), TextureView.SurfaceTextureListener {
    private val worker = HandlerThread("Marvin QR")
    private var device: CameraDevice? = null
    private var preview: Surface? = null
    private var frames: ImageReader? = null
    private var session: CameraCaptureSession? = null
    private var aspect = 1f
    private var last = 0L
    @Volatile private var closed = false
    private var started = false
    private val timeout = Runnable { if (!started) complete(null) }

    init { surfaceTextureListener = this }

    private fun complete(invite: Pair<Offer, String>?) {
        if (closed) return
        releaseCamera()
        result(invite)
    }

    fun releaseCamera() {
        if (closed) return
        closed = true
        removeCallbacks(timeout)
        session?.close()
        device?.close()
        preview?.release()
        val reader = frames
        if (worker.isAlive) {
            Handler(worker.looper).post { reader?.close() }
            worker.quitSafely()
        } else reader?.close()
    }

    private fun transform(w: Int, h: Int) {
        val angle = (display?.rotation ?: 0) * 90f
        val ratio = w.toFloat() / h / aspect
        setTransform(Matrix().apply {
            setScale(maxOf(1f, 1f / ratio), maxOf(1f, ratio), w / 2f, h / 2f)
            postRotate(-angle, w / 2f, h / 2f)
        })
    }

    override fun onSurfaceTextureAvailable(texture: SurfaceTexture, width: Int, height: Int) {
        if (closed) return
        if (context.checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED)
            return complete(null)
        postDelayed(timeout, 10000)
        runCatching {
            val manager = context.getSystemService(CameraManager::class.java)
            val cameras = manager.cameraIdList.map { it to manager.getCameraCharacteristics(it) }
            val (id, info) = cameras.firstOrNull { it.second[CameraCharacteristics.LENS_FACING] ==
                CameraCharacteristics.LENS_FACING_BACK } ?: cameras.first()
            val formats = requireNotNull(info[CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP])
            val supported = formats.getOutputSizes(SurfaceTexture::class.java).toSet()
            val size = formats.getOutputSizes(ImageFormat.YUV_420_888)
                .filter { it in supported && maxOf(it.width, it.height) <= 1920 }
                .minBy { kotlin.math.abs(maxOf(it.width, it.height) - 1280) }
            val w = size.width
            val h = size.height
            aspect = if ((info[CameraCharacteristics.SENSOR_ORIENTATION] ?: 0) % 180 == 0)
                w.toFloat() / h else h.toFloat() / w
            transform(width, height)
            texture.setDefaultBufferSize(w, h)
            val surface = Surface(texture).also { preview = it }
            val reader = ImageReader.newInstance(w, h, ImageFormat.YUV_420_888, 2).also { frames = it }
            worker.start()
            reader.setOnImageAvailableListener({ source ->
                if (!closed) source.acquireLatestImage()?.use { frame ->
                    val now = SystemClock.elapsedRealtime()
                    if (now - last < 240) return@use
                    last = now
                    val y = frame.planes[0]
                    if (y.pixelStride != 1) return@use
                    val buffer = y.buffer
                    val bytes = ByteArray(buffer.remaining())
                    buffer.get(bytes)
                    val value = invitationFromFrame(bytes, y.rowStride, frame.width, frame.height)
                    if (value != null) post { complete(value) }
                }
            }, Handler(worker.looper))
            manager.openCamera(id, context.mainExecutor, object : CameraDevice.StateCallback() {
                override fun onOpened(camera: CameraDevice) {
                    if (closed) return camera.close()
                    device = camera
                    runCatching { configure(camera, listOf(surface, reader.surface), info) }
                        .onFailure { complete(null) }
                }
                override fun onDisconnected(camera: CameraDevice) { camera.close(); complete(null) }
                override fun onError(camera: CameraDevice, error: Int) { camera.close(); complete(null) }
            })
        }.onFailure { complete(null) }
    }

    private fun configure(camera: CameraDevice, outputs: List<Surface>, info: CameraCharacteristics) {
        val request = camera.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW).apply {
            outputs.forEach { addTarget(it) }
            val focus = CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE
            if (info[CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES]?.contains(focus) == true)
                set(CaptureRequest.CONTROL_AF_MODE, focus)
        }.build()
        camera.createCaptureSession(SessionConfiguration(SessionConfiguration.SESSION_REGULAR,
            outputs.map { OutputConfiguration(it) }, context.mainExecutor, object : CameraCaptureSession.StateCallback() {
                override fun onConfigured(active: CameraCaptureSession) {
                    if (closed) return active.close()
                    session = active
                    runCatching { active.setRepeatingRequest(request, null, null) }.onFailure { complete(null) }
                }
                override fun onConfigureFailed(active: CameraCaptureSession) { active.close(); complete(null) }
            }))
    }

    override fun onSurfaceTextureUpdated(texture: SurfaceTexture) {
        if (!started && !closed) {
            started = true
            ready()
        }
    }

    override fun onSurfaceTextureSizeChanged(texture: SurfaceTexture, width: Int, height: Int) = transform(width, height)
    override fun onSurfaceTextureDestroyed(texture: SurfaceTexture): Boolean {
        releaseCamera()
        return true
    }
}
