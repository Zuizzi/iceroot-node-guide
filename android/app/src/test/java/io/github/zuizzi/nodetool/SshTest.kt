package io.github.zuizzi.nodetool

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File

/** Against a real sshd that test/sshd.sh starts; SSH_TEST=port,user,folder. Skipped without it. */
class SshTest {
    private val env = System.getenv("SSH_TEST")?.split(",")

    private fun login(known: Array<String>, key: ByteArray? = null): SshConn {
        val (port, user, dir) = env!!
        return Ssh.connect("127.0.0.1", port.toInt(), user, key ?: File(dir, "id").readBytes(), null, known, 10_000)
    }

    private fun trusted() = arrayOf(login(emptyArray()).failure!!.removePrefix("unknown|").replace('|', ' '))

    private fun SshRun.all(): String {
        val out = StringBuilder()
        while (!done) out.append(String(read(100)))
        return out.toString()
    }

    @Test fun newKeyCanBeReadAgain() {
        val (priv, pub) = Ssh.newKey()
        assertTrue(priv.startsWith("-----BEGIN OPENSSH PRIVATE KEY-----"))
        assertEquals(pub, Ssh.publicOf(priv.toByteArray()))
    }

    @Test fun asksForAnUnknownServerAndRefusesAChangedOne() {
        assumeTrue(env != null)
        assertTrue(login(emptyArray()).failure!!.startsWith("unknown|ssh-ed25519|") || login(emptyArray()).failure!!.startsWith("unknown|ecdsa"))
        val other = Ssh.newKey()[1]
        assertTrue(login(arrayOf(other)).failure!!.startsWith("changed|"))
        assertTrue(login(trusted(), Ssh.newKey()[0].toByteArray()).failure!!.startsWith("auth|"))
    }

    @Test fun runsScriptsAndCopiesFiles() {
        assumeTrue(env != null)
        val c = login(trusted())
        assertEquals(null, c.failure)
        val r = c.run("echo out; echo err >&2; for i in $(seq 20000); do echo line \$i; done; exit 7\n".toByteArray())
        val text = r.all()
        assertEquals(7, r.exit)
        assertTrue(text.contains("err\n") && text.contains("out\n") && text.endsWith("line 20000\n"))
        val f = env!![2] + "/copied"
        c.put("žsecret".toByteArray(), f, 384)
        assertArrayEquals("žsecret".toByteArray(), c.get(f))
        assertEquals("600", c.run("stat -c %a '$f'\n".toByteArray()).all().trim())
        val long = c.run("sleep 60\n".toByteArray())
        assertEquals(0, long.read(200).size)
        c.close()
        while (!long.done) Thread.sleep(20)
        assertEquals(-1, long.exit)
        assertFalse(c.alive)
    }

    @Test fun shellHasATerminal() {
        assumeTrue(env != null)
        val c = login(trusted())
        val sh = c.shell(90, 30)
        sh.resize(100, 40)
        sh.write("stty size; tty; exit\n".toByteArray())
        val out = sh.all()
        assertTrue(out, out.contains("40 100") && out.contains("/dev/pts/"))
        c.close()
    }
}
