package dev.marvin.app

internal fun checkAlerts() {
    val rules = AlertRules()
    fun sample(n: Double, charging: Boolean? = false) =
        rules.readings("mobile", "phone", mapOf("battery" to n), charging, 0)
    check(sample(15.0, null).isEmpty())
    check(sample(15.0, true).isEmpty())
    check(sample(15.0).size == 1)
    check(sample(16.0).isEmpty() && sample(14.0).isEmpty())
    check(sample(20.0).isEmpty() && sample(12.0).size == 1)
    val high = mapOf("battery_c" to 45.0, "cpu_c" to 91.0, "disk" to 90.0, "gpu_c" to Double.NaN)
    check(rules.readings("pc", "PC", high, null, 0).size == 3)
    check(rules.readings("pc", "PC", high, null, 1).isEmpty())
    val old = Completion("backup", "succeeded", 100.0)
    val finished = Completion("backup", "failed", 101.0)
    check(rules.tasks("pc", "PC", listOf(old), 101000).isEmpty())
    check(!rules.tasks("pc", "PC", listOf(finished, old), 102000).single().success)
    check(rules.tasks("pc", "PC", listOf(finished), 103000).isEmpty())
    check(rules.tasks("pc", "PC", listOf(old), 501000).isEmpty())
    rules.retain(emptySet(), emptySet())
    check(rules.tasks("pc", "PC", listOf(finished), 103000).isEmpty())
    check(rules.readings("pc", "PC", high, null, 2).size == 3)
}
