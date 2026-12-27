"""Storage compatibility and failure boundaries, using disposable profiles."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase, skipUnless
from unittest.mock import patch

from app.storage import Store


class StorageSerializationTests(TestCase):
    def setUp(self):
        profile = TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        self.root = Path(profile.name)
        self.store = Store(self.root)
        self.catalog = self.root / "sessions.json"
        self.rows = [{"id": "会话一", "title": "字幕 🎬\n新行", "workspace": "D:\\项目",
                      "扩展": {"标签": ["日本語", "한글"], "标记": [None, False, 1.5]}}]

    def test_readable_settings_compact_catalog_and_unknown_fields(self):
        settings = self.store._serialize()
        settings["sessionMeta"] = {"会话一": {"archived": True, "草稿": {"内容": "草稿\t📝"}}}
        settings["未来字段"] = {"键": [True, None, 2**60]}
        self.store.path.write_text(json.dumps(settings, separators=(",", ":")), encoding="utf-8")
        self.catalog.write_text(json.dumps(self.rows, ensure_ascii=False, indent=2), encoding="utf-8")

        store = Store(self.root)
        self.assertEqual(store.load_sessions(), self.rows)
        self.assertEqual(store.data["sessionMeta"], settings["sessionMeta"])
        store.data["sessionMeta"]["会话一"]["pinned"] = True
        expected = store._serialize()
        self.assertEqual(expected["未来字段"], settings["未来字段"])
        store.save()
        store.save_sessions(store.load_sessions())
        for path, value, options in [(store.path, expected, {"indent": 2}),
                                     (self.catalog, self.rows, {"separators": (",", ":")})]:
            payload = path.read_bytes()
            self.assertEqual(payload, json.dumps(value, ensure_ascii=False, **options).encode())
            self.assertEqual(json.loads(payload), value)
        self.assertEqual(Store(self.root).data["sessionMeta"], expected["sessionMeta"])

    def test_detached_snapshots_and_live_nested_edits(self):
        self.store.data["sessionMeta"] = {"s": {"draft": {"tags": ["old"]}}}
        self.store.data["providers"] = [{"id": "p", "models": [{"alias": "m"}]}]
        self.store.save()
        snapshot = self.store._serialize()
        snapshot["sessionMeta"]["s"]["draft"]["tags"].clear()
        snapshot["server"]["keys"].append({"id": "bad"})
        snapshot["providers"][0]["models"][0]["alias"] = "changed"
        self.assertEqual(self.store.data["providers"][0]["models"][0]["alias"], "m")
        self.assertEqual(self.store.data["server"]["keys"], [])
        self.store.data["sessionMeta"]["s"]["draft"]["tags"].append("new")
        self.store.save()
        self.assertEqual(Store(self.root).data["sessionMeta"]["s"]["draft"]["tags"], ["old", "new"])

        self.store.save_sessions(self.rows)
        self.rows[0]["扩展"]["标签"].clear()
        loaded = self.store.load_sessions()
        loaded[0]["扩展"]["标签"].append("changed")
        self.assertEqual(self.store.load_sessions()[0]["扩展"]["标签"], ["日本語", "한글"])

    def test_no_rewrite_of_unchanged_settings_but_missing_file_is_restored(self):
        with patch("app.storage._write_atomic") as write:
            self.store.save()
            write.assert_not_called()
        self.store.path.unlink()
        self.store.save()
        self.assertEqual(json.loads(self.store.path.read_bytes()), self.store._serialize())

    def test_nested_edits_do_not_change_previous_save_or_snapshot(self):
        hooks = [{"permissions": {"tools": ["read"]}}]
        self.store.data.update(projects=[{"hooks": hooks}])
        self.store.save()
        snapshot = self.store._serialize()
        hooks[0]["permissions"]["tools"].append("write")
        for saved in (snapshot, json.loads(self.store.path.read_bytes())):
            self.assertEqual(saved["projects"][0]["hooks"][0]["permissions"]["tools"], ["read"])
        self.store.save()
        self.assertEqual(json.loads(self.store.path.read_bytes())["projects"][0]["hooks"], hooks)

    def test_pending_legacy_reference_is_only_in_disk_form(self):
        self.store._pending_server_token = "keyring:pending"
        self.store.save()
        server = json.loads(self.store.path.read_bytes())["server"]
        self.assertNotIn("keys", server)
        self.assertEqual(server["token"], "keyring:pending")
        self.assertNotIn("token", self.store.data["server"])
        self.assertEqual(self.store.data["server"]["keys"], [])

    def test_password_and_provider_protected_before_write_and_on_failure(self):
        password, key = "fixture-password-保密", "fixture-provider-保密"
        self.store.data.update(password=password, providers=[{"id": "p", "key": key}])
        seen = []

        def reject(source, target):
            seen.append(source.read_bytes())
            raise OSError("replace failed")

        with patch("app.storage.protect", side_effect=["opaque-1", "opaque-2"]) as protect:
            with patch.object(Path, "replace", reject), self.assertRaises(OSError):
                self.store.save()
            self.store.save()
            self.assertEqual(protect.call_count, 2)
        self.assertEqual(len(seen), 1)
        for payload in [*seen, self.store.path.read_bytes()]:
            self.assertNotIn(password.encode(), payload)
            self.assertNotIn(key.encode(), payload)
            self.assertEqual(json.loads(payload)["password"], "opaque-1")
            self.assertEqual(json.loads(payload)["providers"][0]["key"], "opaque-2")
        self.assertEqual(self.store.data["password"], password)
        self.assertEqual(self.store.data["providers"][0]["key"], key)

    @skipUnless(os.name == "nt", "Windows DPAPI")
    def test_shared_provider_is_protected_once_at_every_reference(self):
        marker = "synthetic-alias-仅测试"
        row = {"id": "p", "key": marker, "models": [{"alias": "m"}]}
        self.store.data.update(providers=[row, row], extension={"nested": [row]})
        self.store.save()
        payload = self.store.path.read_bytes()
        self.assertNotIn(marker.encode(), payload)
        saved = json.loads(payload)
        self.assertEqual(saved["providers"], saved["extension"]["nested"] * 2)
        self.assertEqual(row["key"], marker)
        self.assertEqual(Store(self.root).data["providers"], [row, row])

    @skipUnless(os.name == "nt", "Windows file sharing")
    def test_locked_target_is_retried_and_permanent_lock_preserves_catalog(self):
        self.store.save_sessions(self.rows)
        with self.catalog.open("rb") as reader:
            with self.assertRaises(PermissionError):
                self.store.save_sessions([])
            self.assertEqual(json.load(reader), self.rows)
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        self.store.data["marker"] = "changed"
        with self.store.path.open("rb") as reader:
            # Release the actual Windows file handle at the first backoff.
            with patch("app.storage.time.sleep", side_effect=lambda _: reader.close()) as wait:
                self.store.save()
            wait.assert_called_once()
        self.assertEqual(json.loads(self.store.path.read_bytes())["marker"], "changed")

    @skipUnless(os.name == "nt", "Windows DPAPI")
    def test_real_dpapi_round_trip(self):
        marker = "synthetic-仅测试"
        self.store.data.update(password=marker, providers=[{"id": "p", "key": marker}])
        self.store.save()
        self.assertNotIn(marker.encode(), self.store.path.read_bytes())
        reopened = Store(self.root)
        self.assertEqual(reopened.data["password"], marker)
        self.assertEqual(reopened.data["providers"][0]["key"], marker)

    def test_sync_and_replace_failure_preserve_last_good_files_and_allow_retry(self):
        self.store.save_sessions(self.rows)
        for operation in ("os.fsync", "pathlib.Path.replace"):
            with self.subTest(operation=operation):
                previous = {p: p.read_bytes() for p in (self.store.path, self.catalog)}
                self.store.data["marker"] = operation
                self.rows[0]["title"] = operation
                with patch(operation, side_effect=OSError("disk failure")):
                    with self.assertRaises(OSError):
                        self.store.save()
                    with self.assertRaises(OSError):
                        self.store.save_sessions(self.rows)
                self.assertEqual(list(self.root.glob("*.tmp")), [])
                for path, payload in previous.items():
                    self.assertEqual(path.read_bytes(), payload)
                self.store.save()
                self.store.save_sessions(self.rows)
                reopened = Store(self.root)
                self.assertEqual(reopened.data["marker"], operation)
                self.assertEqual(reopened.load_sessions(), self.rows)

    def test_concurrent_writers_and_readers_see_complete_documents(self):
        stores = [Store(self.root) for _ in range(4)]
        self.store.save_sessions(self.rows)
        barrier = Barrier(len(stores))

        def exercise(index):
            store = stores[index]
            barrier.wait(timeout=10)
            for turn in range(8):
                if index < 2:
                    store.data[f"writer{index}"] = {"turn": turn, "values": [turn] * 50}
                    store.save()
                    store.save_sessions([dict(self.rows[0], title=f"{index}-{turn}")])
                else:
                    reader = Store(self.root)
                    for name in ("writer0", "writer1"):
                        if name in reader.data:
                            item = reader.data[name]
                            self.assertEqual(item["values"], [item["turn"]] * 50)
                    rows = store.load_sessions()
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["扩展"], self.rows[0]["扩展"])

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(exercise, range(4)))
        final = Store(self.root)
        for name in ("writer0", "writer1"):
            self.assertEqual(final.data[name]["turn"], 7)
        self.assertIn(final.load_sessions()[0]["title"], ["0-7", "1-7"])
        self.assertEqual(list(self.root.glob("*.corrupt-*")), [])
