plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

// One version for both apps: VERSION in the Windows tool.
val tool = rootProject.file("../tool")
val toolVersion = Regex("^VERSION = \"(\\d+)\\.(\\d+)\\.(\\d+)\"$", RegexOption.MULTILINE)
    .find(tool.resolve("iceroot_node_tool.pyw").readText())!!.groupValues.drop(1).map { it.toInt() }

// Release signing comes from the environment (see README.md). Without it the release build stays unsigned.
val keyFile: String? = System.getenv("ANDROID_KEYSTORE")

android {
    namespace = "io.github.zuizzi.nodetool"
    compileSdk = 36
    defaultConfig {
        applicationId = "io.github.zuizzi.nodetool"
        minSdk = 26
        targetSdk = 36
        // Google Play takes each code only once: -Prebuild=1 to 9 makes another file of the same version.
        versionCode = (toolVersion[0] * 10000 + toolVersion[1] * 100 + toolVersion[2]) * 10 + providers.gradleProperty("rebuild").getOrElse("0").toInt().also { require(it in 0..9) }
        versionName = toolVersion.joinToString(".")
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
    }
    signingConfigs {
        if (keyFile != null) create("release") {
            storeFile = file(keyFile)
            storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")
            keyAlias = System.getenv("ANDROID_KEY_ALIAS") ?: "nodetool"
            keyPassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")
        }
    }
    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release")
        }
    }
    // github: the APK of the releases, updates itself. play: the bundle for Google Play, which updates it instead.
    // Same application ID and same key, so either one installs over the other.
    flavorDimensions += "from"
    productFlavors { create("github") { isDefault = true }; create("play") }
    buildFeatures { buildConfig = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    packaging.resources.excludes += setOf("META-INF/versions/**", "META-INF/*.SF", "META-INF/*.DSA", "META-INF/*.RSA")
    lint { checkReleaseBuilds = false }
}

kotlin { jvmToolchain(21); compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

// Everything but the window of Windows, its small web server and paramiko.
val shared = tasks.register<Sync>("sharedPython") {
    from(tool) {
        include("core.py", "node_ops.py", "node_net.py", "node_setup.py", "node_forger.py", "node_watch.py", "node_slots.py", "node_rewards.py", "node_seats.py",
                "node_update.py", "node_flows.py", "node_validator.py", "node_sync.py", "node_draft.py",
                "node_payout.py", "node_payout_setup.py", "node_payout_history.py", "payout-signer",
                "heartwood-health.sh", "CHANGELOG.md")
    }
    from(tool.resolve("node_payout.py")) { rename { "payout-engine" } }    // the source, for the relay's server: the app itself gets bytecode
    into(layout.buildDirectory.dir("shared-python"))
    doLast { check(destinationDir.list()!!.size == 21) { "A shared file is missing in ../tool (payout-signer: see signer/README.md)" } }
}

// The screens (../tool/ui), and for Live the web dashboard itself (../dashboard) with the app's fonts and frame.css for Google's fonts.
val slotwatch = tasks.register<Sync>("slotwatchAssets") {
    from(rootProject.file("../dashboard")) {
        include("index.html", "app.js", "more.js", "style.css")
        into("slotwatch")
        filesMatching("**/index.html") {
            filter { if ("rel=\"preconnect\"" in it) null else if ("googleapis.com/css" in it) "<link rel=\"stylesheet\" href=\"../ui/frame.css\">" else it }
        }
    }
    from(tool.resolve("ui")) { into("ui") }
    into(layout.buildDirectory.dir("slotwatch"))
    doLast { check("frame.css" in destinationDir.resolve("slotwatch/index.html").readText()) { "dashboard/index.html loads its font in another way" } }
}
android.sourceSets.getByName("main").assets.srcDir(layout.buildDirectory.dir("slotwatch"))
tasks.matching { it.name.startsWith("merge") && it.name.endsWith("Assets") }.configureEach { dependsOn(slotwatch) }

chaquopy {
    defaultConfig { version = "3.12" }
    sourceSets.getByName("main") { srcDir(layout.buildDirectory.dir("shared-python")) }
}
// Chaquopy does not follow a task given to srcDir: without this the app is built without these files, and without an error
tasks.matching { it.name.startsWith("merge") && it.name.endsWith("PythonSources") }.configureEach { dependsOn(shared) }

dependencies {
    implementation("androidx.webkit:webkit:1.14.0")
    implementation("androidx.activity:activity-ktx:1.11.0")
    implementation("com.github.mwiede:jsch:2.28.10")
    implementation("org.bouncycastle:bcprov-jdk18on:1.87")
    testImplementation("junit:junit:4.13.2")
}
