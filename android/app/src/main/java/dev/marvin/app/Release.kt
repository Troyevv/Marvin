package dev.marvin.app

import android.content.Context
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.URL
import java.security.MessageDigest
import javax.net.ssl.HttpsURLConnection

private const val REPO = "Troyevv/Marvin"
private const val API = "https://api.github.com/repos/$REPO"
private val tagPattern = Regex("android-([1-9][0-9]{0,8})-v([0-9]{1,4}\\.[0-9]{1,4}\\.[0-9]{1,4})")
private val hosts = setOf("api.github.com", "github.com", "release-assets.githubusercontent.com",
    "objects.githubusercontent.com", "github-releases.githubusercontent.com")

internal data class Release(val code: Int, val version: String, val size: Long, val hash: String) {
    val tag get() = "android-$code-v$version"
    val url get() = "https://github.com/$REPO/releases/download/$tag/Marvin-Android.apk"
}

internal class GitHubError(val status: Int) : IOException("GitHub HTTP $status")

private fun <T> github(address: String, read: (InputStream) -> T): T {
    var url = URL(address)
    repeat(5) {
        require(url.protocol == "https" && url.host in hosts && url.userInfo == null && url.port == -1)
        val http = url.openConnection() as HttpsURLConnection
        try {
            http.connectTimeout = 12_000
            http.readTimeout = 25_000
            http.instanceFollowRedirects = false
            http.useCaches = false
            http.setRequestProperty("User-Agent", "Marvin-Android")
            http.setRequestProperty("Accept-Encoding", "identity")
            when (val status = http.responseCode) {
                200 -> return http.inputStream.use(read)
                301, 302, 303, 307, 308 -> url = URL(url, requireNotNull(http.getHeaderField("Location")))
                else -> throw GitHubError(status)
            }
        } finally {
            http.disconnect()
        }
    }
    throw IOException("redirect limit")
}

private fun metadata(url: String) = github(url) { input ->
    val output = java.io.ByteArrayOutputStream()
    val buffer = ByteArray(8192)
    while (true) {
        val n = input.read(buffer)
        if (n < 0) break
        require(output.size() + n <= 1024 * 1024)
        output.write(buffer, 0, n)
    }
    output.toString("UTF-8")
}

internal fun latestRelease(current: Int, get: (String) -> String = ::metadata): Release? {
    val refs = JSONArray(get("$API/git/matching-refs/tags/android-"))
    val tags = (0 until refs.length()).mapNotNull { index ->
        val ref = refs.getJSONObject(index).getString("ref")
        if (!ref.startsWith("refs/tags/")) null else tagPattern.matchEntire(ref.removePrefix("refs/tags/"))
    }.sortedByDescending { it.groupValues[1].toInt() }
    for (tag in tags) {
        val code = tag.groupValues[1].toInt()
        if (code <= current) break
        // Git tags may be visible before the corresponding release is published.
        val data = try {
            JSONObject(get("$API/releases/tags/" + tag.value))
        } catch (e: GitHubError) {
            if (e.status == 404) continue
            throw e
        }
        require(data.getString("tag_name") == tag.value)
        if (data.getBoolean("draft") || data.getBoolean("prerelease")) continue
        val assets = data.getJSONArray("assets")
        val item = (0 until assets.length()).map { assets.getJSONObject(it) }
            .single { it.getString("name") == "Marvin-Android.apk" }
        val release = Release(code, tag.groupValues[2], item.getLong("size"),
            item.getString("digest").also { require(it.startsWith("sha256:")) }.removePrefix("sha256:"))
        require(release.size in 1..(128L * 1024 * 1024) && release.hash.matches(Regex("[0-9a-f]{64}")))
        require(item.getString("browser_download_url") == release.url)
        return release
    }
    return null
}

@Suppress("DEPRECATION")
internal fun Context.verifyRelease(file: File, release: Release) {
    require(release.code > BuildConfig.VERSION_CODE && file.length() == release.size)
    val digest = MessageDigest.getInstance("SHA-256")
    file.inputStream().use { input ->
        val buffer = ByteArray(65536)
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            digest.update(buffer, 0, n)
        }
    }
    require(digest.digest().hex() == release.hash)
    val flags = PackageManager.GET_SIGNING_CERTIFICATES
    val current = packageManager.getPackageInfo(packageName, flags)
    val apk = requireNotNull(packageManager.getPackageArchiveInfo(file.absolutePath, flags))
    require(apk.packageName == packageName && apk.longVersionCode == release.code.toLong())
    require(apk.longVersionCode > current.longVersionCode && apk.versionName == release.version)
    require(requireNotNull(apk.applicationInfo).flags and ApplicationInfo.FLAG_DEBUGGABLE == 0)
    require(requireNotNull(apk.signingInfo).apkContentsSigners.single() ==
        requireNotNull(current.signingInfo).apkContentsSigners.single())
}

internal fun Context.download(release: Release, progress: (Int) -> Unit): File {
    val directory = File(cacheDir, "marvin-update")
    check(directory.isDirectory || directory.mkdirs())
    val file = File(directory, "Marvin-" + release.code + ".apk")
    if (file.exists() && runCatching { verifyRelease(file, release) }.isSuccess) return file
    val part = File(directory, "download.part")
    try {
        github(release.url) { input ->
            part.outputStream().use { output ->
                val buffer = ByteArray(65536)
                var total = 0L
                while (true) {
                    val n = input.read(buffer)
                    if (n < 0) break
                    total += n
                    require(total <= release.size)
                    output.write(buffer, 0, n)
                    progress((total * 100 / release.size).toInt())
                }
                require(total == release.size)
            }
        }
        check(part.renameTo(file))
        verifyRelease(file, release)
        return file
    } catch (e: Exception) {
        part.delete()
        file.delete()
        throw e
    }
}
