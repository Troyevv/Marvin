package dev.marvin.app

import android.provider.AlarmClock

internal fun checkClockIntents() {
    val plan = ControlPlan("clock-001", ALARM, "07:03", "Alarm", "test.clock/.Main", label = "Утро")
    val alarm = plan.clockIntent()
    check(alarm.action == AlarmClock.ACTION_SET_ALARM && alarm.component?.packageName == "test.clock")
    check(alarm.getIntExtra(AlarmClock.EXTRA_HOUR, -1) == 7)
    check(alarm.getIntExtra(AlarmClock.EXTRA_MINUTES, -1) == 3)
    check(alarm.getStringExtra(AlarmClock.EXTRA_MESSAGE) == "Утро")
    check(!alarm.hasExtra(AlarmClock.EXTRA_DAYS) && !alarm.hasExtra(AlarmClock.EXTRA_LENGTH))
    val timer = plan.copy(tool = TIMER, target = "86400", label = "").clockIntent()
    check(timer.action == AlarmClock.ACTION_SET_TIMER && timer.getIntExtra(AlarmClock.EXTRA_LENGTH, 0) == 86400)
    check(!timer.hasExtra(AlarmClock.EXTRA_HOUR) && !timer.hasExtra(AlarmClock.EXTRA_MESSAGE))
    check(timer.data == null && timer.getBooleanExtra(AlarmClock.EXTRA_SKIP_UI, false))
    check(runCatching { plan.copy(tool = LAUNCH).clockIntent() }.isFailure)
}
