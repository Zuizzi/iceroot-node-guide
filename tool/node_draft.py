"""Unfinished setup, kept on disk so a closed or updated app can resume it.

setup-draft.json in the app folder holds the setup's role, its form fields and file paths, the
step to continue from and what earlier steps found (node IDs, key file names). Passwords and the
key passphrase are kept only on Windows, sealed with DPAPI (CryptProtectData) for the current
Windows user, so another user or another PC cannot open them. Elsewhere they are not stored and
the form asks again. The file is removed when the setup finishes.
"""
import base64
import ctypes
import json
import os
import sys
import time

import node_ops as ops

FILE = "setup-draft.json"
SECRET_KEYS = ("rootpw", "pw1", "pw2", "relaypw", "kpass")
ENTROPY = b"IceRootNodeTool setup draft"


def path():
    return ops.app_dir() / FILE


# ---------------------------------------------------------------- DPAPI
if sys.platform == "win32":
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(data: bytes):
        buf = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _dpapi(data: bytes, protect: bool) -> bytes:
        crypt = ctypes.windll.crypt32
        src, _keep = _blob(data)
        ent, _keep2 = _blob(ENTROPY)
        out = _Blob()
        fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
        desc = "IceRoot setup" if protect else None   # CRYPTPROTECT_UI_FORBIDDEN = 0x1
        if not fn(ctypes.byref(src), desc, ctypes.byref(ent), None, None, 0x1, ctypes.byref(out)):
            raise OSError("DPAPI refused")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)

    def seal(secrets: dict):
        return base64.b64encode(_dpapi(json.dumps(secrets).encode(), True)).decode()

    def unseal(text):
        return json.loads(_dpapi(base64.b64decode(text), False).decode())
else:
    def seal(secrets: dict):
        return None

    def unseal(text):
        return {}


# ---------------------------------------------------------------- file
def save(role, fields, secrets, step, result):
    """fields: plain form values (no secrets); secrets: name -> text; step: index to continue from."""
    data = {"role": role, "saved": time.strftime("%Y-%m-%d %H:%M"), "step": int(step or 0),
            "fields": fields, "result": {k: v for k, v in (result or {}).items() if k != "finished"}}
    secrets = {k: v for k, v in (secrets or {}).items() if k in SECRET_KEYS and v}
    try:
        data["secrets"] = seal(secrets) if secrets else None
    except (OSError, ValueError, AttributeError):
        data["secrets"] = None
    p = path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), "utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def load():
    """The saved draft with its secrets opened, or None."""
    try:
        data = json.loads(path().read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("role") not in ("relay", "forger") or not isinstance(data.get("fields"), dict):
        return None
    try:
        data["secrets"] = unseal(data["secrets"]) if data.get("secrets") else {}
    except (OSError, ValueError, TypeError):
        data["secrets"] = {}
    return data


def clear():
    try:
        path().unlink()
    except OSError:
        pass
