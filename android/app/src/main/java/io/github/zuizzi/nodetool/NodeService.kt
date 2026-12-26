package io.github.zuizzi.nodetool

import android.app.AlarmManager
import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import org.json.JSONArray
import java.util.concurrent.Executors

/**
 * Keeps the app alive while alerts or the slot countdown are on, or a setup, an upgrade or a timed restart runs.
 * An alarm starts each round of checks, because a sleeping phone runs no timers.
 */
class NodeService : Service() {
    private val app get() = application as App
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private lateinit var checkLock: PowerManager.WakeLock
    private lateinit var workLock: PowerManager.WakeLock
    private var shown = ""
    private var last = 0
    private val refresh = object : Runnable {
        override fun run() {
            worker.execute { show() }
            main.postDelayed(this, if (app.host.work.isEmpty()) 15_000 else 2_000)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        val p = getSystemService(PowerManager::class.java)
        checkLock = p.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nodetool:check").apply { setReferenceCounted(false) }
        workLock = p.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nodetool:work").apply { setReferenceCounted(false) }
        foreground(build("IceRoot Node Tool", app.host.work.ifEmpty { "Starting..." }, 0))
        main.post(refresh)
        live = this
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // each startForegroundService wants its own startForeground
        foreground(build("IceRoot Node Tool", app.host.work.ifEmpty { "Watching your nodes" }, 0))
        shown = ""
        last = startId
        val action = intent?.action
        if (action == null || action == CHECK || action == BOOT) check() else worker.execute { main.post { settle() } }
        return START_STICKY
    }

    /** Check the nodes with the phone kept awake. Also the first thing after a restart of the phone. */
    fun check() {
        checkLock.acquire(4 * 60_000L)
        worker.execute {
            try {
                app.core          // may be the start of Python: it reads the settings and calls Host.watch
                main.post { settle() }
                show()
                if (app.host.checks) app.core.callAttr("background_check")
                show()
            } catch (e: Exception) {
                Log.e("nodetool", "check", e)
            } finally {
                checkLock.release()
            }
        }
    }

    /** Take what is needed now, or stop. */
    private fun settle() {
        val h = app.host
        if (h.work.isNotEmpty()) workLock.acquire(3 * 3600_000L) else workLock.release()
        alarm(this, if (h.checks) h.minutes else 0)
        if (h.work.isEmpty() && !h.watching) {
            ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
            if (stopSelfResult(last)) live = null     // false when it was started again meanwhile
        }
    }

    private fun show() {
        val a = JSONArray(app.core.callAttr("ongoing").toString())
        val text = app.host.work.ifEmpty { a.getString(1) }
        val key = "$a$text"
        if (key == shown) return
        shown = key
        val n = build(a.getString(0), text, a.getLong(2) * 1000)
        main.post { if (app.host.work.isNotEmpty() || app.host.watching) foreground(n) }
    }

    private fun build(title: String, text: String, due: Long): Notification {
        val b = NotificationCompat.Builder(this, ONGOING).setSmallIcon(R.drawable.ic_note).setContentTitle(title)
            .setContentText(text).setContentIntent(app.openApp()).setOngoing(true).setOnlyAlertOnce(true).setSilent(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
        if (due > System.currentTimeMillis()) b.setWhen(due).setShowWhen(true).setUsesChronometer(true).setChronometerCountDown(true)
        else b.setShowWhen(false)
        return b.build()
    }

    private fun foreground(n: Notification) = ServiceCompat.startForeground(this, 1, n,
        if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0)

    override fun onDestroy() {
        live = null
        main.removeCallbacksAndMessages(null)
        worker.shutdown()
        checkLock.release()
        workLock.release()
        super.onDestroy()
    }

    companion object {
        const val CHECK = "check"
        const val BOOT = "boot"

        fun prefs(c: Context) = c.getSharedPreferences("service", Context.MODE_PRIVATE)!!

        fun start(c: Context, action: String) = try {
            ContextCompat.startForegroundService(c, Intent(c, NodeService::class.java).setAction(action))
        } catch (e: IllegalStateException) {
            Log.w("nodetool", "Android does not allow the service now", e)   // tried again when the app opens
        }

        /** The running service. Android does not allow every start from the background, but a running one can be asked. */
        @Volatile var live: NodeService? = null

        /** Something changed in Host: start the service when it is needed; a running one looks again. */
        fun sync(app: App) {
            val s = live
            if (s != null) s.main.post { s.settle(); s.shown = "" }
            else if (app.host.work.isNotEmpty() || app.host.watching) start(app, "sync")
        }

        fun alarm(c: Context, minutes: Int) {
            val m = c.getSystemService(AlarmManager::class.java)
            val p = PendingIntent.getBroadcast(c, 0, Intent(c, Wake::class.java).setAction(CHECK),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            if (minutes <= 0) m.cancel(p)
            else m.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + minutes * 60_000L, p)
        }
    }
}

/** The check alarm, and the start of the phone or an update of the app. */
class Wake : BroadcastReceiver() {
    override fun onReceive(c: Context, i: Intent) {
        if (i.action == NodeService.CHECK) NodeService.live?.check() ?: NodeService.start(c, NodeService.CHECK)
        else if (NodeService.prefs(c).getBoolean("on", false)) NodeService.start(c, NodeService.BOOT)
    }
}
