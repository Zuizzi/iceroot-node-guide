package io.github.zuizzi.nodetool

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import android.provider.Settings
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.FileProvider
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.WebViewAssetLoader
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors

private const val OWN = "appassets.androidplatform.net"
private const val HOME = "https://$OWN/assets/ui/index.html"
private const val API = "api-testnet.iceroot.com"

/** One web view with the app's own pages. core.py does the talking; only the Slotwatch page asks the public testnet API itself. */
class MainActivity : ComponentActivity() {
    private lateinit var web: WebView
    private val app get() = application as App
    private val pool = Executors.newCachedThreadPool()
    private val order = Executors.newSingleThreadExecutor()    // shown and hidden, in that order
    private var picking = ""
    private var saving: File? = null

    private val pick = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) pool.execute { picked(picking, uri) }
    }
    private val save = registerForActivityResult(ActivityResultContracts.CreateDocument("application/octet-stream")) { uri ->
        val f = saving ?: return@registerForActivityResult
        saving = null
        pool.execute {
            val said = try {
                if (uri == null) "Not saved"
                else {
                    contentResolver.openOutputStream(uri, "wt")!!.use { out -> f.inputStream().use { it.copyTo(out) } }
                    "Saved ${f.name}"
                }
            } catch (e: Exception) {
                "Not saved: ${e.message}"
            }
            f.delete()
            js("said(${JSONObject.quote(said)})")
        }
    }
    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (!ok) js("said('Without this permission the alerts are only listed in the app.')")
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        // passwords are typed here: no screenshots in the list of recent apps
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false)
        else window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        if (BuildConfig.DEBUG) WebView.setWebContentsDebuggingEnabled(true)     // for test/device.sh
        web = WebView(this)
        web.setBackgroundColor(0xFF062536.toInt())
        setContentView(web)
        ViewCompat.setOnApplyWindowInsetsListener(web) { v, i ->
            val b = i.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            v.setPadding(0, 0, 0, 0)
            (v.layoutParams as android.view.ViewGroup.MarginLayoutParams).setMargins(b.left, b.top, b.right, b.bottom)
            v.requestLayout()
            WindowInsetsCompat.CONSUMED
        }
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true      // Slotwatch keeps its stars and the last rounds
        web.settings.allowFileAccess = false
        web.settings.allowContentAccess = false
        web.settings.textZoom = (resources.configuration.fontScale * 100).toInt()
        val assets = WebViewAssetLoader.Builder().addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(this)).build()
        web.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(v: WebView, r: WebResourceRequest): WebResourceResponse? =
                if (r.url.scheme == "https" && r.url.host == API) null else assets.shouldInterceptRequest(r.url) ?: WebResourceResponse("text/plain", "utf-8", 404, "Not found", null, null)
            override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest) = r.isForMainFrame || r.url.host != OWN
        }
        web.addJavascriptInterface(Bridge(), "Native")
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() = web.evaluateJavascript("back()") { if (it != "true") moveTaskToBack(true) }
        })
        web.loadUrl(HOME)
    }

    override fun onStart() {
        super.onStart()
        web.onResume()
        order.execute { app.core.callAttr("set_visible", true) }
    }

    override fun onStop() {
        web.onPause()
        order.execute { app.core.callAttr("set_visible", false) }
        super.onStop()
    }

    override fun onDestroy() {
        web.destroy()
        order.shutdown()
        super.onDestroy()
    }

    private fun js(code: String) = runOnUiThread { if (!isDestroyed) web.evaluateJavascript(code, null) }

    /** Copy the chosen file into the app, so that it can still be read after a restart. */
    private fun picked(field: String, uri: Uri) {
        try {
            val name = contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
                if (it.moveToFirst()) it.getString(0) else null
            } ?: "file"
            val f = File.createTempFile("picked", null, filesDir)
            contentResolver.openInputStream(uri)!!.use { src ->
                f.outputStream().use { out ->
                    val buf = ByteArray(65536)
                    var n = 0
                    while (true) {
                        val k = src.read(buf)
                        if (k < 0) break
                        n += k
                        if (n > 2_000_000) error("This file is too large.")
                        out.write(buf, 0, k)
                    }
                }
            }
            js("picked(${JSONObject.quote(field)},${JSONObject.quote(f.path)},${JSONObject.quote(name)})")
        } catch (e: Exception) {
            js("said(${JSONObject.quote("Could not read the file: ${e.message}")})")
        }
    }

    private fun show(i: Intent) = runOnUiThread {
        try {
            startActivity(i)
        } catch (_: ActivityNotFoundException) {
            js("said('No app on this phone can open that.')")
        }
    }

    @Suppress("unused")
    private inner class Bridge {
        @JavascriptInterface fun call(id: Int, name: String, args: String) = pool.execute {
            val out = try {
                app.core.callAttr("call", name, args).toString()
            } catch (e: Exception) {
                JSONObject().put("error", e.message).toString()
            }
            js("__done($id,${JSONObject.quote(out)})")
        }

        @JavascriptInterface fun pick(field: String) = runOnUiThread { picking = field; pick.launch(arrayOf("*/*")) }

        @JavascriptInterface fun save(path: String, name: String) = runOnUiThread { saving = File(path); save.launch(name) }

        @JavascriptInterface fun open(url: String) = show(Intent(Intent.ACTION_VIEW, Uri.parse(url)))

        @JavascriptInterface fun copy(text: String) = runOnUiThread {
            getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("IceRoot", text))
        }

        @JavascriptInterface fun paste() = runOnUiThread {
            val t = getSystemService(ClipboardManager::class.java).primaryClip?.getItemAt(0)?.coerceToText(this@MainActivity)
            if (!t.isNullOrEmpty()) js("pasted(${JSONObject.quote(t.toString())})")
        }

        @JavascriptInterface fun permission() = runOnUiThread {
            if (Build.VERSION.SDK_INT >= 33) permission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }

        @JavascriptInterface fun battery() = show(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))

        @JavascriptInterface fun notifications() =
            show(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName))

        /** Android itself refuses an APK that is not signed with the same key as this app. */
        @JavascriptInterface fun install(path: String) = show(Intent(Intent.ACTION_VIEW)
            .setDataAndType(FileProvider.getUriForFile(this@MainActivity, "$packageName.files", File(path)), "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))

        @JavascriptInterface fun bars(dark: Boolean) = runOnUiThread {
            window.decorView.setBackgroundColor(if (dark) 0xFF062536.toInt() else 0xFFE8F3F7.toInt())
            WindowCompat.getInsetsController(window, web).run {
                isAppearanceLightStatusBars = !dark
                isAppearanceLightNavigationBars = !dark
            }
        }
    }
}
