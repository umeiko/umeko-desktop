"""Exercise the real vault with an in-memory substitute for Apple's Keychain."""
import copy
import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app import mac_credentials as vault
from app.credentials import cached_provider_key, provider_key
from app.provider_plugins import ProtectedSecrets
from app.request_headers import DEFAULTS, build
from app.storage import Store, protect


class Keychain:
    __module__ = "keyring.backends.macOS"
    priority = 1

    def __init__(self):
        self.items = {}
        self.reads = []
        self.writes = []
        self.deny = False

    def get_password(self, service, account):
        self.reads.append((service, account))
        if self.deny:
            raise PermissionError("denied")
        return self.items.get((service, account))

    def set_password(self, service, account, value):
        if self.deny:
            raise PermissionError("denied")
        self.writes.append((service, account))
        self.items[service, account] = value


@unittest.skipUnless(sys.platform == "darwin", "macOS Keychain")
class MacCredentials(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.backend = Keychain()
        self.enterContext(patch.dict(os.environ, UMEKO_DATA_DIR=str(self.path)))
        self.enterContext(patch("keyring.get_keyring", return_value=self.backend))
        self.enterContext(patch.object(vault, "_keys", {}))
        self.enterContext(patch.object(vault, "_retry_after", 0))

    def legacy(self):
        store = Store(self.path)
        settings = json.loads(store.path.read_text())
        settings["providers"] = []
        for i in range(4):
            self.backend.items["umeko-desktop", str(i)] = f"fixture-key-{i}"
            settings["providers"].append(dict(id=str(i), key=f"keyring:{i}", models=[], api="openai"))
        store.path.write_text(json.dumps(settings))
        return Store(self.path)

    def cold(self):
        vault._keys.clear()
        self.backend.reads.clear()
        self.backend.writes.clear()

    def test_lazy_migration_and_concurrent_reuse(self):
        store = self.legacy()
        for i in range(6):
            store.data["workspace"] = str(i)
            store.save()
        self.assertEqual(self.backend.reads, [])
        p = store.data["providers"][0]
        self.assertTrue(p["key"])
        self.assertFalse(cached_provider_key(p))
        build([dict(row, enabled=False) for row in DEFAULTS], p)
        self.assertEqual(self.backend.reads, [])
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: build(DEFAULTS, copy.deepcopy(p))[0]["Authorization"], range(20)))
        self.assertEqual(set(results), {"Bearer fixture-key-0"})
        self.assertEqual(self.backend.reads, [("umeko-desktop", "0")])
        self.assertEqual(len(self.backend.writes), 1)
        store.save()
        providers = json.loads(store.path.read_text())["providers"]
        self.assertTrue(providers[0]["key"].startswith(vault.PREFIX))
        self.assertEqual(providers[1]["key"], "keyring:1")
        self.assertNotIn("fixture-key", store.path.read_text())
        self.assertEqual(self.backend.items["umeko-desktop", "0"], "fixture-key-0")

    def test_one_unlock_across_providers_plugins_and_network(self):
        store = Store(self.path)
        store.data["providers"] = [dict(id=str(i), key=f"fixture-key-{i}", models=[]) for i in range(5)]
        store.save()
        plugin_files = [self.path / f"{i}.dat" for i in range(4)]
        for file in plugin_files:
            ProtectedSecrets(file).set("credentials", {"password": "私密"})
            self.assertNotIn("私密", file.read_text())
        proxy = protect("test-proxy")
        self.assertEqual(len(self.backend.writes), 1)
        self.cold()
        store = Store(self.path)
        plugins = [ProtectedSecrets(file) for file in plugin_files]
        self.assertTrue(all(p.needs_unlock() for p in plugins))
        store.save()
        self.assertEqual(self.backend.reads, [])
        with ThreadPoolExecutor(max_workers=5) as pool:
            keys = list(pool.map(provider_key, store.data["providers"]))
        self.assertEqual(keys, [f"fixture-key-{i}" for i in range(5)])
        for plugin in plugins:
            self.assertEqual(plugin.get("credentials")["password"], "私密")
            before = plugin.path.read_text()
            plugin.set("credentials", {"password": "私密"})
            self.assertEqual(plugin.path.read_text(), before)
        self.assertEqual(protect(proxy, True), "test-proxy")
        self.assertEqual(len(self.backend.reads), 1)
        self.assertEqual(self.backend.writes, [])

    def test_cancel_then_retry_and_reject_damaged_or_swapped_tokens(self):
        store = self.legacy()
        self.backend.deny = True
        p = store.data["providers"][0]
        for _ in range(3):
            with self.assertRaises(RuntimeError):
                provider_key(p)
        store.save()
        self.assertEqual(len(self.backend.reads), 1)
        self.assertEqual(json.loads(store.path.read_text())["providers"][0]["key"], "keyring:0")
        self.backend.deny = False
        vault._retry_after = 0
        self.assertEqual(provider_key(p), "fixture-key-0")
        store.save()
        sealed = json.loads(store.path.read_text())["providers"][0]["key"]
        with self.assertRaises(ValueError):
            protect(sealed, True, "provider:1")
        with self.assertRaises(ValueError):
            protect(sealed[:-8] + "AAAAAAAA", True, "provider:0")
        self.cold()
        self.backend.items.clear()
        with self.assertRaises(RuntimeError):
            provider_key(Store(self.path).data["providers"][0])
        self.assertEqual(self.backend.writes, [])

    def test_plugin_migration_is_atomic_and_survives_moving_profile(self):
        file = self.path / "example.dat"
        file.write_text("keyring:legacy")
        self.backend.items["umeko-desktop", "legacy"] = '{"credentials":{"apiKey":"fixture"}}'
        with patch.object(Path, "replace", side_effect=OSError("disk full")):
            self.assertEqual(ProtectedSecrets(file).get("credentials")["apiKey"], "fixture")
        self.assertEqual(file.read_text(), "keyring:legacy")
        self.assertEqual(ProtectedSecrets(file).get("credentials")["apiKey"], "fixture")
        self.assertTrue(file.read_text().startswith(vault.PREFIX))
        self.cold()
        new = self.path / "moved" / file.name
        new.parent.mkdir()
        file.rename(new)
        self.assertEqual(ProtectedSecrets(new).get("credentials")["apiKey"], "fixture")
        self.assertEqual(len(self.backend.reads), 1)

    def test_plugin_card_does_not_open_cold_vault(self):
        from types import SimpleNamespace
        from app.provider_plugins import ProviderPlugins

        file = self.path / "credentials.dat"
        file.write_text("keyring:login")
        self.backend.items["umeko-desktop", "login"] = '{"credentials":{"name":"demo","password":"fixture"}}'
        secrets = ProtectedSecrets(file)
        record = dict(id="plugin", api="plugin", name="Demo", pluginVersion="1", models=[])
        fields = [dict(key="name"), dict(key="password", secret=True)]
        manager = SimpleNamespace(_activity=lambda _: {}, _manifest=lambda _: {"auth": {"fields": fields}},
                                  _card_fields=lambda _: [], _card_actions=lambda _: [], clients={},
                                  _secrets=lambda _: secrets)
        for _ in range(5):
            row = ProviderPlugins._account_row(manager, record)
            self.assertTrue(row["loginLocked"])
        self.assertFalse(self.backend.reads)
        secrets.get("credentials")
        row = ProviderPlugins._account_row(manager, record)
        self.assertFalse(row["loginLocked"])
        self.assertEqual(row["fields"][0]["value"], "demo")
        self.assertTrue(row["fields"][1]["hasValue"])
        self.assertNotIn("fixture", json.dumps(row))

    def test_legacy_proxy_migrates_on_use_only(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QObject, Signal
        from app.cowork_web import CoworkWeb

        class Desktop(QObject):
            jobDone = Signal(str, object)

        desktop = Desktop()
        desktop.store = Store(self.path)
        desktop.private_server = SimpleNamespace()
        desktop.b = desktop
        web = CoworkWeb(desktop)
        self.backend.items["umeko-desktop", "proxy"] = "proxy-password"
        file = web._tool_preferences_file
        file.write_text(json.dumps({"network": {"mode": "custom", "proxy": "http://proxy.test:8080",
                                               "username": "demo", "credential": "keyring:proxy"}}))
        self.assertTrue(web.settings["hasPassword"])
        self.assertFalse(self.backend.reads)
        request = {"scope": web.coding_scope, "url": "https://example.com"}
        self.assertTrue(web.route(request)["ok"])
        self.assertNotIn("proxy-password", file.read_text())
        self.assertTrue(json.loads(file.read_text())["network"]["credential"].startswith(vault.PREFIX))
        self.assertEqual(self.backend.reads, [("umeko-desktop", "proxy")])

    def test_denied_master_does_not_replace_id_or_lose_existing_secrets(self):
        stored = protect("hello", account="a")
        marker = self.path / "keychain-v1.id"
        original = marker.read_text()
        self.cold()
        self.backend.deny = True
        with self.assertRaises(RuntimeError):
            protect("replacement", account="a")
        self.assertEqual(marker.read_text(), original)
        self.assertEqual(self.backend.writes, [])
        self.backend.deny = False
        vault._retry_after = 0
        self.assertEqual(protect(stored, True, "a"), "hello")

    def test_external_provider_edit_and_legacy_token_denial(self):
        store = self.legacy()
        changed = json.loads(store.path.read_text())
        changed["providers"][1]["name"] = "Renamed"
        store.path.write_text(json.dumps(changed))
        store.save()
        self.assertEqual(store.data["providers"][1]["name"], "Renamed")
        self.assertEqual(self.backend.reads, [])
        changed["server"].pop("keys")
        changed["server"]["token"] = "keyring:old-server"
        store.path.write_text(json.dumps(changed))
        self.backend.deny = True
        retry = Store(self.path)
        retry.save()
        server = json.loads(store.path.read_text())["server"]
        self.assertEqual(server["token"], "keyring:old-server")
        self.assertNotIn("keys", server)
