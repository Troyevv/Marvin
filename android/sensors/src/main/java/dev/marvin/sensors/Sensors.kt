package dev.marvin.sensors

import android.app.Service
import android.content.Intent
import android.hardware.Sensor
import android.hardware.SensorManager
import android.os.RemoteException
import dev.marvin.module.IReader
import dev.marvin.module.IResult
import org.json.JSONObject

class Sensors : Service() {
    private val reader = object : IReader.Stub() {
        override fun read(name: String?, result: IResult?) {
            if (name != "available_sensors" || result == null) return
            val manager = getSystemService(SensorManager::class.java)
            val data = JSONObject()
                .put("light", manager.getDefaultSensor(Sensor.TYPE_LIGHT) != null)
                .put("pressure", manager.getDefaultSensor(Sensor.TYPE_PRESSURE) != null)
                .put("accelerometer", manager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER) != null)
                .put("gyroscope", manager.getDefaultSensor(Sensor.TYPE_GYROSCOPE) != null)
                .put("proximity", manager.getDefaultSensor(Sensor.TYPE_PROXIMITY) != null)
            try {
                result.complete(data.toString())
            } catch (_: RemoteException) {
                // The caller disconnected.
            }
        }
    }

    override fun onBind(intent: Intent) =
        if (intent.action == "dev.marvin.module.READ_V1") reader else null
}
