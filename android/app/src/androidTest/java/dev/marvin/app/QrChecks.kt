package dev.marvin.app

import com.google.zxing.BarcodeFormat
import com.google.zxing.qrcode.QRCodeWriter

internal fun checkQr() {
    val value = "marvin://pair/10.0.2.2:8769#" + "a".repeat(64) +
        "/00000000-0000-4000-8000-000000000001/" + "b".repeat(64) + "/123456"
    val stride = 1312
    fun frame(content: String): ByteArray {
        val matrix = QRCodeWriter().encode(content, BarcodeFormat.QR_CODE, 600, 600)
        val data = ByteArray(stride * 719 + 1280) { (-1).toByte() }
        for (x in 0 until 600) for (y in 0 until 600) {
            if (matrix[x, y]) data[(x + 60) * stride + 340 + 599 - y] = 0
        }
        return data
    }
    val (invite, code) = requireNotNull(invitationFromFrame(frame(value), stride, 1280, 720))
    check(invite.target.host == "10.0.2.2:8769" && invite.target.pin == "a".repeat(64) && code == "123456")
    check(invitationFromFrame(frame("https://example.invalid"), stride, 1280, 720) == null)
    check(invitationFromFrame(frame(value.dropLast(1)), stride, 1280, 720) == null)
    check(invitationFromFrame(ByteArray(9), stride, 1280, 720) == null)
}
