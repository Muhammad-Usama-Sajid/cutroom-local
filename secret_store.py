"""Where Cutroom keeps the keys of paid services (the Connections page, deep research of 13 November 2026, report
07 rank 1; owner question 1 of the combined report, default "Credential Manager for the new Connections page,
moving DPAPI keys once").

  The store  Windows Credential Manager: one generic credential per service, named "Cutroom Local/<service>" (for
             example "Cutroom Local/gemini"), kept on this PC only (not roaming), read and written through advapi32
             (CredWriteW / CredReadW / CredDeleteW / CredEnumerateW) with ctypes - no new dependency. The owner can
             see and delete them in Control Panel > Credential Manager > Windows Credentials. One credential holds
             at most 2 560 bytes (CRED_MAX_CREDENTIAL_BLOB_SIZE): enough for any API key.
  Fallback   The place keys were kept before: <data>/ai/keys.json, each value encrypted for this Windows account
             with DPAPI (CryptProtectData). It is used only when Credential Manager does not work on this PC, or
             when Cutroom runs with a data folder of its own (a test, the Self-Test, CUTROOM_DATA_DIR): those must
             never read or change the owner's real keys. ``Secrets.where()`` says in plain words which place holds
             a key, so the Connections page can tell the owner.
  Migration  Once, at the first read: every key in the old keys.json is copied into Credential Manager, read back,
             and only when the copy matches is it removed from the old file - a working key keeps working. A key
             the store already holds is not overwritten (the newer one wins); a key the old file cannot decrypt is
             left where it is.
  Never      A key is never written to a project, a style package, a log line, a crash report or an MCP answer:
             this module logs service names only, and its errors never hold a key.

The Asset Hub's own source keys and the Publishing extension's sign-in tokens stay in the extension's data with
DPAPI (open question 28, default DPAPI): the extension API (extensions._Secrets) keeps them, and a long OAuth token
record would not fit a credential anyway.
"""

from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
from pathlib import Path
import re
import threading

APP_FOLDER_NAME = "Cutroom Local"
TARGET_PREFIX = "Cutroom Local/"     # The credential's name is TARGET_PREFIX + the service id.
USER_NAME = "Cutroom Local"          # Shown in Credential Manager's "User name" line.
COMMENT = "An API key kept by Cutroom Local. Delete it here, or with Disconnect in Settings > Connections."
MAX_BLOB = 2560                      # CRED_MAX_CREDENTIAL_BLOB_SIZE.
KEYS_FILE = "keys.json"              # The fallback (and the old place): <data>/ai/keys.json.
CREDENTIAL_MANAGER = "credential_manager"
FILE = "file"

_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168
_NAME = re.compile(r"[a-z0-9][a-z0-9_.\-]{0,63}")
_LOG = logging.getLogger("cutroom")


class SecretStoreError(RuntimeError):
    """A key could not be kept or read; the text is plain English and never holds the key."""


def _checked(name) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise SecretStoreError("A key's name is a short service id (small letters, digits, '_', '-', '.'), for "
                               "example 'gemini'.")
    return name


# ----------------------------------------------------------------------------- DPAPI (the fallback file)
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi(data: bytes, protect: bool) -> bytes:
    """``data`` encrypted (protect=True) or decrypted for this Windows account with DPAPI, without any window."""
    if os.name != "nt":
        raise SecretStoreError("Stored keys need Windows.")
    buffer = ctypes.create_string_buffer(data, len(data))  # Kept alive for the call.
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    target = _Blob()
    function = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not function(ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(target)):  # UI forbidden.
        raise SecretStoreError("The stored key could not be read on this Windows account.")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(target.pbData)


class FileStore:
    """<data>/ai/keys.json: {service: base64 of the DPAPI-encrypted key} - the format Cutroom always used."""

    kind = FILE

    def __init__(self, data_dir):
        self.path = Path(data_dir) / "ai" / KEYS_FILE
        self._lock = threading.RLock()

    def _read(self) -> dict:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, value: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps(value, indent=1), encoding="utf-8")
        os.replace(temporary, self.path)

    def names(self) -> list[str]:
        return sorted(name for name, value in self._read().items() if value)

    def get(self, name: str) -> str:
        """The key, "" when none is kept; SecretStoreError when it is kept but cannot be decrypted here."""
        stored = self._read().get(_checked(name))
        if not stored:
            return ""
        try:
            return dpapi(base64.b64decode(stored), protect=False).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise SecretStoreError("The stored key is damaged; connect it again.") from error

    def set(self, name: str, value: str) -> None:
        """Keep ``value`` encrypted; "" removes it."""
        name, value = _checked(name), str(value or "").strip()
        with self._lock:
            keys = self._read()
            if value:
                keys[name] = base64.b64encode(dpapi(value.encode("utf-8"), protect=True)).decode("ascii")
            elif name not in keys:
                return
            else:
                keys.pop(name, None)
            self._write(keys)

    def delete(self, name: str) -> None:
        self.set(name, "")


# ----------------------------------------------------------------------------- Windows Credential Manager
class _FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]


class _Credential(ctypes.Structure):
    _fields_ = [("Flags", ctypes.c_uint32), ("Type", ctypes.c_uint32), ("TargetName", ctypes.c_wchar_p),
                ("Comment", ctypes.c_wchar_p), ("LastWritten", _FileTime), ("CredentialBlobSize", ctypes.c_uint32),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", ctypes.c_uint32),
                ("AttributeCount", ctypes.c_uint32), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", ctypes.c_wchar_p), ("UserName", ctypes.c_wchar_p)]


_API = None


def _advapi():
    """advapi32's credential functions with their argument types; None off Windows."""
    global _API
    if _API is None and os.name == "nt":
        library = ctypes.WinDLL("advapi32", use_last_error=True)
        pointer = ctypes.POINTER(_Credential)
        library.CredWriteW.argtypes = [pointer, ctypes.c_uint32]
        library.CredWriteW.restype = ctypes.c_int
        library.CredReadW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(pointer)]
        library.CredReadW.restype = ctypes.c_int
        library.CredDeleteW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
        library.CredDeleteW.restype = ctypes.c_int
        library.CredEnumerateW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                                           ctypes.POINTER(ctypes.POINTER(pointer))]
        library.CredEnumerateW.restype = ctypes.c_int
        library.CredFree.argtypes = [ctypes.c_void_p]
        library.CredFree.restype = None
        _API = library
    return _API


class CredentialStore:
    """Generic credentials named ``prefix`` + service in Windows Credential Manager (tests use a prefix of their
    own and delete what they made)."""

    kind = CREDENTIAL_MANAGER

    def __init__(self, prefix: str = TARGET_PREFIX):
        self.prefix = prefix

    def target(self, name: str) -> str:
        return self.prefix + _checked(name)

    def available(self) -> bool:
        """True when Credential Manager answers on this PC (a list of Cutroom's credentials works, even empty)."""
        api = _advapi()
        if api is None:
            return False
        try:
            count = ctypes.c_uint32()
            found = ctypes.POINTER(ctypes.POINTER(_Credential))()
            if api.CredEnumerateW(self.prefix + "*", 0, ctypes.byref(count), ctypes.byref(found)):
                api.CredFree(found)
                return True
            return ctypes.get_last_error() == _ERROR_NOT_FOUND
        except (OSError, AttributeError):
            return False

    def names(self) -> list[str]:
        api = _advapi()
        if api is None:
            return []
        count = ctypes.c_uint32()
        found = ctypes.POINTER(ctypes.POINTER(_Credential))()
        if not api.CredEnumerateW(self.prefix + "*", 0, ctypes.byref(count), ctypes.byref(found)):
            return []
        try:
            names = []
            for index in range(count.value):
                target = found[index].contents.TargetName or ""
                if target.startswith(self.prefix):
                    names.append(target[len(self.prefix):])
            return sorted(names)
        finally:
            api.CredFree(found)

    def get(self, name: str) -> str:
        api = _advapi()
        if api is None:
            raise SecretStoreError("Windows Credential Manager is not available on this PC.")
        found = ctypes.POINTER(_Credential)()
        if not api.CredReadW(self.target(name), _CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
            code = ctypes.get_last_error()
            if code == _ERROR_NOT_FOUND:
                return ""
            raise SecretStoreError(f"Windows Credential Manager could not read the key (Windows error {code}).")
        try:
            record = found.contents
            data = ctypes.string_at(record.CredentialBlob, record.CredentialBlobSize) if record.CredentialBlobSize \
                else b""
        finally:
            api.CredFree(found)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise SecretStoreError("The key in Windows Credential Manager is not text Cutroom wrote; connect it "
                                   "again.") from error

    def set(self, name: str, value: str) -> None:
        """Keep ``value`` (""  removes the credential)."""
        value = str(value or "").strip()
        if not value:
            self.delete(name)
            return
        api = _advapi()
        if api is None:
            raise SecretStoreError("Windows Credential Manager is not available on this PC.")
        data = value.encode("utf-8")
        if len(data) > MAX_BLOB:
            raise SecretStoreError(f"The key is longer than Windows Credential Manager allows ({MAX_BLOB} bytes).")
        buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        record = _Credential()
        record.Type = _CRED_TYPE_GENERIC
        record.TargetName = self.target(name)
        record.Comment = COMMENT
        record.CredentialBlobSize = len(data)
        record.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
        record.Persist = _CRED_PERSIST_LOCAL_MACHINE
        record.UserName = USER_NAME
        if not api.CredWriteW(ctypes.byref(record), 0):
            code = ctypes.get_last_error()
            raise SecretStoreError(f"Windows Credential Manager did not keep the key (Windows error {code}).")

    def delete(self, name: str) -> None:
        api = _advapi()
        if api is None:
            return
        if not api.CredDeleteW(self.target(name), _CRED_TYPE_GENERIC, 0):
            code = ctypes.get_last_error()
            if code != _ERROR_NOT_FOUND:
                raise SecretStoreError(f"Windows Credential Manager could not delete the key (Windows error "
                                       f"{code}).")


# ----------------------------------------------------------------------------- the keys of one data folder
def app_folder() -> Path:
    """%LOCALAPPDATA%\\Cutroom Local: the owner's own data folder (main.data_folder without CUTROOM_DATA_DIR)."""
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_FOLDER_NAME


def is_app_folder(data_dir) -> bool:
    try:
        return os.path.normcase(str(Path(data_dir).resolve())) == os.path.normcase(str(app_folder().resolve()))
    except OSError:
        return False


class Secrets:
    """The keys of a data folder: Credential Manager (``vault``) for the owner's own folder, the DPAPI file
    otherwise or when Credential Manager does not work. ``vault``: a CredentialStore (tests: one with a prefix of
    their own), None for "the file only", or "auto" (the rule above)."""

    def __init__(self, data_dir, vault="auto"):
        self.data_dir = Path(data_dir)
        self.file = FileStore(data_dir)
        self._own_folder = is_app_folder(data_dir) if vault == "auto" else vault is not None
        self._vault = CredentialStore() if vault == "auto" and self._own_folder else (None if vault == "auto"
                                                                                      else vault)
        self._usable: bool | None = None
        self._migrated = False
        self._lock = threading.RLock()
        self.moved: list[str] = []      # Names moved by the migration (no values).
        self.problems: list[str] = []   # Names the migration left in the old file, with the reason.

    # -- which place
    def vault(self) -> CredentialStore | None:
        """The Credential Manager store when it is used here, else None."""
        if self._vault is None:
            return None
        if self._usable is None:
            self._usable = self._vault.available()
        return self._vault if self._usable else None

    def kind(self) -> str:
        return CREDENTIAL_MANAGER if self.vault() is not None else FILE

    def where(self, name: str = "") -> str:
        """Where a key is kept, in plain words (the Connections page shows it)."""
        if self.vault() is not None:
            label = self._vault.target(name) if name else self._vault.prefix + "<service>"
            return (f"Windows Credential Manager, as \"{label}\" (Control Panel > Credential Manager > Windows "
                    "Credentials). Only your Windows account can read it.")
        reason = ("Windows Credential Manager does not work on this PC" if self._own_folder
                  else "this Cutroom uses a data folder of its own (a test or a copy), so it never touches your "
                       "real keys")
        return (f"This PC, encrypted for your Windows account, in Cutroom's data folder (ai\\{KEYS_FILE}), because "
                f"{reason}.")

    # -- the one-time move
    def migrate(self) -> list[str]:
        """Move every key of the old file into Credential Manager (once per run). Returns the names moved."""
        with self._lock:
            if self._migrated:
                return list(self.moved)
            self._migrated = True
            vault = self.vault()
            if vault is None or not self.file.path.exists():
                return []
            for name in self.file.names():
                try:
                    value = self.file.get(name)
                except SecretStoreError as error:
                    self.problems.append(f"{name}: {error}")
                    continue
                try:
                    held = vault.get(name)
                    if not held:
                        vault.set(name, value)
                        held = vault.get(name)
                        if held != value:
                            self.problems.append(f"{name}: the copy in Credential Manager did not match.")
                            continue
                    self.file.delete(name)
                    self.moved.append(name)
                except SecretStoreError as error:
                    self.problems.append(f"{name}: {error}")
            if self.moved:
                _LOG.info("Keys moved to Windows Credential Manager: %s.", ", ".join(self.moved))  # Names only.
            return list(self.moved)

    # -- keys
    def names(self) -> list[str]:
        self.migrate()
        vault = self.vault()
        return sorted(set(self.file.names()) | set(vault.names() if vault is not None else []))

    def get(self, name: str) -> str:
        """The key, "" when none is kept or it cannot be read here."""
        self.migrate()
        vault = self.vault()
        if vault is not None:
            try:
                value = vault.get(name)
                if value:
                    return value
            except SecretStoreError:
                pass
        try:
            return self.file.get(name)
        except SecretStoreError:
            return ""

    def set(self, name: str, value: str) -> str:
        """Keep a key ("" removes it from every place). Returns the place used (CREDENTIAL_MANAGER or FILE). When
        Credential Manager refuses, the file keeps it; SecretStoreError when neither can."""
        _checked(name)
        value = str(value or "").strip()
        self.migrate()
        if not value:
            self.delete(name)
            return self.kind()
        vault = self.vault()
        if vault is not None:
            try:
                vault.set(name, value)
                if vault.get(name) == value:
                    self.file.delete(name)  # No second, older copy.
                    return CREDENTIAL_MANAGER
            except SecretStoreError:
                pass
        self.file.set(name, value)
        return FILE

    def delete(self, name: str) -> None:
        _checked(name)
        vault = self.vault()
        if vault is not None:
            vault.delete(name)
        self.file.delete(name)

    def place(self, name: str) -> str:
        """CREDENTIAL_MANAGER, FILE or "" (no key kept)."""
        vault = self.vault()
        if vault is not None:
            try:
                if vault.get(name):
                    return CREDENTIAL_MANAGER
            except SecretStoreError:
                pass
        try:
            return FILE if self.file.get(name) else ""
        except SecretStoreError:
            return ""


__all__ = ["APP_FOLDER_NAME", "CREDENTIAL_MANAGER", "CredentialStore", "FILE", "FileStore", "KEYS_FILE",
           "MAX_BLOB", "SecretStoreError", "Secrets", "TARGET_PREFIX", "app_folder", "dpapi", "is_app_folder"]
