package dev.marvin.app

import android.app.Activity
import android.app.Instrumentation
import android.os.Bundle
import org.json.JSONArray
import java.io.File

private fun File.testDigest(): String {
    val hash = java.security.MessageDigest.getInstance("SHA-256")
    inputStream().use { source ->
        val buffer = ByteArray(65536)
        while (true) {
            val size = source.read(buffer)
            if (size < 0) break
            hash.update(buffer, 0, size)
        }
    }
    return hash.digest().hex()
}

class UpdateTest : Instrumentation() {
    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        start()
    }

    override fun onStart() {
        val key = "a".repeat(64)
        val command = canonical(obj("command" to "echo test", "shell" to "cmd", "timeout" to 10,
            "cwd" to "C:\\Test", "elevated" to true))
        val digest = java.security.MessageDigest.getInstance("SHA-256").digest(command.toByteArray()).hex()
        val message = "marvin-phone-v1\n" + canonical(obj("target" to "desktop", "choice" to "once",
            "ticket" to key, "command_hash" to digest))
        val card = obj("target" to "desktop", "command" to command, "expires" to 100, "deadline" to 200,
            "ticket" to key,"operation" to key.take(32),"choices" to obj("once" to message))
        check(ReviewCard("PC",false,card).message("once") == message)
        check(runCatching { ReviewCard("PC",false,card.put("command",command.replace("test","changed"))).message("once") }.isFailure)
        check(runCatching { ReviewCard("PC",false,card.put("choices",obj("root" to message))) }.isFailure)
        checkPetPacks(targetContext.assets)
        checkWidgets()
        checkPortal()
        checkLinkRoutes()
        checkAgentChat(targetContext)
        checkAlerts()
        checkControls()
        checkPersonalTools()
        checkClockIntents()
        check(safeLink("https://example.org/a?x=1"))
        for (link in listOf("https://ok.org@other.org", "https://127.0.0.1/", "intent:www", "data:test",
            "file:///test", "https://ok.org/%0a", "https://ok.org\\@other.org", "https://ok.org:8443/path"))
            check(!safeLink(link))
        check(!validQuery("bad\u202etext", 20) && !validQuery("a\nb", 20))
        val query = "Марс & данные + 1"
        val geo = appIntent("map_search", query)
        check(geo.dataString == "geo:0,0?q=" + android.net.Uri.encode(query))
        check(appIntent("search", query).getStringExtra(android.app.SearchManager.QUERY) == query)
        check(appIntent("https", "https://example.org").hasCategory(android.content.Intent.CATEGORY_BROWSABLE))
        check(runCatching { appIntent("SEND", query) }.isFailure)
        checkQr()
        val app = targetContext
        val file = File(app.dataDir, "candidate.apk")
        try {
            val info = app.packageManager.getPackageArchiveInfo(file.absolutePath, 0)!!
            val candidate = Release(info.longVersionCode.toInt(), info.versionName!!, file.length(),
                file.testDigest())
            val refs = JSONArray().put(obj("ref" to "refs/tags/v9.9.9"))
                .put(obj("ref" to "refs/tags/" + candidate.tag)).toString()
            val asset = obj("name" to "Marvin-Android.apk", "size" to candidate.size,
                "digest" to "sha256:" + candidate.hash, "browser_download_url" to candidate.url)
            val release = obj("tag_name" to candidate.tag, "prerelease" to false, "draft" to false,
                "assets" to JSONArray().put(asset))
            fun checkFeed(current: Int) = latestRelease(current) {
                if (it.contains("matching-refs")) refs else release.toString()
            }
            check(checkFeed(2) == candidate)
            check(checkFeed(candidate.code) == null)
            val future = "android-" + (candidate.code + 1) + "-v9.0.0"
            val timeline = JSONArray(refs).put(obj("ref" to "refs/tags/$future")).toString()
            fun withNewer(status: Int) = latestRelease(2) { url ->
                when {
                    url.contains("matching-refs") -> timeline
                    url.endsWith(future) -> throw GitHubError(status)
                    else -> release.toString()
                }
            }
            check(withNewer(404) == candidate)
            for (status in listOf(403, 429, 500, 503)) {
                val error = runCatching { withNewer(status) }.exceptionOrNull()
                check(error is GitHubError && error.status == status)
            }
            check(runCatching { latestRelease(2) { throw GitHubError(404) } }.isFailure)
            release.put("assets", JSONArray())
            check(runCatching { checkFeed(2) }.isFailure)
            release.put("assets", JSONArray().put(asset))
            asset.put("digest", candidate.hash)
            check(runCatching { checkFeed(2) }.isFailure)
            asset.put("digest", "sha256:" + candidate.hash)
            release.put("prerelease", true)
            check(checkFeed(2) == null)
            release.put("prerelease", false)
            asset.put("browser_download_url", "https://example.invalid/other.apk")
            check(runCatching { checkFeed(2) }.isFailure)
            app.verifyRelease(file, candidate)
            check(runCatching { app.verifyRelease(file, candidate.copy(code = 2)) }.isFailure)
            check(runCatching { app.verifyRelease(file, candidate.copy(hash = "0".repeat(64))) }.isFailure)
            check(runCatching { app.verifyRelease(file, candidate.copy(version = "0.0.0")) }.isFailure)
            val other = File(app.applicationInfo.sourceDir)
            check(runCatching {
                app.verifyRelease(other, candidate.copy(size = other.length(), hash = other.testDigest()))
            }.isFailure)
            finish(Activity.RESULT_OK, Bundle().apply { putString("update_checks", "passed") })
        } finally {
            file.delete()
        }
    }
}
