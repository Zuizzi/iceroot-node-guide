package io.github.zuizzi.nodetool

import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import java.io.File

/** Updates of the app from GitHub. Android itself refuses an APK that is not signed with the same key as this app. */
object Installer {
    fun intent(c: Context, path: String): Intent? = Intent(Intent.ACTION_VIEW)
        .setDataAndType(FileProvider.getUriForFile(c, "${c.packageName}.files", File(path)), "application/vnd.android.package-archive")
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
}
