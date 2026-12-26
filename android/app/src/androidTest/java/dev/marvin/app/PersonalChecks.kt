package dev.marvin.app

import android.content.Intent
import android.provider.CalendarContract

internal fun checkPersonalTools() {
    fun make(name: String, vararg fields: Pair<String, Any>) =
        PersonalTools.prepare(name, "owner-001", obj(*fields))
    for (name in personalTools) {
        val def = Controls.definition(name)
        check(def.getString("grant") == "operations" && !def.getBoolean("read"))
        check(!def.getJSONObject("schema").getBoolean("additionalProperties"))
    }
    val a = make(REQUEST_SHARE, "kind" to "text")
    val b = make(REQUEST_SHARE, "kind" to "text")
    val first = requireNotNull(a.personal)
    check(first.token.matches(Regex("[a-f0-9]{32}")) && first.code == first.token.take(6).uppercase())
    check(a.inputDigest == b.inputDigest && first.token != b.personal!!.token)
    check(first.token !in a.toString())
    check(runCatching { make(REQUEST_SHARE, "kind" to "screen") }.isFailure)
    check(runCatching { make(INSERT_TEXT, "text" to "x".repeat(4001)) }.isFailure)
    check(!validPersonalText("   ") && !validPersonalText("abc\u202edef") && !validPersonalText("x\u0000"))
    val text = "Заголовок\nСтрока & + 1"
    val sms = make(DRAFT_SMS, "text" to text).draftIntent()
    check(sms.action == Intent.ACTION_SENDTO && sms.dataString == "smsto:")
    check(sms.getStringExtra("sms_body") == text && sms.extras!!.size() == 1)
    val note = make(CREATE_NOTE, "text" to text, "title" to "План").draftIntent()
    check(note.action == "com.google.android.gms.actions.CREATE_NOTE" && note.type == "text/plain")
    check(note.getStringExtra("com.google.android.gms.actions.extra.NAME") == "План")
    check(note.getStringExtra("com.google.android.gms.actions.extra.TEXT") == text)
    fun event(start: String, end: String) = make(DRAFT_EVENT, "title" to "Встреча", "location" to "Дом",
        "start" to start, "end" to end).draftIntent()
    check(runCatching { event("2027-01-01T10:00", "2027-01-01T12:00Z") }.isFailure)
    check(runCatching { event("2027-01-01T10:00Z", "2027-01-01T12:00+03:00") }.isFailure)
    val cal = event("2027-01-01T10:00+03:00", "2027-01-01T08:00Z")
    check(cal.action == Intent.ACTION_INSERT && cal.data == CalendarContract.Events.CONTENT_URI)
    check(!cal.hasExtra(Intent.EXTRA_EMAIL) && !cal.hasExtra(CalendarContract.Events.DESCRIPTION))
    check(cal.getStringExtra(CalendarContract.Events.EVENT_LOCATION) == "Дом")
    check(cal.getLongExtra(CalendarContract.EXTRA_EVENT_END_TIME, -1) -
        cal.getLongExtra(CalendarContract.EXTRA_EVENT_BEGIN_TIME, -1) == 3600000L)
}
