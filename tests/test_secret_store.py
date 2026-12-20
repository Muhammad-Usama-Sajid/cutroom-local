"""secret_store: keys in Windows Credential Manager, the DPAPI file as the fallback, the one-time move.

The Credential Manager tests use a target prefix of their own ("Cutroom Local test <random>/") and delete every
credential they made, even when a test fails; the owner's real "Cutroom Local/<service>" credentials and the real
data folder are never read or changed. Off Windows these tests are skipped with the reason."""

import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid

import ai_providers
import secret_store

FAKE_GEMINI = "AIzaSyFAKEsecretStoreKey0123456789ab"
FAKE_CLAUDE = "sk-ant-api03-FAKEsecretStoreKey0123456789"


def _windows_vault():
    if os.name != "nt":
        return None
    store = secret_store.CredentialStore(f"Cutroom Local test {uuid.uuid4().hex[:12]}/")
    return store if store.available() else None


class _VaultCase(unittest.TestCase):
    def setUp(self):
        self.vault = _windows_vault()
        if self.vault is None:
            self.skipTest("Windows Credential Manager is not available here (these tests need Windows).")
        self.addCleanup(self._clean)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)

    def _clean(self):
        for name in self.vault.names():
            self.vault.delete(name)
        self.assertEqual(self.vault.names(), [], "every test credential is deleted")


class CredentialStoreTests(_VaultCase):
    def test_round_trip_in_the_real_credential_manager(self):
        self.assertEqual(self.vault.get("gemini"), "")
        self.vault.set("gemini", FAKE_GEMINI)
        self.assertEqual(self.vault.get("gemini"), FAKE_GEMINI)
        self.assertEqual(self.vault.names(), ["gemini"])
        self.vault.set("gemini", FAKE_GEMINI + "x")  # Written again: replaced, not a second credential.
        self.assertEqual(self.vault.get("gemini"), FAKE_GEMINI + "x")
        self.assertEqual(self.vault.names(), ["gemini"])
        self.vault.delete("gemini")
        self.assertEqual(self.vault.get("gemini"), "")
        self.vault.delete("gemini")  # Deleting what is not there is fine.

    def test_empty_value_deletes_and_too_long_is_refused(self):
        self.vault.set("openai", "sk-FAKE0123456789")
        self.vault.set("openai", "")
        self.assertEqual(self.vault.get("openai"), "")
        with self.assertRaises(secret_store.SecretStoreError) as caught:
            self.vault.set("openai", "x" * (secret_store.MAX_BLOB + 1))
        self.assertNotIn("xxxx", str(caught.exception))

    def test_bad_names_are_refused(self):
        for name in ("", "Gemini", "a b", "../x", "x" * 70):
            with self.assertRaises(secret_store.SecretStoreError):
                self.vault.set(name, "value")

    def test_target_name(self):
        self.assertEqual(secret_store.CredentialStore().target("gemini"), "Cutroom Local/gemini")


class MigrationTests(_VaultCase):
    def test_old_keys_move_once_and_keep_working(self):
        old = secret_store.FileStore(self.data)
        old.set("claude", FAKE_CLAUDE)
        old.set("gemini", "AIzaOLDgeminiKey0123456789")
        self.vault.set("gemini", FAKE_GEMINI)  # A newer key already in the store wins.
        keys = old.path
        raw = json.loads(keys.read_text(encoding="utf-8"))
        raw["openai"] = base64.b64encode(b"not-dpapi").decode("ascii")  # Cannot be decrypted: left where it is.
        keys.write_text(json.dumps(raw), encoding="utf-8")
        secrets = secret_store.Secrets(self.data, vault=self.vault)
        self.assertEqual(secrets.get("claude"), FAKE_CLAUDE)
        self.assertEqual(secrets.get("gemini"), FAKE_GEMINI)
        self.assertEqual(sorted(secrets.moved), ["claude", "gemini"])
        self.assertEqual(len(secrets.problems), 1)
        self.assertIn("openai", secrets.problems[0])
        self.assertEqual(self.vault.get("claude"), FAKE_CLAUDE)
        left = json.loads(keys.read_text(encoding="utf-8"))
        self.assertEqual(sorted(left), ["openai"], "only the unreadable key stays in the old file")
        again = secret_store.Secrets(self.data, vault=self.vault)
        self.assertEqual(again.migrate(), [], "nothing more to move")
        self.assertEqual(again.get("claude"), FAKE_CLAUDE)

    def test_a_failed_copy_keeps_the_old_key(self):
        class Refusing(secret_store.CredentialStore):
            def set(self, name, value):
                raise secret_store.SecretStoreError("refused")

        old = secret_store.FileStore(self.data)
        old.set("claude", FAKE_CLAUDE)
        secrets = secret_store.Secrets(self.data, vault=Refusing(self.vault.prefix))
        self.assertEqual(secrets.get("claude"), FAKE_CLAUDE, "the working key keeps working")
        self.assertEqual(secrets.moved, [])
        self.assertIn("claude", json.loads(old.path.read_text(encoding="utf-8")))
        self.assertEqual(secrets.set("gemini", FAKE_GEMINI), secret_store.FILE, "the file keeps it instead")
        self.assertEqual(secrets.get("gemini"), FAKE_GEMINI)

    def test_ai_settings_keep_keys_in_credential_manager(self):
        settings = ai_providers.AISettings(self.data, secrets=secret_store.Secrets(self.data, vault=self.vault))
        settings.set_key("gemini", f"  {FAKE_GEMINI}  ")
        self.assertEqual(settings.key("gemini"), FAKE_GEMINI)
        self.assertEqual(self.vault.get("gemini"), FAKE_GEMINI)
        self.assertFalse((self.data / "ai" / "keys.json").exists(), "nothing in the old file")
        self.assertIn("Windows Credential Manager", settings.key_place("gemini"))
        self.assertIn(f"{self.vault.prefix}gemini", settings.key_place("gemini"))
        self.assertEqual(settings.secrets.place("gemini"), secret_store.CREDENTIAL_MANAGER)
        settings.set_key("gemini", "")
        self.assertEqual(settings.key("gemini"), "")
        self.assertEqual(self.vault.get("gemini"), "")


@unittest.skipUnless(os.name == "nt", "DPAPI needs Windows")
class FileStoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)

    def test_the_old_format_is_kept_encrypted(self):
        store = secret_store.FileStore(self.data)
        store.set("claude", FAKE_CLAUDE)
        text = (self.data / "ai" / "keys.json").read_text(encoding="utf-8")
        self.assertNotIn(FAKE_CLAUDE, text)
        self.assertEqual(store.get("claude"), FAKE_CLAUDE)
        self.assertEqual(ai_providers._dpapi(base64.b64decode(json.loads(text)["claude"]), False).decode(),
                         FAKE_CLAUDE, "the same DPAPI the extensions' secrets use")
        store.delete("claude")
        self.assertEqual(store.get("claude"), "")

    def test_a_test_data_folder_never_uses_credential_manager(self):
        secrets = secret_store.Secrets(self.data)
        self.assertEqual(secrets.kind(), secret_store.FILE)
        self.assertIsNone(secrets.vault())
        self.assertIn("data folder of its own", secrets.where("gemini"))
        self.assertEqual(secrets.set("gemini", FAKE_GEMINI), secret_store.FILE)
        self.assertEqual(ai_providers.AISettings(self.data).key("gemini"), FAKE_GEMINI, "the old path still reads it")

    def test_the_owners_folder_is_recognised(self):
        self.assertTrue(secret_store.is_app_folder(secret_store.app_folder()))
        self.assertTrue(secret_store.is_app_folder(str(secret_store.app_folder()).upper()))
        self.assertFalse(secret_store.is_app_folder(self.data))


if __name__ == "__main__":
    unittest.main()
