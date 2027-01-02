package io.github.zuizzi.nodetool

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.core.app.NotificationCompat
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.security.GeneralSecurityException
import java.security.KeyStore
import java.util.concurrent.atomic.AtomicInteger
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

const val ALERTS = "alerts"
const val ONGOING = "ongoing"

/** Holds the one Core object of core.py for the screens and the service. */
class App : Application() {
    val host = Host(this)

    /** The first use starts Python, which takes a moment: never from the main thread. */
    val core: PyObject by lazy {
        if (!Python.isStarted()) Python.start(AndroidPlatform(this))
        val c = Python.getInstance().getModule("core").callAttr("Core", filesDir.absolutePath, host)
        c.callAttr("start")
        c
    }

    override fun onCreate() {
        super.onCreate()
        val m = getSystemService(NotificationManager::class.java)
        m.createNotificationChannel(NotificationChannel(ALERTS, "Alerts", NotificationManager.IMPORTANCE_HIGH))
        m.createNotificationChannel(NotificationChannel(ONGOING, "Running in the background", NotificationManager.IMPORTANCE_LOW))
    }

    fun openApp(): PendingIntent = PendingIntent.getActivity(this, 0,
        Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE)
}

/** What core.py asks of Android. */
class Host(private val app: App) {
    private val ids = AtomicInteger(100)

    /** Label of a running task, or "": it goes on with the screen off. */
    @Volatile var work = ""
    @Volatile var watching = false
    @Volatile var checks = false
    @Volatile var minutes = 5

    fun version(): String = BuildConfig.VERSION_NAME

    /** From Google Play, which also updates the app: core.py then does not look for updates on GitHub. */
    fun store(): Boolean = BuildConfig.FLAVOR == "play"

    fun notify(level: String, title: String, text: String) {
        val n = NotificationCompat.Builder(app, ALERTS).setSmallIcon(R.drawable.ic_note)
            .setColor(if (level == "bad") 0xFFFF7A66.toInt() else 0xFF3B9CC6.toInt())
            .setContentTitle(title).setContentText(text).setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setContentIntent(app.openApp()).setAutoCancel(true).build()
        // without the permission Android drops it; the start screen lists it anyway
        app.getSystemService(NotificationManager::class.java).notify(ids.incrementAndGet(), n)
    }

    fun work(label: String) {
        work = label
        NodeService.sync(app)
    }

    fun watch(on: Boolean, every: Int, check: Boolean) {
        watching = on
        minutes = every
        checks = check
        NodeService.prefs(app).edit().putBoolean("on", on).apply()   // for a restart of the phone
        NodeService.sync(app)
    }

    // Passwords of an unfinished setup: sealed with a key that never leaves this phone's key store.
    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey("setup-draft", null) as SecretKey?)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder("setup-draft", KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build())
        }.generateKey()
    }

    private fun sealer() = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }

    fun seal(text: String): String {
        val c = try {
            sealer()
        } catch (e: GeneralSecurityException) {   // Android can drop a key ("permanently invalidated"): go on with a new one
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry("setup-draft")
            sealer()
        }
        return Base64.encodeToString(c.iv + c.doFinal(text.toByteArray()), Base64.NO_WRAP)
    }

    fun unseal(text: String): String {
        val b = Base64.decode(text, Base64.NO_WRAP)
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, b, 0, 12))
        return String(c.doFinal(b, 12, b.size - 12))
    }
}
