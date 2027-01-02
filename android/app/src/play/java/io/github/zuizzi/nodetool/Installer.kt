package io.github.zuizzi.nodetool

import android.content.Context
import android.content.Intent

/** Google Play updates the app, so this version installs nothing. */
object Installer {
    @Suppress("UNUSED_PARAMETER")
    fun intent(c: Context, path: String): Intent? = null
}
