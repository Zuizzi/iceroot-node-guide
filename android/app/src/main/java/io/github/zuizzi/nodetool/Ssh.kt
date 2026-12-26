package io.github.zuizzi.nodetool

import com.jcraft.jsch.ChannelExec
import com.jcraft.jsch.ChannelSftp
import com.jcraft.jsch.ChannelShell
import com.jcraft.jsch.HostKey
import com.jcraft.jsch.HostKeyRepository
import com.jcraft.jsch.JSch
import com.jcraft.jsch.KeyPair
import com.jcraft.jsch.Session
import com.jcraft.jsch.UIKeyboardInteractive
import com.jcraft.jsch.UserInfo
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.OutputStream
import java.util.Base64
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/** SSH for node_ssh.py. No Android classes in here, so that the unit test can talk to a real sshd. */
object Ssh {
    init {
        // Android has no X25519 before API 31 and no Ed25519 before API 34: Bouncy Castle brings both.
        JSch.setConfig("xdh", "com.jcraft.jsch.bc.XDH")
        JSch.setConfig("ssh-ed25519", "com.jcraft.jsch.bc.SignatureEd25519")
        JSch.setConfig("keypairgen.eddsa", "com.jcraft.jsch.bc.KeyPairGenEdDSA")
        JSch.setConfig("keypairgen_fromprivate.eddsa", "com.jcraft.jsch.bc.KeyPairGenEdDSA")
    }

    /** A new Ed25519 key: [private key in OpenSSH format, "ssh-ed25519 AAAA..."]. */
    @JvmStatic
    fun newKey(): Array<String> {
        val k = KeyPair.genKeyPair(JSch(), KeyPair.ED25519)
        val out = ByteArrayOutputStream()
        k.writeOpenSSHv1PrivateKey(out, null)
        return arrayOf(out.toString("UTF-8"), publicLine(k))
    }

    /** "type base64" of a private key file's public part. Throws with a plain sentence when it cannot be read. */
    @JvmStatic
    fun publicOf(key: ByteArray): String = publicLine(load(key))

    private fun publicLine(k: KeyPair): String {
        val blob = k.publicKeyBlob
        val n = java.nio.ByteBuffer.wrap(blob).int
        return String(blob, 4, n) + " " + Base64.getEncoder().encodeToString(blob)
    }

    private fun load(key: ByteArray): KeyPair {
        val k = KeyPair.load(JSch(), key, null)
        if (k.isEncrypted) error("The key file is protected with a passphrase; use a key without a passphrase for this tool.")
        return k
    }

    /**
     * Connects and logs in, with the key when there is one, else with the password.
     * known: "type base64" of every key trusted for this server. Failures come back in SshConn.failure, because the
     * caller has to tell them apart: "unknown|type|base64", "changed|...", "auth|...", "net|...".
     */
    @JvmStatic
    fun connect(host: String, port: Int, user: String, key: ByteArray?, password: String?, known: Array<String>,
                timeoutMs: Int): SshConn {
        val hosts = Known(known)
        val s: Session
        try {
            val j = JSch()
            j.hostKeyRepository = hosts
            if (key != null) {
                load(key)
                j.addIdentity("tool", key, null, null)
            }
            s = j.getSession(user, host, port)
            s.setConfig("StrictHostKeyChecking", "yes")
            s.setConfig("PreferredAuthentications", if (key != null) "publickey" else "password,keyboard-interactive")
            if (known.isNotEmpty()) {
                // ask for the kinds of key that are already trusted
                val types = known.map { it.substringBefore(' ') }.flatMap {
                    if (it == "ssh-rsa") listOf("rsa-sha2-512", "rsa-sha2-256") else listOf(it) }
                s.setConfig("server_host_key", types.joinToString(","))
            }
            s.userInfo = Login(password)
            if (password != null) s.setPassword(password)
            s.serverAliveInterval = 20_000
            s.serverAliveCountMax = 3
            s.timeout = 0
        } catch (e: Exception) {
            return SshConn(null, "auth|" + (e.message ?: e.toString()))
        }
        return try {
            s.connect(timeoutMs)
            SshConn(s, null)
        } catch (e: Exception) {
            s.disconnect()
            val msg = e.message ?: e.toString()
            val seen = hosts.refused
            SshConn(null, when {
                seen != null && known.isEmpty() -> "unknown|$seen"
                seen != null || (known.isNotEmpty() && "server_host_key" in msg) -> "changed|$host"
                "Auth" in msg || "auth" in msg -> "auth|Authentication failed."
                else -> "net|$msg"
            })
        }
    }

    private class Known(private val keys: Array<String>) : HostKeyRepository {
        var refused: String? = null

        override fun check(host: String, key: ByteArray): Int {
            val n = java.nio.ByteBuffer.wrap(key).int
            val line = String(key, 4, n) + " " + Base64.getEncoder().encodeToString(key)
            if (line in keys) return HostKeyRepository.OK
            refused = line.replace(' ', '|')
            return if (keys.isEmpty()) HostKeyRepository.NOT_INCLUDED else HostKeyRepository.CHANGED
        }

        override fun add(hostkey: HostKey, ui: UserInfo?) {}
        override fun remove(host: String?, type: String?) {}
        override fun remove(host: String?, type: String?, key: ByteArray?) {}
        override fun getKnownHostsRepositoryID() = "node-tool"
        override fun getHostKey(): Array<HostKey> = emptyArray()
        override fun getHostKey(host: String?, type: String?): Array<HostKey> = emptyArray()
    }

    /** Some servers take the password only as an answer to a question. */
    private class Login(private val pw: String?) : UserInfo, UIKeyboardInteractive {
        override fun getPassphrase(): String? = null
        override fun getPassword() = pw
        override fun promptPassword(message: String?) = pw != null
        override fun promptPassphrase(message: String?) = false
        override fun promptYesNo(message: String?) = false
        override fun showMessage(message: String?) {}
        override fun promptKeyboardInteractive(destination: String?, name: String?, instruction: String?,
                                               prompt: Array<String>, echo: BooleanArray?): Array<String>? =
            if (pw == null) null else Array(prompt.size) { pw }
    }
}

class SshConn(private val session: Session?, @JvmField val failure: String?) {
    val alive: Boolean get() = session?.isConnected == true

    fun close() { session?.disconnect() }

    /** Starts `bash -s` with script as its input. Error output is mixed into the output. */
    fun run(script: ByteArray): SshRun {
        val c = session!!.openChannel("exec") as ChannelExec
        c.setCommand("bash -s")
        c.inputStream = ByteArrayInputStream(script)
        val sink = Sink()
        c.setOutputStream(sink, true)
        c.setErrStream(sink, true)
        c.connect(30_000)
        return SshRun(c, sink)
    }

    fun shell(cols: Int, rows: Int): SshShell {
        val c = session!!.openChannel("shell") as ChannelShell
        c.setPtyType("xterm-256color", cols, rows, 0, 0)
        val sink = Sink()
        c.setOutputStream(sink, true)
        val keys = c.outputStreamToServer()
        c.connect(30_000)
        return SshShell(c, sink, keys)
    }

    private fun ChannelShell.outputStreamToServer(): OutputStream = outputStream

    private fun <T> sftp(use: (ChannelSftp) -> T): T {
        val c = session!!.openChannel("sftp") as ChannelSftp
        c.connect(30_000)
        try { return use(c) } finally { c.disconnect() }
    }

    /** The file gets its mode while it is still empty, so nobody else can read a key in between. */
    fun put(data: ByteArray, remote: String, mode: Int) = sftp { c ->
        c.put(ByteArrayInputStream(ByteArray(0)), remote)
        c.chmod(mode, remote)
        c.put(ByteArrayInputStream(data), remote)
    }

    fun get(remote: String): ByteArray = sftp { c ->
        ByteArrayOutputStream().also { c.get(remote, it) }.toByteArray()
    }
}

/** Collects what the server sends until Python reads it. */
class Sink : OutputStream() {
    private val q = LinkedBlockingQueue<ByteArray>()
    override fun write(b: Int) { q.add(byteArrayOf(b.toByte())) }
    override fun write(b: ByteArray, off: Int, len: Int) { if (len > 0) q.add(b.copyOfRange(off, off + len)) }

    /** All there is; waits up to ms for the first piece. Empty when nothing came. */
    fun read(ms: Long): ByteArray {
        val first = q.poll(ms, TimeUnit.MILLISECONDS) ?: return ByteArray(0)
        val out = ByteArrayOutputStream()
        out.write(first)
        while (out.size() < 1 shl 20) out.write(q.poll() ?: break)
        return out.toByteArray()
    }

    val empty: Boolean get() = q.isEmpty()
}

open class SshRun(private val c: com.jcraft.jsch.Channel, private val sink: Sink) {
    fun read(ms: Long): ByteArray = sink.read(ms)
    /** True when the server closed the channel and everything was read. */
    val done: Boolean get() = c.isClosed && sink.empty
    /** -1 when the connection ended before the script did. */
    val exit: Int get() = c.exitStatus
    fun close() = c.disconnect()
}

class SshShell(private val c: ChannelShell, sink: Sink, private val keys: OutputStream) : SshRun(c, sink) {
    fun write(data: ByteArray) { keys.write(data); keys.flush() }
    fun resize(cols: Int, rows: Int) = c.setPtySize(cols, rows, 0, 0)
}
