package dev.marvin.app

internal fun checkControls() {
    val plan = ControlPlan("example-1", VOLUME, "45", "Volume")
    val app = ControlPlan("example-2", LAUNCH, "my.app", "App")
    val s = ControlState("phone/profile/1", true)
    check(s.request(plan, true, 0).pending!!.result.status == APPROVAL)
    check(s.request(plan, true, 0).expire(300000).pending == null)
    val grant = s.session(setOf(VOLUME), 10)
    check(grant.until == 7200010L)
    check(grant.request(app, true, 11).pending!!.result.status == APPROVAL)
    val active = grant.request(plan, false, 7200009)
    check(active.pending!!.result.status == APPROVED && active.pending!!.until == grant.until)
    check(active.expire(grant.until).pending == null)
    check(active.session(emptySet(), 7200009).pending == null)
    check(grant.expire(grant.until).request(plan, true, grant.until).pending!!.result.status == APPROVAL)
    val both = s.session(setOf(VOLUME, LAUNCH), 10)
    check(both.request(app, true, 11).pending!!.result.status == APPROVED)
    val background = both.request(app, false, 11)
    check(background.pending!!.result.status == FOREGROUND)
    check(background.session(emptySet(), 12).recent.first().result.status == "cancelled")
    check(runCatching { both.session(setOf("other"), 12) }.isFailure)
    check(runCatching { active.request(app, true, 11) }.isFailure)
}
